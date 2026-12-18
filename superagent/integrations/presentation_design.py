"""Editable PowerPoint layouts with optional generated illustrations."""

import io
import re
from pathlib import Path
from typing import Annotated, Literal

from PIL import Image
from pptx import Presentation
from pptx.util import Inches
from pydantic import BeforeValidator, Field, StringConstraints, ValidationError, field_validator, model_validator

from superagent.gateway.models import StrictModel

from .model_media import generate_image_bytes
from .office_files import OfficeFiles
from .presentation_content import normalize_breaks
from .presentation_layout import (
    WIDTH, HEIGHT, exhibit_geometry, heading_height, prepare_picture, render, render_metric,
    structured_columns, table_geometry,
)

_COLOR = Annotated[str, Field(pattern=r'^#[a-fA-F0-9]{6}$')]
_POINT = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150),
                   BeforeValidator(normalize_breaks)]
_INVALID_XML = re.compile(r'[\x00-\x08\x0B\x0C\x0E-\x1F\uD800-\uDFFF\uFFFE\uFFFF]')
_NUMBER = Annotated[float, Field(strict=True, allow_inf_nan=False)]
_COLUMN = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32), BeforeValidator(normalize_breaks)]
_CATEGORY = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24), BeforeValidator(normalize_breaks)]
_CELL = Annotated[str, StringConstraints(strip_whitespace=True, max_length=52), BeforeValidator(normalize_breaks)]


class Series(StrictModel):
    name: _COLUMN
    values: list[_NUMBER] = Field(min_length=2, max_length=8)


class Chart(StrictModel):
    kind: Literal['bar', 'column', 'line']
    categories: list[_CATEGORY] = Field(min_length=2, max_length=8)
    series: list[Series] = Field(min_length=1, max_length=3)
    unit: str = Field(default='', max_length=16)

    @model_validator(mode='after')
    def check_data(self):
        if any(len(s.values) != len(self.categories) for s in self.series):
            raise ValueError('Укажите по одному числу на каждую категорию в каждом ряду')
        if len(set(self.categories)) != len(self.categories) or len({s.name for s in self.series}) != len(self.series):
            raise ValueError('Уточните повторяющиеся названия категорий или рядов')
        if any(c in self.unit for c in '"\\;[]\r\n'):
            raise ValueError('Укажите единицу измерения обычным текстом')
        return self


class Table(StrictModel):
    headers: list[_COLUMN] = Field(min_length=2, max_length=5)
    rows: list[Annotated[list[_CELL | _NUMBER], Field(min_length=2, max_length=5)]] = Field(min_length=1, max_length=6)

    @model_validator(mode='after')
    def check_rows(self):
        if any(len(row) != len(self.headers) for row in self.rows):
            raise ValueError('Число ячеек в каждой строке должно совпадать с числом заголовков')
        return self


class Slide(StrictModel):
    layout: Literal['cover', 'split', 'columns', 'statement', 'table', 'chart', 'compare', 'timeline', 'metric']
    title: str = Field(min_length=1, max_length=90)
    subtitle: str = Field(default='', max_length=155)
    points: list[_POINT] = Field(default_factory=list, max_length=5)
    illustration: str = Field(default='', max_length=1400)
    notes: str = Field(default='', max_length=2500)
    table: Table | None = None
    chart: Chart | None = None
    source_slide: int | None = Field(default=None, ge=1, strict=True)

    _text = field_validator('title', 'subtitle', 'notes', 'illustration', mode='before')(normalize_breaks)

    @model_validator(mode='after')
    def check_layout(self):
        if not self.title.strip():
            raise ValueError('У каждого слайда должен быть заголовок')
        if self.illustration.strip() and self.source_slide:
            raise ValueError('Выберите исходное изображение или генерацию нового')
        if (self.illustration.strip() or self.source_slide) and self.layout not in ('cover', 'split'):
            raise ValueError('Иллюстрация помещается на слайд cover или split')
        if (self.layout == 'chart') != bool(self.chart) or (self.layout == 'table') != bool(self.table):
            raise ValueError('Передайте данные chart или table только для соответствующего макета')
        if self.points and (self.chart or self.table):
            raise ValueError('Пояснения к диаграмме или таблице перенесите в subtitle и notes')
        if self.layout == 'compare' and len(self.points) != 2:
            raise ValueError('Для сравнения передайте ровно два варианта в points')
        if self.layout == 'metric' and (len(self.points) < 2 or not any(c.isdigit() for c in self.points[0])):
            raise ValueError('В первый пункт поместите число с единицей, во второй — его значение для аудитории')
        if self.layout == 'timeline' and len(self.points) < 2:
            raise ValueError('Для хронологии передайте от двух до пяти этапов в points')
        if self.layout != 'timeline' and len(self.points) > 4:
            raise ValueError('Разместите на слайде до четырёх тезисов')
        return self


class Design(StrictModel):
    topic: str = Field(min_length=1, max_length=160)
    style: str = Field(min_length=1, max_length=350)
    theme: Literal['light', 'dark']
    accent: _COLOR
    secondary: _COLOR
    slides: list[Slide] = Field(min_length=1, max_length=20)
    source_file_id: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')
    replace_slide: int | None = Field(default=None, ge=1, strict=True)
    style_from_slide: int | None = Field(default=None, ge=1, strict=True)
    _text = field_validator('topic', 'style', mode='before')(normalize_breaks)

    @model_validator(mode='after')
    def check_target(self):
        if self.replace_slide is not None:
            if not self.source_file_id or len(self.slides) != 1:
                raise ValueError('Для замены одного слайда нужны source_file_id и ровно один слайд в slides')
        if self.style_from_slide is not None:
            if not self.replace_slide or self.style_from_slide == self.replace_slide:
                raise ValueError('Для style_from_slide укажите replace_slide и другой слайд в качестве образца')
            slide = self.slides[0]
            if slide.layout not in ('compare', 'columns') or not all(
                    len(point.splitlines()) >= 2 for point in slide.points) or len(slide.points) < 2:
                raise ValueError('Для оформления по образцу используйте compare или columns и отделите название каждой колонки от текста переносом строки')
        return self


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
            if slide.source_slide and not self.design.source_file_id:
                raise ValueError('Для заимствования иллюстрации нужен design.source_file_id исходного PPTX')
            if slide.chart:
                texts.extend([slide.chart.unit, *slide.chart.categories, *(s.name for s in slide.chart.series)])
            if slide.table:
                texts.extend(slide.table.headers)
                texts.extend(str(cell) for row in slide.table.rows for cell in row)
        if any(_INVALID_XML.search(text) for text in texts):
            raise ValueError('Замените недопустимые управляющие символы в тексте презентации')
        if len(self.illustrations()) > 5:
            raise ValueError('В одну презентацию можно включить до пяти генерируемых иллюстраций')
        # Check the densest exhibits before requesting any paid illustrations.
        for index, slide in enumerate(self.design.slides, 1):
            index = self.design.replace_slide or index
            if slide.table:
                table_geometry(slide.table, heading_height(slide))
            if slide.layout in ('compare', 'timeline') or structured_columns(slide):
                exhibit_geometry(slide, heading_height(slide), index)
            if slide.layout == 'metric':
                render_metric(None, slide, heading_height(slide), index)
        return self

    def source_pictures(self, root):
        """Only reuse embedded images from a verified file in this personal library."""
        if not self.design.source_file_id:
            return {}
        from .presentation_content import iter_pictures
        selected, cache = {}, {}
        with OfficeFiles(root).open(self.design.source_file_id) as (row, stream):
            if row['extension'] != 'pptx':
                raise ValueError('Для переноса иллюстраций выберите исходную презентацию PPTX')
            if self.design.replace_slide:
                # Check the target before asking a provider for any artwork.
                from .presentation_patch import slide_at
                deck = Presentation(stream)
                slide_at(deck, self.design.replace_slide)
                if self.design.style_from_slide:
                    slide_at(deck, self.design.style_from_slide)
                stream.seek(0)
            if not any(item.source_slide for item in self.design.slides):
                return {}
            slides = Presentation(stream).slides
            for index, item in enumerate(self.design.slides, 1):
                number = item.source_slide
                if number is None:
                    continue
                if number > len(slides):
                    raise ValueError(f'В исходной презентации нет слайда {number}')
                if number in cache:
                    selected[index] = cache[number]
                    continue
                picture = max(iter_pictures(slides[number - 1].shapes),
                              key=lambda p: (p.width or 0) * (p.height or 0), default=None)
                if picture is None:
                    raise ValueError(f'На слайде {number} нет доступной встроенной иллюстрации. Уберите source_slide.')
                data = picture.part.related_part(picture.element.blip_rId).blob
                selected[index] = cache[number] = prepare_picture(data, picture)
        return selected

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

    def image_jobs(self):
        # Approval and execution must count the same requests. Never reuse images across decks.
        jobs = {}
        for index, slide in self.illustrations():
            request = self.image_request(slide)
            key = (request['prompt'], request['size'])
            jobs.setdefault(key, (request, []))[1].append(index)
        return list(jobs.values())

    def preview(self, config):
        jobs = self.image_jobs()
        preview = {'name': self.name, 'slide_count': len(self.design.slides), 'image_count': 0}
        if self.design.replace_slide:
            preview['replace_slide'] = self.design.replace_slide
            preview.pop('slide_count')
            if self.design.style_from_slide:
                preview['style_from_slide'] = self.design.style_from_slide
        if not jobs:
            return preview
        provider = _illustration_provider(config)
        if provider is None:
            preview['notice'] = _NO_GENERATION
            return preview
        settings = config.image_generation
        preview.update({
            'image_count': len(jobs),
            'provider': settings.provider, 'model': settings.model, 'api_url': provider.base_url,
            'illustrations': [
                {'slide': self.design.replace_slide or (indices[0] if len(indices) == 1 else ', '.join(map(str, indices))),
                 'size': request['size'], 'prompt': request['prompt']}
                for request, indices in jobs
            ],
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


_NO_GENERATION = (
    'Презентация будет собрана без генерации изображений. '
    'Проверьте модель изображений в разделе «Подключения → Модели».'
)


def _illustration_provider(config):
    from urllib.parse import urlsplit

    from superagent.core.providers.capabilities import RETIRED_IMAGE_MODELS
    from superagent.core.providers.pool import resolve_provider

    settings = config.image_generation
    if not settings.enabled or not settings.model.strip():
        return None
    provider = resolve_provider(config, settings.provider)
    if not provider or provider.type != 'openai' or not provider.base_url:
        return None
    if provider is config._model_pool.get(settings.provider) and settings.model not in provider.models:
        return None
    host = urlsplit(provider.base_url).hostname
    if host in ('api.openai.com', 'api.deepseek.com') and not provider.key():
        return None
    if host == 'api.openai.com' and settings.model in RETIRED_IMAGE_MODELS:
        return None
    return provider


def illustrations_available(config):
    return _illustration_provider(config) is not None


def presentation_events(root, config, plan, stopped):
    from superagent.core.cancellation import RunCancelled

    def ensure_running():
        if stopped():
            raise RunCancelled()

    if root is None:
        raise ValueError('Нужно личное пространство для сохранения презентации')
    ensure_running()
    source_pictures = plan.source_pictures(root)
    pictures, missing = {}, {}
    jobs = plan.image_jobs()
    unavailable = _NO_GENERATION if jobs and not illustrations_available(config) else None
    generated = 0
    for request, indices in jobs:
        if unavailable:
            missing.update(dict.fromkeys(indices, unavailable))
            continue
        ensure_running()
        yield {'type': 'phase', 'phase': 'presentation_illustrating'}
        ensure_running()
        try:
            data = generate_image_bytes(config, request, timeout=115, stopped=stopped)
            # Decode and compress once per unique request, before reusing the artwork.
            data = prepare_picture(data)
        except PermissionError:
            raise
        except ValueError as exc:
            reason = str(exc)
            missing.update(dict.fromkeys(indices, reason))
            if reason.startswith(('HTTP 401:', 'HTTP 403:', 'HTTP 429:')):
                unavailable = reason
        except (OSError, SyntaxError, Image.DecompressionBombError):
            missing.update(dict.fromkeys(indices, 'Не удалось прочитать изображение от провайдера.'))
        else:
            pictures.update(dict.fromkeys(indices, data))
            generated += 1
    ensure_running()
    yield {'type': 'phase', 'phase': 'presentation_layout'}
    target = plan.design.replace_slide
    if target:
        from .presentation_patch import replace_slide
        with OfficeFiles(root).open(plan.design.source_file_id) as (_, original):
            stream, count = replace_slide(original, plan.design, pictures.get(1) or source_pictures.get(1))
    else:
        from .presentation_notes import speaker_notes
        deck = Presentation()
        deck.slide_width, deck.slide_height = Inches(WIDTH), Inches(HEIGHT)
        deck.core_properties.title = plan.design.topic
        count = len(plan.design.slides)
        for index, slide in enumerate(plan.design.slides, 1):
            ensure_running()
            if not slide.notes.strip():
                next_title = plan.design.slides[index].title if index < count else ''
                slide = slide.model_copy(update={'notes': speaker_notes(slide, next_title)})
            render(deck, plan.design, slide, pictures.get(index) or source_pictures.get(index), index)
        stream = io.BytesIO()
        deck.save(stream)
    ensure_running()
    return {
        'file': OfficeFiles(root).save_stream(plan.name, stream, source=plan.design.source_file_id or ''),
        'slide_count': count, 'generated_images': generated,
        **({'updated_slide': target} if target else {}),
        'reused_images': len(source_pictures),
        'missing_images': [{'slide': target or index, 'reason': reason} for index, reason in sorted(missing.items())],
    }
