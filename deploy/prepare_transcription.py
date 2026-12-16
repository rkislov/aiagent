"""Install the optional isolated CPU worker and verified multilingual model. Run at install time only."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import venv

import httpx

MODEL = 'https://huggingface.co/Systran/faster-whisper-base/resolve/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66/'
CHECKSUMS = {
    'config.json': '56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a',
    'vocabulary.txt': '34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913',
    'tokenizer.json': 'fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab',
    'model.bin': 'd01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9',
}


def verified(path, digest):
    if not path.is_file():
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == digest


def prepare():
    if sys.prefix == sys.base_prefix and not os.getenv('AIAGENT_SPEECH_DIR'):
        raise RuntimeError('Run from the aiagent virtual environment')
    root = Path(os.environ.get('AIAGENT_SPEECH_DIR', Path(sys.prefix) / 'aiagent-speech')).resolve()
    model = root / 'base'
    model.mkdir(mode=0o700, parents=True, exist_ok=True)
    python = root / 'venv/bin/python'
    if not python.is_file():
        venv.create(root / 'venv', with_pip=True, symlinks=True)
    subprocess.run([python, '-m', 'pip', 'install', '--disable-pip-version-check', '--only-binary=:all:',
                    '--no-cache-dir', '-q', 'faster-whisper==1.2.1',
                    # Preserve support for x86 VMs without the x86-64-v2 extensions.
                    'numpy==2.2.6; python_version < "3.14"', 'numpy==2.3.5; python_version >= "3.14"'], check=True)
    subprocess.run([python, '-I', '-c', 'import av, faster_whisper, numpy'], check=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for name, digest in CHECKSUMS.items():
            dest = model / name
            if verified(dest, digest):
                continue
            path = Path(tmp) / name
            with httpx.stream('GET', MODEL + name, follow_redirects=True, timeout=120) as response:
                response.raise_for_status()
                with path.open('wb') as stream:
                    for part in response.iter_bytes(1024 * 1024):
                        stream.write(part)
            if not verified(path, digest):
                raise ValueError('Ошибка проверки Whisper Base: ' + name)
            path.replace(dest)
    print('Server transcription ready', root)


if __name__ == '__main__':
    prepare()
