"""Editable PowerPoint layouts with optional generated illustrations."""

import io
import re
from pathlib import Path
from typing import Annotated, Literal

from PIL import Image, ImageOps
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_AUTO_SIZE, MSO_ANCHOR
from pptx.util import Inches, Pt
from pydantic import Field, StringConstraints, ValidationError, model_validator

from superagent.gateway.models import StrictModel

from .model_media import generate_image_bytes
from .office_files import OfficeFiles


_W, _H = 13.33333, 7.5
_MARGIN = .76
_COLOR = Annotated[str, Field(pattern=r'^#[a-fA-F0-9]{6}$')]
_POINT = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=90)]
_WHITE, _INK = '#FFFFFF', '#111827'
_INVALID_XML = re.compile(r'[\x00-\x08\x0B\x0C\x0E-\x1F\uD800-\uDFFF\uFFFE\uFFFF]')


class Slide(StrictModel):
    layout: Literal['cover', 'split', 'columns', 'statement']
    title: str = Field(min_length=1, max_length=90)
    subtitle: str = Field(default='', max_length=155)
    points: list[_POINT] = Field(default_factory=list, max_length=4)
    illustration: str = Field(default='', max_length=1400)
    notes: str = Field(default='', max_length=2500)

    @model_validator(mode='after')
    def check_layout(self):
        if not self.title.strip():
            raise ValueError('У каждого слайда должен быть заголовок')
        if self.illustration.strip() and self.layout not in ('cover', 'split'):
            raise ValueError('Иллюстрация помещается на слайд cover или split')
        return self


class Design(StrictModel):
    topic: str = Field(min_length=1, max_length=160)
    style: str = Field(min_length=1, max_length=350)
    theme: Literal['light', 'dark']
    accent: _COLOR
    secondary: _COLOR
    slides: list[Slide] = Field(min_length=1, max_length=20)


class PresentationPlan(StrictModel):
    name: str = Field(min_length=6, max_length=180)
    design: Design

    @model_validator(mode='after')
    def check_plan(self):
        if any(ord(char) < 32 or char in '/\\' for char in self.name) or Path(self.name).suffix.lower() != '.pptx':
            raise ValueError('Укажите имя файла с расширением .pptx без каталогов')
        texts = [self.name, self.design.topic, self.design.style]
        for slide in self.design.slides:
            texts.extend((slide.title, slide.subtitle, slide.illustration, slide.notes, *slide.points))
        if any(_INVALID_XML.search(text) for text in texts):
            raise ValueError('Замените недопустимые управляющие символы в тексте презентации')
        if len(self.illustrations()) > 5:
            raise ValueError('В одну презентацию можно включить до пяти генерируемых иллюстраций')
        return self

    def illustrations(self):
        return [(index, slide) for index, slide in enumerate(self.design.slides, 1) if slide.illustration.strip()]

    def image_request(self, slide):
        design = self.design
        return {
            'prompt': (
                f'Создай иллюстрацию для презентации на тему «{design.topic}». '
                f'Содержание слайда — «{slide.title}». Общий стиль — {design.style}. '
                f'Палитра — {design.accent} и {design.secondary}, тема {design.theme}. '
                f'Описание иллюстрации — {slide.illustration.strip()}\n'
                'Центрируй главный объект, оставь запас по краям для кадрирования. '
                'Только иллюстрация, без надписей, логотипов и водяных знаков.'
            ),
            'size': '1024x1536' if slide.layout == 'cover' else '1024x1024',
        }

    def preview(self, config):
        from superagent.core.providers.pool import resolve_provider

        settings = config.image_generation
        illustrations = self.illustrations()
        provider = resolve_provider(config, settings.provider)
        if illustrations and (not settings.enabled or not provider or provider.type != 'openai'):
            raise ValueError('Настройте провайдер изображений в разделе «Подключения → Модели».')
        preview = {'name': self.name, 'slide_count': len(self.design.slides), 'image_count': len(illustrations)}
        if illustrations:
            preview.update({
                'provider': settings.provider, 'model': settings.model, 'api_url': provider.base_url,
                'illustrations': [{'slide': index, 'prompt': self.image_request(slide)['prompt']} for index, slide in illustrations],
                'notice': 'Провайдер получит описания иллюстраций. За генерацию может взиматься плата.',
            })
        return preview


def validate_plan(payload):
    try:
        return PresentationPlan.model_validate(payload)
    except ValidationError as exc:
        problems = ['.'.join(map(str, item['loc'])) + ' — ' + item['msg']
                    for item in exc.errors(include_url=False, include_input=False)[:5]]
        raise ValueError('Проверьте план презентации. ' + ' | '.join(problems)) from None


def _rgb(value):
    return RGBColor.from_string(value.lstrip('#').upper())


def _mix(base, color, strength):
    return '#' + ''.join(f'{round(a + (b - a) * strength):02X}' for a, b in zip(_rgb(base), _rgb(color)))


def _shape(slide, x, y, w, h, color, kind=MSO_SHAPE.RECTANGLE):
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(color)
    shape.line.fill.background()


def _text(slide, text, x, y, w, h, size, color, *, bold=False):
    if not text:
        return
    frame = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)).text_frame
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    frame.text = text
    for paragraph in frame.paragraphs:
        paragraph.font.name = 'Arial'
        paragraph.font.size = Pt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = _rgb(color)


def _picture(slide, data, description, x, y, width, height):
    with Image.open(io.BytesIO(data)) as original:
        foreground = original.convert('RGBA')
        background = Image.new('RGBA', foreground.size, _WHITE)
        background.alpha_composite(foreground)
        image = ImageOps.fit(background.convert('RGB'), (round(width * 142), round(height * 142)), Image.Resampling.LANCZOS)
        stream = io.BytesIO()
        image.save(stream, format='JPEG', quality=91, optimize=True)
    stream.seek(0)
    picture = slide.shapes.add_picture(stream, Inches(x), Inches(y), Inches(width), Inches(height))
    picture._element.nvPicPr.cNvPr.set('descr', description)


def _points(slide, points, x, y, width, color, accent, *, step=.79):
    for index, point in enumerate(points):
        row_y = y + index * step
        _shape(slide, x, row_y + .27, .11, .11, accent, MSO_SHAPE.OVAL)
        _text(slide, point, x + .27, row_y, width - .27, step - .08, 19, color)


def _render(deck, design, item, data, index):
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    dark = design.theme == 'dark'
    base = _INK if dark else _WHITE
    ink = _WHITE if dark else _INK
    background = _mix(base, design.accent, .10 if dark else .045)
    accent = design.accent
    accent_ink = _mix(accent, ink, .66)
    shade = _mix(background, design.secondary, .19)
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = _rgb(background)
    m = _MARGIN
    content_width = _W - 2 * m

    if item.layout == 'cover':
        _shape(slide, 7.2, 0, _W - 7.2, _H, accent)
        if data:
            _picture(slide, data, item.illustration, 7.2, 0, _W - 7.2, _H)
        else:
            _shape(slide, 8.03, .76, 4.45, 4.45, design.secondary, MSO_SHAPE.OVAL)
            _shape(slide, 9.91, 4.45, 2.45, 2.45, shade, MSO_SHAPE.OVAL)
        _shape(slide, m, .86, .86, .09, accent)
        _text(slide, item.title, m, 1.14, 6.03, 2.38, 40, ink, bold=True)
        _text(slide, item.subtitle, m, 3.53, 5.94, 1.04, 19, ink)
        _points(slide, item.points, m, 4.63, 5.96, ink, accent, step=.64)
    elif item.layout == 'statement':
        slide.background.fill.fore_color.rgb = _rgb(_mix(base, accent, .18))
        _shape(slide, m, .90, .12, 5.62, accent)
        _text(slide, item.title, m + .41, 1.12, content_width - .55, 2.0, 40, ink, bold=True)
        _text(slide, item.subtitle, m + .41, 3.18, content_width - .95, .92, 23, ink)
        _points(slide, item.points, m + .41, 4.24, content_width - .95, ink, accent, step=.63)
    else:
        _shape(slide, m, .65, .60, .08, accent)
        _text(slide, item.title, m, .94, content_width, 1.2, 32, ink, bold=True)
        if item.layout == 'split' and data:
            picture_left = index % 2 == 0
            picture_x, text_x = (m, 6.32) if picture_left else (7.47, m)
            _picture(slide, data, item.illustration, picture_x, 2.39, 5.10, 4.51)
            _text(slide, item.subtitle, text_x, 2.39, 5.82, 1.02, 20, ink)
            _points(slide, item.points, text_x, 3.45 if item.subtitle else 2.47, 5.82, ink, accent)
        else:
            _text(slide, item.subtitle, m, 2.32, content_width, .90, 20, ink)
            if item.layout == 'columns' and len(item.points) > 1:
                width = (content_width - .38 * (len(item.points) - 1)) / len(item.points)
                for position, point in enumerate(item.points):
                    x = m + position * (width + .38)
                    _shape(slide, x, 3.57, width, 2.50, shade)
                    _shape(slide, x, 3.57, width, .06, accent if position % 2 == 0 else design.secondary)
                    _text(slide, point, x + .21, 3.89, width - .42, 1.83, 20, ink, bold=True)
            else:
                _points(slide, item.points, m, 3.4 if item.subtitle else 2.42, content_width, ink, accent)
        _text(slide, str(index), _W - 1.0, 7.02, .38, .22, 10, accent_ink, bold=True)
    if item.notes:
        slide.notes_slide.notes_text_frame.text = item.notes


def presentation_events(root, config, plan, stopped):
    if root is None:
        raise ValueError('Нужно личное пространство для сохранения презентации')
    pictures, missing = {}, []
    for index, slide in plan.illustrations():
        if stopped():
            raise PermissionError('Генерация презентации остановлена')
        yield {'type': 'phase', 'phase': 'presentation_illustrating'}
        try:
            pictures[index] = generate_image_bytes(config, plan.image_request(slide), timeout=115, stopped=stopped)
        except ValueError as exc:
            missing.append({'slide': index, 'reason': str(exc)})
    if stopped():
        raise PermissionError('Генерация презентации остановлена')
    yield {'type': 'phase', 'phase': 'presentation_layout'}
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(_W), Inches(_H)
    deck.core_properties.title = plan.design.topic
    for index, slide in enumerate(plan.design.slides, 1):
        _render(deck, plan.design, slide, pictures.get(index), index)
    stream = io.BytesIO()
    deck.save(stream)
    if stopped():
        raise PermissionError('Генерация презентации остановлена')
    return {
        'file': OfficeFiles(root).save_stream(plan.name, stream),
        'slide_count': len(plan.design.slides), 'generated_images': len(pictures), 'missing_images': missing,
    }
