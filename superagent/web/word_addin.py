"""Office add-in assets and request schemas."""

from io import BytesIO
from xml.sax.saxutils import quoteattr
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import Field

from superagent.gateway.models import StrictModel


WORD_FILES_PATH = '/api/v1/word/files'
WORD_PANEL = '/word/panel'
WORD_PAIR_PATH = '/api/v1/word/pair'
WORD_CSP = (
    "default-src 'self'; "
    "script-src 'self' https://officeapis.public.onecdn.static.microsoft https://appsforoffice.microsoft.com; "
    "style-src 'self' 'unsafe-inline'; connect-src 'self' https://officeapis.public.onecdn.static.microsoft https://appsforoffice.microsoft.com; "
    "img-src 'self' data:; "
    "frame-ancestors https://*.officeapps.live.com https://*.office.com https://*.microsoft365.com https://*.cloud.microsoft"
)


class WordSelection(StrictModel):
    text: str = Field(min_length=1, max_length=50_000)


class WordReview(StrictModel):
    agent: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    file_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    message: str = Field(min_length=1, max_length=10_000)


def require_word(request: Request):
    if not getattr(request.state, 'user', {}).get('word'):
        raise HTTPException(403, 'Создайте личный токен с разрешением «Надстройка Word»')


def register_word_addin(app, static, auth):
    def manifest_xml(request):
        source = str(request.base_url).rstrip('/')
        if not source.startswith('https://'):
            raise HTTPException(400, 'Для надстройки Word требуется HTTPS')
        xml = (static / 'word-manifest.xml').read_text(encoding='utf-8')
        for key, path in (('PANEL', WORD_PANEL), ('ROOT', '/'),
                          ('ICON', '/static/word-icon32.png'), ('ICON_HD', '/static/word-icon64.png')):
            xml = xml.replace(f'"{{{{{key}}}}}"', quoteattr(source + path))
        return xml

    @app.get('/word/manifest.xml')
    def word_manifest(request: Request):
        return Response(manifest_xml(request), media_type='application/xml', headers={
            'Content-Disposition': 'attachment; filename="aiagent-word.xml"',
            'Cache-Control': 'no-store',
        })

    @app.get('/word/aiagent-word.zip')
    def word_install_pack(request: Request):
        manifest = manifest_xml(request)
        buffer = BytesIO()
        with ZipFile(buffer, 'w', compression=ZIP_DEFLATED) as archive:
            archive.writestr('aiagent-word.xml', manifest)
            archive.write(static / 'word-install-windows.txt', 'Windows.txt')
            archive.write(static / 'word-install-macos.txt', 'macOS.txt')
        return Response(buffer.getvalue(), media_type='application/zip', headers={
            'Content-Disposition': 'attachment; filename="aiagent-word.zip"',
            'Cache-Control': 'no-store',
        })

    @app.get(WORD_PANEL)
    def word_panel():
        return FileResponse(static / 'word.html', headers={'Cache-Control': 'no-store'})

    @app.post(WORD_PAIR_PATH, status_code=201)
    def word_pair(request: Request):
        from superagent.client_tokens import pair_word_device
        scheme, _, credential = request.headers.get('authorization', '').partition(' ')
        result = pair_word_device(auth, credential) if scheme.lower() == 'bearer' else None
        if result is None:
            raise HTTPException(401, 'Код истёк, уже использован или не даёт доступ к Word')
        return result

    @app.post('/api/v1/word/disconnect')
    def word_disconnect(request: Request):
        from superagent.client_tokens import disconnect_word_device
        require_word(request)
        digest = request.state.user.get('word_device')
        if digest:
            disconnect_word_device(auth, digest)
        return {'ok': True}
