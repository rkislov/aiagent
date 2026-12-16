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


def test_worker_errors_exclude_raw_data(monkeypatch, capsys):
    def fail(*args):
        raise RuntimeError('private transcript or filename')

    monkeypatch.setattr(worker, 'run', fail)
    monkeypatch.setattr(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(b'private recording')))
    worker.main()
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {'phase': 'error', 'code': 'failed'}
    assert not captured.err
