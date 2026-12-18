"""Offline document conversion and extraction for uploaded attachments."""

import codecs
import csv
import io
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from threading import BoundedSemaphore


CONVERT_FORMATS = {
    'doc': 'docx', 'dot': 'docx', 'dotx': 'docx', 'rtf': 'docx',
    'odt': 'docx', 'ott': 'docx', 'fodt': 'docx',
    'xls': 'xlsx', 'xlt': 'xlsx', 'xltx': 'xlsx', 'xlsb': 'xlsx',
    'ods': 'xlsx', 'ots': 'xlsx', 'fods': 'xlsx',
    'ppt': 'pptx', 'pps': 'pptx', 'pot': 'pptx', 'ppsx': 'pptx',
    'potx': 'pptx', 'odp': 'pptx', 'otp': 'pptx', 'fodp': 'pptx',
}
PDF_EXPORT_FORMATS = {'docx', 'xlsx', 'pptx', *CONVERT_FORMATS}
_PDF_EXPORT_SLOTS = BoundedSemaphore(2)
ODF_MIME = {
    'odt': 'application/vnd.oasis.opendocument.text',
    'ott': 'application/vnd.oasis.opendocument.text-template',
    'ods': 'application/vnd.oasis.opendocument.spreadsheet',
    'ots': 'application/vnd.oasis.opendocument.spreadsheet-template',
    'odp': 'application/vnd.oasis.opendocument.presentation',
    'otp': 'application/vnd.oasis.opendocument.presentation-template',
}
LEGACY_MIME = dict.fromkeys(('doc', 'dot'), 'application/msword') | dict.fromkeys(
    ('xls', 'xlt'), 'application/vnd.ms-excel') | dict.fromkeys(
    ('ppt', 'pps', 'pot'), 'application/vnd.ms-powerpoint')
OOXML_IMPORT_PARTS = {
    'dotx': 'word/document.xml', 'xltx': 'xl/workbook.xml', 'xlsb': 'xl/workbook.bin',
    'ppsx': 'ppt/presentation.xml', 'potx': 'ppt/presentation.xml',
}
MARKDOWN_FORMATS = ('md', 'markdown')
LINE_MIME = {'txt': 'text/plain', **dict.fromkeys(MARKDOWN_FORMATS, 'text/markdown')}
TEXT_MIME = LINE_MIME | {'csv': 'text/csv', 'tsv': 'text/tab-separated-values'}
IMPORT_MIME = ODF_MIME | LEGACY_MIME | TEXT_MIME | {
    **dict.fromkeys(('fodt', 'fods', 'fodp'), 'application/xml'),
    'dotx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.template',
    'xltx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.template',
    'xlsb': 'application/vnd.ms-excel.sheet.binary.macroenabled.12',
    'ppsx': 'application/vnd.openxmlformats-officedocument.presentationml.slideshow',
    'potx': 'application/vnd.openxmlformats-officedocument.presentationml.template',
    'rtf': 'application/rtf', 'pdf': 'application/pdf',
}
MAX_PDF_PAGES = 500
MAX_OCR_PAGES = 100
MAX_TOOL_OUTPUT = 4 * 1024 * 1024
MAX_FILE_MIB = 200
MAX_FILE = MAX_FILE_MIB * 1024 * 1024


def decode_text(data, *, preview=False):
    encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    try:
        value = codecs.getincrementaldecoder(encoding)().decode(data, final=not preview)
    except UnicodeDecodeError:
        try:
            value = data.decode('cp1251')
        except UnicodeDecodeError:
            raise ValueError('Не удалось определить кодировку текста') from None
    if any(ord(char) < 32 and char not in '\n\r\t' for char in value):
        raise ValueError('Файл содержит двоичные данные вместо текста')
    return value


def text_entries(extension, stream):
    value = decode_text(stream.read(MAX_TOOL_OUTPUT + 1))
    if len(value) > 500_000:
        raise ValueError('Текст превышает предел анализа в 500 000 символов')
    if extension in LINE_MIME:
        # Keep Markdown as source text, including indentation, fences and inline links.
        for line, text in enumerate(value.splitlines(), 1):
            if text.strip():
                yield f'line/{line}', text, None
        return
    delimiter = '\t'
    if extension == 'csv':
        try:
            delimiter = csv.Sniffer().sniff(value[:8192], delimiters=',;\t').delimiter
        except csv.Error:
            delimiter = ','
    try:
        for row, columns in enumerate(csv.reader(io.StringIO(value, newline=''), delimiter=delimiter, strict=True), 1):
            if row > 20_000 or len(columns) > 100:
                raise ValueError('Таблица превышает предел анализа: 20 000 строк / 100 колонок')
            for column, cell in enumerate(columns, 1):
                if cell.strip():
                    yield f'cell/{row}/{column}', cell, None
    except csv.Error:
        raise ValueError('Повреждён CSV/TSV или слишком длинное поле') from None


def _isolated_command(executable, args, work):
    if sys.platform.startswith('linux') and shutil.which('bwrap'):
        command = ['bwrap', '--unshare-all', '--die-with-parent', '--new-session',
                   '--clearenv', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp']
        for directory in ('/usr', '/bin', '/lib', '/lib64', '/etc/fonts', '/etc/libreoffice', '/var/cache/fontconfig'):
            if Path(directory).exists():
                command += ['--ro-bind', directory, directory]
        command += ['--bind', str(work), str(work), '--chdir', str(work)]
        for name, value in {'HOME': str(work), 'PATH': '/usr/bin:/bin', 'LC_ALL': 'C',
                            'OMP_THREAD_LIMIT': '1'}.items():
            command += ['--setenv', name, value]
        return ['prlimit', '--as=2000000000', f'--fsize={MAX_FILE}', '--',
                *command, '--', executable, *args]
    if sys.platform == 'darwin' and shutil.which('sandbox-exec'):
        paths = ('/System/Library', '/Library/Fonts', '/usr', '/bin', '/opt/homebrew',
                 '/Applications/LibreOffice.app', '/private/etc/fonts', '/dev')
        resources = ' '.join(f'(subpath {json.dumps(path)})' for path in (*paths, str(work)))
        profile = (f'(version 1) (deny default) (allow process*) (allow sysctl-read) '
                   f'(allow file-read* (literal "/")) '
                   f'(allow file-read-metadata) (allow file-read* file-map-executable {resources}) '
                   f'(allow file-write* (subpath {json.dumps(str(work))}) (literal "/dev/null"))')
        return ['sandbox-exec', '-p', profile, executable, *args]
    raise ValueError('Для офлайн-обработки документа нужна системная песочница')


def _run(tool, args, work, timeout):
    if timeout <= 0:
        raise ValueError('Превышено время обработки документа. Разделите его на несколько файлов.')
    executable = shutil.which(tool)
    if not executable and tool == 'soffice':
        bundled = Path('/Applications/LibreOffice.app/Contents/MacOS/soffice')
        if bundled.is_file():
            executable = str(bundled)
    if not executable:
        raise ValueError(f'На сервере отсутствует компонент обработки документов {tool}')
    command = _isolated_command(executable, args, work)
    environment = {'HOME': str(work), 'TMPDIR': str(work), 'PATH': '/usr/bin:/bin:/opt/homebrew/bin',
                   'LC_ALL': 'C', 'OMP_THREAD_LIMIT': '1'}
    try:
        with TemporaryFile(dir=work) as output, TemporaryFile(dir=work) as errors:
            result = subprocess.run(command, cwd=work, env=environment, stdin=subprocess.DEVNULL,
                                    stdout=output, stderr=errors, timeout=timeout, check=False)
            if result.returncode:
                errors.seek(0)
                message = errors.read(4096).lower()
                if b'password' in message:
                    raise ValueError('Документ защищён паролем')
                raise ValueError(f'{tool} не смог обработать документ')
            output.seek(0)
            data = output.read(MAX_TOOL_OUTPUT + 1)
    except subprocess.TimeoutExpired:
        raise ValueError('Превышено время обработки документа. Разделите его на несколько файлов.') from None
    except OSError:
        raise ValueError(f'Не удалось запустить компонент {tool}') from None
    if len(data) > MAX_TOOL_OUTPUT:
        raise ValueError('Результат обработки документа превышает допустимый размер')
    return data.decode('utf-8', errors='replace')


def _stage_input(stream, extension, work):
    source = work / f'document.{extension}'
    with source.open('wb') as output:
        shutil.copyfileobj(stream, output)
    return source


def convert_document(extension, stream):
    target = CONVERT_FORMATS[extension]
    return target, _convert_office(extension, stream, target)


def export_pdf(extension, stream, *, timeout=90):
    if extension not in PDF_EXPORT_FORMATS:
        raise ValueError('Для экспорта в PDF выберите документ Word, таблицу Excel или презентацию PowerPoint.')
    if not _PDF_EXPORT_SLOTS.acquire(blocking=False):
        raise ValueError('Сервер уже формирует PDF. Повторите экспорт чуть позже.')
    try:
        content = _convert_office(extension, stream, 'pdf', timeout=timeout)
    finally:
        _PDF_EXPORT_SLOTS.release()
    if not content.startswith(b'%PDF-'):
        raise ValueError('LibreOffice не вернул готовый файл PDF.')
    return content


def _convert_office(extension, stream, target, *, timeout=90):
    with TemporaryDirectory(prefix='aiagent-document-') as temporary:
        work = Path(temporary).resolve()
        source = _stage_input(stream, extension, work)
        profile = work / 'profile'
        (profile / 'user').mkdir(parents=True)
        (profile / 'user/registrymodifications.xcu').write_text(
            '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
            '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
            '</item></oor:items>', encoding='utf-8')
        _run('soffice', [f'-env:UserInstallation={profile.as_uri()}', '--headless', '--norestore',
                         '--convert-to', target, '--outdir', str(work), str(source)], work, timeout)
        result = work / f'document.{target}'
        if result.is_symlink() or not result.is_file() or result.stat().st_size > MAX_FILE:
            raise ValueError('Не удалось преобразовать документ. Проверьте формат и защиту паролем.')
        return result.read_bytes()


def pdf_entries(stream):
    with TemporaryDirectory(prefix='aiagent-pdf-') as temporary:
        work = Path(temporary).resolve()
        source = _stage_input(stream, 'pdf', work)
        deadline = time.monotonic() + 180
        info = _run('pdfinfo', [str(source)], work, 20)
        match = re.search(r'^Pages:\s+([0-9]+)', info, re.MULTILINE)
        if not match or not 1 <= int(match[1]) <= MAX_PDF_PAGES:
            raise ValueError(f'Для анализа PDF требуется от 1 до {MAX_PDF_PAGES} страниц')
        pages = int(match[1])
        content = _run('pdftotext', ['-layout', '-enc', 'UTF-8', str(source), '-'], work, 45)
        page_texts = content.split('\f')
        if len(page_texts) != pages + 1 or page_texts[-1].strip():
            raise ValueError('Не удалось определить границы страниц PDF')
        scan_pages = [index for index, value in enumerate(page_texts[:-1], 1)
                      if sum(char.isalnum() for char in value) < 30]
        if len(scan_pages) > MAX_OCR_PAGES:
            raise ValueError(f'В одном PDF можно распознать до {MAX_OCR_PAGES} страниц. Разделите скан на части.')
        scan_pages = set(scan_pages)
        for page, value in enumerate(page_texts[:-1], 1):
            kind = 'pdf_text'
            if page in scan_pages:
                raster = work / 'page'
                _run('pdftoppm', ['-f', str(page), '-l', str(page), '-singlefile', '-scale-to',
                                 '2400', '-gray', '-png', str(source), str(raster)],
                     work, min(20, deadline - time.monotonic()))
                recognized = _run('tesseract', [str(raster.with_suffix('.png')), 'stdout', '-l', 'rus+eng'],
                                  work, min(30, deadline - time.monotonic()))
                if sum(char.isalnum() for char in recognized) > sum(char.isalnum() for char in value):
                    value, kind = recognized, 'pdf_ocr'
            value = value.strip()
            if not value:
                yield f'page/{page}/1', '', 'pdf_empty'
            for start in range(0, len(value), 3500):
                yield f'page/{page}/{start // 3500 + 1}', value[start:start + 3500], kind


def image_entries(extension, stream):
    from .image_files import resized_image

    with TemporaryDirectory(prefix='aiagent-image-') as temporary:
        work = Path(temporary).resolve()
        raster = work / 'image.png'
        with resized_image(stream, extension, 3600) as image:
            image.save(raster, 'PNG')
        value = _run('tesseract', [str(raster), 'stdout', '-l', 'rus+eng'], work, 30).strip()
    if not value:
        yield 'image/1', '', 'image_empty'
    for start in range(0, len(value), 3500):
        yield f'image/{start // 3500 + 1}', value[start:start + 3500], 'image_ocr'
