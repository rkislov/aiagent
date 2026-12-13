"""Build the unpacked Chrome extension ZIP served by aiagent."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


directory = Path(__file__).resolve().parent
destination = directory.parents[1] / 'superagent/web/static/aiagent-chrome-kad.zip'
with ZipFile(destination, 'w', compression=ZIP_DEFLATED) as archive:
    for name in ('manifest.json', 'worker.mjs', 'court.mjs', 'garant.mjs', 'garant-credentials.mjs', 'README.txt', 'native.mjs', 'options.html', 'options.mjs',
                 'macos/KadReader.swift', 'macos/Info.plist', 'macos/install.sh',
                 'windows/KadReader.cs', 'windows/Install.cmd'):
        info = ZipInfo('aiagent-kad/' + name)
        info.compress_type = ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        data = (directory / name).read_bytes()
        if name.endswith('.cmd'):
            data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        archive.writestr(info, data)
