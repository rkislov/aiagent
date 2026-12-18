"""Reuse PowerPoint exhibit typography without copying text, links or objects."""

import re
from collections import defaultdict

from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from .presentation_layout import HEIGHT, WIDTH, readable, rgb


def _color(node):
    if node is None:
        return None
    color = node.find('./' + qn('a:solidFill') + '/' + qn('a:srgbClr'))
    if color is not None and re.fullmatch('[a-fA-F0-9]{6}', color.get('val', '')):
        return '#' + color.get('val')
    return None


def _typography(shape):
    # Read explicit attributes only. python-pptx getters for missing run
    # properties can materialise empty elements on the reference slide.
    p = shape.element.find('./' + qn('p:txBody') + '/' + qn('a:p'))
    if p is None:
        return {}
    result = {}
    for parent, element in [('a:pPr', 'a:defRPr'), ('a:r', 'a:rPr')]:
        props = p.find('./' + qn(parent) + '/' + qn(element))
        if props is None:
            continue
        face = props.find(qn('a:latin'))
        if face is not None and 0 < len(face.get('typeface', '')) <= 100:
            result['name'] = face.get('typeface')
        if color := _color(props):
            result['color'] = color
        if props.get('b') is not None:
            result['bold'] = props.get('b') in ('true', '1')
        size = props.get('sz', '')
        if re.fullmatch('[0-9]{3,5}', size):
            result['size'] = int(size) / 100
    return result


def _roles(slide):
    roles = defaultdict(list)
    for shape in slide.shapes:
        if not shape.has_text_frame:
            continue
        role = shape.name
        if role in ('Alternative', 'Column title', 'Number'):
            role = 'heading'
        elif role in ('Detail', 'Point'):
            role = 'body'
        if role in ('Title', 'Subtitle', 'heading', 'body', 'Rule'):
            roles[role].append(shape)
    return roles


def apply_reference(deck, target, design):
    """Style the new columns with the reference palette, keeping measured bounds."""
    from .presentation_patch import slide_at

    source = slide_at(deck, design.style_from_slide)
    scale = min(deck.slide_width / Inches(WIDTH), deck.slide_height / Inches(HEIGHT))
    roles = _roles(source)
    if not roles['heading']:
        # Third-party PowerPoint files can use arbitrary names. The first
        # row below the title supplies the column headings where available.
        boxes = sorted((s for s in source.shapes if s.has_text_frame and s.text.strip()
                        and s.top is not None and s.left is not None), key=lambda s: (s.top, s.left))
        if len(boxes) > 1:
            roles['Title'] = boxes[:1]
            roles['heading'] = [s for s in boxes[1:] if s.top < boxes[1].top + Pt(12)]
            roles['body'] = boxes[1+len(roles['heading']):]
    if not roles['heading']:
        raise ValueError('На слайде-образце нет текстовых заголовков. Выберите другой образец для колонок.')
    bg = source.element.find('./' + '/'.join(map(qn, ['p:cSld', 'p:bg', 'p:bgPr'])))
    background = _color(bg)
    if background:
        target.background.fill.solid()
        target.background.fill.fore_color.rgb = rgb(background)
    else:
        background = '#' + str(target.background.fill.fore_color.rgb)
    styled = _roles(target)
    for role, shapes in styled.items():
        refs = roles[role]
        for index, shape in enumerate(shapes):
            if role == 'Rule':
                color = _color(refs[index % len(refs)].element.find(qn('p:spPr'))) if refs else None
                if not color:
                    headers = styled['heading']
                    color = '#' + str(headers[index % len(headers)].text_frame.paragraphs[0].font.color.rgb)
                shape.fill.fore_color.rgb = rgb(readable(color, background, 3))
                continue
            style = _typography(refs[index % len(refs)]) if refs else {}
            for paragraph in shape.text_frame.paragraphs:
                font = paragraph.font
                if 'name' in style:
                    font.name = style['name']
                if 'size' in style:
                    # Do not enlarge from a two-column example into three narrower columns.
                    font.size = Pt(min(font.size.pt, max(16, style['size'] / scale)))
                font.bold = role in ('Title', 'heading') or style.get('bold', font.bold)
                color = style.get('color') or '#' + str(font.color.rgb)
                font.color.rgb = rgb(readable(color, background))
