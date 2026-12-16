"""Stage pinned browser-only speech recognition assets. No user audio is handled here."""
import hashlib
from pathlib import Path
import shutil
import tarfile
import tempfile

import httpx

DEST = Path(__file__).resolve().parents[1] / "superagent/web/static/speech-v1"
PACKAGE = "https://registry.npmjs.org/@huggingface/transformers/-/transformers-3.8.1.tgz"
MODEL = "https://huggingface.co/Xenova/whisper-base/resolve/64da57285918e20ea79ea5c88eed7197933abaa8/"
DIST = {
    "transformers.min.js": "aa5002b70e789798da263f5f99c62bd3e8fcd0c119258a493c40c180648365fa",
    "ort-wasm-simd-threaded.jsep.mjs": "08fb86ec433c78bfb032c5d84a68b8e8e5a8d81268fa39e24314179a5767a5b9",
    "ort-wasm-simd-threaded.jsep.wasm": "c46655e8a94afc45338d4cb2b840475f88e5012d524509916e505079c00bfa39",
    "LICENSE": "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
}
WEIGHTS = {
    "config.json": "d1d347fdb422e6347c2f843a90d375aa67ea3f4b3e20d2c3075f9a9f6243685b",
    "tokenizer.json": "27fc476bfe7f17299480be2273fc0608e4d5a99aba2ab5dec5374b4482d1a566",
    "tokenizer_config.json": "2a4c4281cf9f51ac6ccc406fdc711a087afe6530f671fa7b80953edc498275ce",
    "generation_config.json": "3bba359e33fdd6dc1c10f71846a477d339b0242f462f70ea1dd73274caa38d05",
    "preprocessor_config.json": "a6a76d28c93edb273669eb9e0b0636a2bddbb1272c3261e47b7ca6dfdbac1b8d",
    "onnx/encoder_model_quantized.onnx": "3e345e977b55620a37c0c2b2af0644e019afdfad562dcf71eb929bb7274285f9",
    "onnx/decoder_model_merged_quantized.onnx": "a6beb6baabb66f00b6a686d828c95ffca6146d51900cbad0266cad38f64cf861",
}


def valid(path, digest):
    if not path.is_file():
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def download(url, path, digest):
    with httpx.stream('GET', url, follow_redirects=True, timeout=90) as response:
        if response.status_code != 200:
            raise RuntimeError(f'{path.name} HTTP {response.status_code}')
        with path.open('wb') as out:
            for chunk in response.iter_bytes():
                out.write(chunk)
    if not valid(path, digest):
        raise RuntimeError(f'Ошибка контрольной суммы {path.name}')


def prepare():
    files = {**DIST, **{'model/' + name: digest for name, digest in WEIGHTS.items()}}
    if all(valid(DEST / name, digest) for name, digest in files.items()):
        return
    print('Подготовка локальной транскрибации Whisper…')
    with tempfile.TemporaryDirectory(dir=DEST.parent) as tmp:
        stage = Path(tmp)
        bundle = stage / 'transformers.tgz'
        download(PACKAGE, bundle, '207714c36765b87accfd9b7b0672c3505805af97140990e0d9f8ac6e3cd5471e')
        with tarfile.open(bundle) as archive:
            for name in DIST:
                member = 'package/LICENSE' if name == 'LICENSE' else 'package/dist/' + name
                with archive.extractfile(member) as src, (stage / name).open('wb') as out:
                    shutil.copyfileobj(src, out)
                if not valid(stage / name, DIST[name]):
                    raise RuntimeError(f'Ошибка контрольной суммы {name}')
        (stage / 'model/onnx').mkdir(parents=True)
        for name, digest in WEIGHTS.items():
            download(MODEL + name, stage / 'model' / name, digest)
        (DEST / 'model/onnx').mkdir(parents=True, exist_ok=True)
        for name in files:
            (stage / name).replace(DEST / name)


if __name__ == '__main__':
    prepare()
