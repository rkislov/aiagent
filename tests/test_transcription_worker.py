"""The main application and its tests need no native speech dependencies."""

import io
import json
import sys
from types import SimpleNamespace

import pytest

from superagent.integrations import transcription_worker as worker


def test_recording_is_seekable_and_bounded(monkeypatch):
    monkeypatch.setattr(worker, 'MAX_BYTES', 5)
    with worker.read_recording(io.BytesIO(b'audio')) as data:
        assert data.read() == b'audio'
        data.seek(1)
        assert data.read(2) == b'ud'
    with pytest.raises(worker.SpeechError, match='too_large'):
        worker.read_recording(io.BytesIO(b'audio!'))
    with pytest.raises(worker.SpeechError, match='invalid_audio'):
        worker.read_recording(io.BytesIO())


def test_seek_protocol_buffers_and_visits_tail_without_loading_the_whole_file(monkeypatch):
    size = 5 * 1024**3 + 20
    reads = []
    monkeypatch.setattr(worker, 'emit', lambda **event: reads.append(event))
    # Responses arrive in request order, independent of the offsets in the original file.
    replies = io.BytesIO(b'a' * worker.READ_SIZE + b'moov' + b'b' * worker.READ_SIZE)
    with worker.recording_input(replies, ['--seek', str(size)]) as data:
        assert data.readable() and data.seekable()
        assert data.read(32_768) == b'a' * 32_768
        assert data.read(32_768) == b'a' * 32_768
        assert data.tell() == 65_536
        assert data.seek(-4, io.SEEK_END) == size - 4
        assert data.read(9) == b'moov'
        assert data.read(1) == b''
        assert data.seek(7) == 7
        assert data.read(4) == b'bbbb'
        assert data.seek(-2, io.SEEK_CUR) == 9
        assert data.read(2) == b'bb'
        with pytest.raises(ValueError):
            data.seek(-1)
    assert reads == [
        dict(phase='read', offset=0, length=worker.READ_SIZE),
        dict(phase='read', offset=size - 4, length=4),
        dict(phase='read', offset=7, length=worker.READ_SIZE),
    ]


def test_seek_protocol_caps_large_requests_and_rejects_truncated_blocks(monkeypatch):
    reads = []
    monkeypatch.setattr(worker, 'emit', lambda **event: reads.append(event))
    size = 2 * worker.READ_SIZE + 10
    with worker.recording_input(io.BytesIO(b'x' * (size - 1)), ['--seek', str(size)]) as data:
        assert data.read(size - 10) == b'x' * (size - 10)
        with pytest.raises(OSError):
            data.read(10)
    assert [r['length'] for r in reads] == [worker.READ_SIZE, worker.READ_SIZE, 10]


@pytest.mark.parametrize('args', [[], ['0'], ['-1'], ['large'], [str(2**53)], ['1', '2']])
def test_invalid_seek_arguments(args):
    with pytest.raises(worker.SpeechError, match='invalid_audio'):
        worker.recording_input(io.BytesIO(), ['--seek', *args])


def test_only_local_audio_formats_allowed():
    av = SimpleNamespace(open=lambda data, **kwargs: kwargs)
    options = worker.open_audio(av, io.BytesIO())
    with pytest.raises(PermissionError):
        options['io_open']('file:///etc/hosts', 0, {})
    config = options['container_options']
    assert config['protocol_whitelist'] == 'none'
    assert config['enable_drefs'] == '0'
    assert set(config['format_whitelist'].split(',')) == {
        'aac', 'flac', 'matroska', 'webm', 'mov', 'mp4', 'm4a', '3gp', '3g2', 'mj2', 'mp3', 'ogg', 'wav',
    }


def test_model_requires_local_tokenizer_and_cpu_only(tmp_path, monkeypatch):
    calls = []

    def model(path, **options):
        calls.append((path, options))

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=model))
    for name in ('model.bin', 'config.json'):
        (tmp_path / name).touch()
    with pytest.raises(worker.SpeechError, match='unavailable'):
        worker.load_model(tmp_path)
    assert not calls
    (tmp_path / 'tokenizer.json').touch()
    worker.load_model(tmp_path)
    assert calls == [(str(tmp_path), dict(device='cpu', compute_type='int8',
                                         cpu_threads=2, num_workers=1, local_files_only=True))]


def test_duration_bounded_with_and_without_metadata():
    av = SimpleNamespace(time_base=1_000_000)
    container = SimpleNamespace(duration=None)
    stream = SimpleNamespace(duration=4 * 3600 + 1, time_base=1)
    with pytest.raises(worker.SpeechError, match='too_long'):
        worker.duration(av, container, stream)
    stream.duration = None
    assert worker.duration(av, container, stream) is None
    np = SimpleNamespace(int16=int, empty=lambda *args, **kwargs: [])
    frame = SimpleNamespace(samples=worker.RATE * 4 * 3600 + 1)
    with pytest.raises(worker.SpeechError, match='too_long'):
        next(worker.windows(np, [frame]))
    with pytest.raises(worker.SpeechError, match='invalid_audio'):
        next(worker.windows(np, []))


class Chunk:
    def __init__(self, value):
        self.value = value

    def __len__(self):
        return worker.RATE

    def astype(self, dtype):
        return dtype(self.value)


def test_transcript_emits_new_text_only_and_keeps_silent_time(monkeypatch):
    events = []
    monkeypatch.setattr(worker, 'emit', lambda **event: events.append(event))
    np = SimpleNamespace(float32=float, max=lambda value: value, abs=abs)
    with pytest.raises(worker.SpeechError, match='no_speech'):
        worker.recognize(None, np, [Chunk(0)], 1)
    events.clear()

    def transcribe(audio, **kwargs):
        assert kwargs['vad_filter'] and kwargs['language'] == 'ru'
        return [SimpleNamespace(end=.25, text=' Тест'), SimpleNamespace(end=.5, text=' два ')], None

    monkeypatch.setattr(worker, 'load_model', lambda _: SimpleNamespace(transcribe=transcribe))
    worker.recognize(None, np, [Chunk(0), Chunk(3200)], None)
    outputs = [e for e in events if e['text']]
    assert [(e['text'], e['seconds']) for e in outputs] == [('Тест', 1.25), ('два', 1.5)]
    assert all(e['total'] is None and e['percent'] is None for e in outputs)
    assert events[-1] == dict(phase='speech', seconds=2, total=2, percent=100, text='')


def test_sound_labels_are_not_speech_and_small_can_retry_with_a_wider_beam(monkeypatch, tmp_path):
    np = SimpleNamespace(float32=float, max=lambda value: value, abs=abs)
    events, options = [], []
    labels = ['[Музыка]', '(музыка)', ' [ШУМ] [музыка] ', '♪ ♫', '…', '[Music].', '*смех*']

    def transcribe(audio, **kwargs):
        options.append(kwargs)
        return [SimpleNamespace(end=0.1, text=s) for s in labels], None

    monkeypatch.setattr(worker, 'load_model', lambda _: SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(worker, 'emit', lambda **event: events.append(event))
    with pytest.raises(worker.SpeechError, match='no_speech'):
        worker.recognize(tmp_path / 'base', np, [Chunk(2000)], 1)
    assert not any(e['text'] for e in events)
    spoken = ['Музыка', '[музыка] Проверьте запись.', 'Да.', '42']
    labels.extend(spoken)
    worker.recognize(tmp_path / 'small', np, [Chunk(2000)], 1)
    assert [e['text'] for e in events if e['text']] == spoken
    assert [o['beam_size'] for o in options] == [1, 3]
    assert options[1]['vad_parameters']['threshold'] < options[0]['vad_parameters']['threshold']


def test_worker_errors_exclude_raw_data(monkeypatch, capsys):
    def fail(*args):
        raise RuntimeError('private transcript or filename')

    monkeypatch.setattr(worker, 'run', fail)
    monkeypatch.setattr(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(b'private recording')))
    worker.main()
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {'phase': 'error', 'code': 'failed'}
    assert not captured.err
