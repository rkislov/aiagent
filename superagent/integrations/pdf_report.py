"""Export an A4 Markdown report, with images from the user's workspace."""

import io
import re
from urllib.parse import urlsplit

from .document_import import export_pdf
from .model_media import image_path
from .word_report import report_bytes


GENERATED_IMAGE = re.compile(r'/api/images/([a-f0-9]{32})')


def report_pdf(root, markdown, *, source_origin=None):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.image.image import Image
    from docx.shared import Mm

    def illustration(paragraph, node):
        try:
            source = urlsplit(node.attrGet('src') or '')
        except ValueError:
            return False
        if (source.scheme or source.netloc) and f'{source.scheme}://{source.netloc}' != source_origin:
            return False
        match = GENERATED_IMAGE.fullmatch(source.path)
        if not match:
            return False
        try:
            path = image_path(root, match[1])
        except ValueError:
            return False
        picture = Image.from_file(str(path))
        scale = min(Mm(174) / picture.width, Mm(225) / picture.height)
        if not paragraph.text.strip():
            paragraph.clear()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        shape = paragraph.add_run().add_picture(str(path), width=round(picture.width * scale))
        shape._inline.docPr.set('descr', node.content)
        return True

    word = report_bytes(markdown, a4=True, source_origin=source_origin, illustration=illustration, measure=False)
    return export_pdf('docx', io.BytesIO(word))
