"""Verify the shipped Windows installer and Chrome's binary protocol."""

import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import winreg
from zipfile import ZipFile


ORIGIN = 'chrome-extension://hdbmglkhlgkkilmnebmpiclhbjdinbkp/'
HOST_KEY = r'Software\Google\Chrome\NativeMessagingHosts\com.aiagent.kad_reader'
ARCHIVE = Path(__file__).resolve().parents[3] / 'superagent/web/static/aiagent-chrome-kad.zip'


def call(binary, origin, **request):
    message = json.dumps(request).encode()
    result = subprocess.run([binary, origin], input=struct.pack('<I', len(message)) + message,
                            capture_output=True, check=True, timeout=15)
    if not result.stdout:
        return None
    header = result.stdout[:4]
    assert len(header) == 4, result.stdout
    size, = struct.unpack('<I', header)
    assert size == len(result.stdout) - 4, result.stdout
    return json.loads(result.stdout[4:]).get('status')


with TemporaryDirectory(prefix='aiagent KAD ') as temp:
    with ZipFile(ARCHIVE) as archive:
        archive.extractall(temp)
    installer = Path(temp, 'aiagent-kad/windows/Install.cmd')
    subprocess.run([str(installer)], check=True, timeout=60)

with winreg.OpenKey(winreg.HKEY_CURRENT_USER, HOST_KEY) as key:
    config_path, _ = winreg.QueryValueEx(key, '')
manifest = json.loads(Path(config_path).read_text(encoding='utf-8'))
assert manifest['type'] == 'stdio' and manifest['allowed_origins'] == [ORIGIN], manifest
binary = manifest['path']

status = call(binary, ORIGIN, action='status')
assert status == 'available', f'Native status: {status!r}'
assert call(binary, 'chrome-extension://untrusted/', action='status') is None

pdf_path = '/Document/Pdf/a0e3ca9d-056b-4aa9-b26a-57c0b9a2c992/b7fcc959-8dc8-4721-9747-57cadca2c68d/decision.pdf'
for prefix in ('https://kad.arbitr.ru.example', 'https://someone@kad.arbitr.ru', 'http://kad.arbitr.ru'):
    assert call(binary, ORIGIN, action='read', url=prefix + pdf_path) == 'invalid'
assert call(binary, ORIGIN, action='read', url='https://kad.arbitr.ru' + pdf_path) in {'tab_changed', 'pending'}
