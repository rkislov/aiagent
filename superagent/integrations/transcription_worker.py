"""Isolated speech worker. Read one recording or requested byte ranges from stdin."""

import io
import json
import os
from pathlib import Path
import re
import sys


RATE = 16_000
MAX_BYTES = 200 * 1024**2
READ_SIZE = 1024**2
MAX_SECONDS = 4 * 3600
WINDOW = 28 * RATE
FORMATS = 'aac,flac,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,mp3,ogg,wav'
SOUND_LABEL = re.compile(
    r'[\[(\*]\s*(?:(?:звучит |играет |фоновая )?музыка|шумы?|смех|тишина|пауза|'
    r'аплодисменты|неразборчиво|неразборчивая речь|без звука|music|noise|laughter|silence|'
    r'applause|inaudible)\s*[\])\*]', re.IGNORECASE,
)


class SpeechError(Exception):
    pass


def emit(**event):
    print(json.dumps(event, ensure_ascii=True), flush=True)


class RecordingReader(io.RawIOBase):
    """Seek without copying a complete recording into the decoder process."""

    def __init__(self, source, size):
        if not 0 < size < 2**53:
            raise SpeechError('invalid_audio')
        self.source = source
        self.size = size
        self.position = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=os.SEEK_SET):
        if whence == os.SEEK_CUR:
            offset += self.position
        elif whence == os.SEEK_END:
            offset += self.size
        elif whence != os.SEEK_SET:
            raise ValueError('invalid seek mode')
        if offset < 0:
            raise ValueError('negative seek position')
        self.position = offset
        return offset

    def readinto(self, target):
        length = min(len(target), READ_SIZE, self.size - self.position)
        if length <= 0:
            return 0
        emit(phase='read', offset=self.position, length=length)
        # stdin is buffered. An incomplete reply means the parent closed the pipe.
        n = self.source.readinto(memoryview(target)[:length])
        if n != length:
            raise OSError('incomplete recording block')
        self.position += n
        return n


def recording_input(source, args):
    if args[:1] == ['--seek']:
        if len(args) != 2 or not args[1].isdecimal() or len(args[1]) > 16:
            raise SpeechError('invalid_audio')
        # Batch PyAV's small sequential reads, but allow a jump to the M4A index.
        return io.BufferedReader(RecordingReader(source, int(args[1])), buffer_size=READ_SIZE)
    return read_recording(source)


def read_recording(source):
    # M4A can store the index at the end. Keep one seekable compressed copy.
    data = io.BytesIO()
    while block := source.read(1024**2):
        if data.tell() + len(block) > MAX_BYTES:
            raise SpeechError('too_large')
        data.write(block)
    if not data.tell():
        raise SpeechError('invalid_audio')
    data.seek(0)
    return data


def deny_external(*args):
    raise PermissionError('External media disabled')


def open_audio(av, data):
    # The allowlist must apply before opening the demuxer. Playlists may try
    # to read other resources even while probing the first stream.
    return av.open(data, mode='r', io_open=deny_external, container_options={
        'format_whitelist': FORMATS, 'protocol_whitelist': 'none',
        'enable_drefs': '0', 'use_absolute_path': '0', 'max_streams': '8',
    })


def duration(av, container, stream):
    if stream.duration and stream.time_base:
        seconds = float(stream.duration * stream.time_base)
    elif container.duration:
        seconds = container.duration / av.time_base
    else:
        return None
    if seconds > MAX_SECONDS:
        raise SpeechError('too_long')
    return seconds if seconds > 0 else None


def decode(av, container, stream):
    resampler = av.AudioResampler(format='s16', layout='mono', rate=RATE)
    for frame in container.decode(stream):
        if not 4000 <= frame.sample_rate <= 192000 or len(frame.layout.channels) > 8:
            raise SpeechError('invalid_audio')
        frame.pts = None
        yield from resampler.resample(frame)
    yield from resampler.resample(None)


def windows(np, frames):
    # Keep one small PCM buffer even for recordings with no duration metadata.
    samples = np.empty(WINDOW, dtype=np.int16)
    count = filled = 0
    for frame in frames:
        count += frame.samples
        if count > MAX_SECONDS * RATE:
            raise SpeechError('too_long')
        pcm = np.frombuffer(frame.planes[0], dtype=np.int16, count=frame.samples)
        while pcm.size:
            size = min(pcm.size, WINDOW - filled)
            samples[filled:filled + size] = pcm[:size]
            pcm = pcm[size:]
            filled += size
            if filled == WINDOW:
                # Cut in the quietest 100 ms near the end. Carry all remaining
                # samples to the next window, with no overlapping transcript.
                width = RATE // 10
                tail = samples[-3 * RATE:].astype(np.float32).reshape(-1, width)
                quiet = int(np.argmin(np.sum(tail * tail, axis=1)))
                cut = WINDOW - 3 * RATE + quiet * width + width // 2
                yield samples[:cut]
                filled = WINDOW - cut
                samples[:filled] = samples[cut:]
    if filled:
        yield samples[:filled]
    if not count:
        raise SpeechError('invalid_audio')


def load_model(directory):
    # Missing tokenizer.json would otherwise trigger a tokenizer hub lookup.
    if not all((directory / name).is_file() for name in ('model.bin', 'tokenizer.json', 'config.json')):
        raise SpeechError('unavailable')
    try:
        from faster_whisper import WhisperModel
        return WhisperModel(str(directory), device='cpu', compute_type='int8',
                            cpu_threads=2, num_workers=1, local_files_only=True)
    except Exception:
        raise SpeechError('unavailable') from None


def recognize(directory, np, chunks, total):
    model = None
    spoken = False
    position = 0
    small = directory is not None and directory.name == 'small'

    def progress(seconds, text=''):
        percent = min(99, int(seconds * 100 / total)) if total else None
        emit(phase='speech', seconds=round(seconds, 3), total=total, percent=percent, text=text)

    progress(0)
    for chunk in chunks:
        start = position / RATE
        position += len(chunk)
        end = position / RATE
        audio = chunk.astype(np.float32) / 32768.0
        if np.max(np.abs(audio)) > 0.002:
            if model is None:
                model = load_model(directory)
            try:
                segments, _ = model.transcribe(
                    audio, language='ru', task='transcribe', beam_size=3 if small else 1, best_of=1,
                    temperature=0.0, condition_on_previous_text=False, vad_filter=True,
                    vad_parameters={'min_speech_duration_ms': 100, 'min_silence_duration_ms': 500,
                                    'threshold': 0.4 if small else 0.5},
                )
                for segment in segments:
                    text = segment.text.strip()
                    # Cue-only segments are not speech. Preserve mixed segments verbatim.
                    if any(c.isalnum() for c in SOUND_LABEL.sub('', text)):
                        progress(min(end, start + segment.end), text)
                        spoken = True
            except Exception:
                raise SpeechError('failed') from None
        progress(end)
    if not spoken:
        raise SpeechError('no_speech')
    seconds = round(position / RATE, 3)
    emit(phase='speech', seconds=seconds, total=seconds, percent=100, text='')


def run(directory, data):
    try:
        import av
        import numpy as np
    except ImportError:
        raise SpeechError('unavailable') from None
    try:
        with open_audio(av, data) as container:
            if not container.streams.audio:
                raise SpeechError('invalid_audio')
            stream = container.streams.audio[0]
            stream.codec_context.thread_count = 1
            total = duration(av, container, stream)
            recognize(directory, np, windows(np, decode(av, container, stream)), total)
    except (av.error.FFmpegError, OSError, ValueError, OverflowError):
        raise SpeechError('invalid_audio') from None


def main():
    try:
        with recording_input(sys.stdin.buffer, sys.argv[2:]) as data:
            run(Path(sys.argv[1]), data)
        emit(phase='done')
    except SpeechError as exc:
        emit(phase='error', code=str(exc))
    except Exception:
        emit(phase='error', code='failed')


if __name__ == '__main__':
    # Keep a native codec or inference crash from persisting the recording.
    if os.name == 'posix':
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # Native decoder diagnostics may contain filenames or attachment metadata.
    with open(os.devnull, 'wb') as sink:
        os.dup2(sink.fileno(), 2)
    os.environ.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                      HF_HUB_DISABLE_PROGRESS_BARS='1', TOKENIZERS_PARALLELISM='false',
                      OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1', OMP_NUM_THREADS='2',
                      VECLIB_MAXIMUM_THREADS='1')
    main()
