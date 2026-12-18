"""Rebuild one slide in a verified PowerPoint file without renumbering the deck."""

import io
from shutil import copyfileobj
from zipfile import ZIP_DEFLATED, ZipFile

from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.oxml import serialize_part_xml
from pptx.opc.serialized import _ContentTypesItem
from pptx.oxml.ns import qn
from pptx.oxml.slide import CT_Slide
from pptx.parts.slide import SlidePart
from pptx.util import Inches

from .presentation_layout import HEIGHT, WIDTH, render
from .presentation_notes import speaker_notes


def slide_at(deck, number):
    # Accessing deck.slides renames *every* slide part in presentation order.
    # An imported file may have gaps in the names or a different display order.
    ids = deck._element.sldIdLst
    if type(number) is not int or ids is None or not 1 <= number <= len(ids):
        raise ValueError(f'В исходной презентации нет слайда {number}')
    try:
        parts = [deck.part.related_part(item.rId) for item in ids]
    except (KeyError, ValueError):
        raise ValueError('В исходной презентации повреждены ссылки на слайды.') from None
    part = parts[number - 1]
    if not isinstance(part, SlidePart):
        raise ValueError(f'В исходной презентации повреждена ссылка на слайд {number}.')
    if parts.count(part) != 1:
        raise ValueError('Одна и та же страница используется в нескольких позициях презентации.')
    return part.slide


def _clear_slide(slide):
    # Reuse the part: incoming links, slide id, hidden flag and notes stay valid.
    # Old animations point to deleted shape ids and must not run on the new ones.
    element = slide._element
    name = element.cSld.get('name')
    element[:] = list(CT_Slide.new())
    if name:
        element.cSld.set('name', name)
    element.set('showMasterSp', '0')
    # Dropping the old chart relationship also releases its private workbook.
    # A picture or chart still used elsewhere remains reachable in the package.
    for rid, rel in list(slide.part.rels.items()):
        if rel.reltype not in (RT.NOTES_SLIDE, RT.SLIDE_LAYOUT, RT.COMMENTS):
            slide.part.drop_rel(rid)


_METRICS = {
    qn('a:pPr'): ('marL', 'marR', 'indent'),
    qn('a:tcPr'): ('marL', 'marR', 'marT', 'marB'),
    qn('a:gridCol'): ('w',), qn('a:tr'): ('h',),
    qn('a:ln'): ('w',), qn('a:lnB'): ('w',),
    qn('a:rPr'): ('sz',), qn('a:defRPr'): ('sz',), qn('a:endParaRPr'): ('sz',),
}


def _fit_canvas(slide, width, height):
    """Uniformly fit the layout, including native charts and table metrics."""
    w, h = Inches(WIDTH), Inches(HEIGHT)
    if (width, height) == (w, h):
        return
    scale = min(width / w, height / h)
    dx, dy = (width - w * scale) / 2, (height - h * scale) / 2
    for shape in slide.shapes:
        # Groups have their own child coordinate space. Scale only the outer box.
        shape.left, shape.top = round(dx + shape.left * scale), round(dy + shape.top * scale)
        shape.width, shape.height = round(shape.width * scale), round(shape.height * scale)
        roots = [shape.element]
        if shape.has_chart:
            roots.append(shape.chart.element)
        for root in roots:
            for node in root.iter():
                for attr in _METRICS.get(node.tag, ()):
                    if attr in node.attrib:
                        value = round(int(node.get(attr)) * scale)
                        node.set(attr, str(max(100, value) if attr == 'sz' else value))


def changed_notes(target, original):
    """Return the existing part to rewrite only if exclusive to this slide."""
    if not target.has_notes_slide:
        return set()
    notes = target.part.part_related_by(RT.NOTES_SLIDE)
    for part in original:
        if part is not target.part and any(not r.is_external and r.target_part is notes for r in part.rels.values()):
            raise ValueError('Заметки этого слайда используются на нескольких страницах.')
    return {notes}


def save_patch(stream, deck, original, changed, original_rels):
    # A normal save reserializes every XML document, even those not edited.
    # Use the live OPC graph to omit obsolete assets. Compare part identities
    # because a new chart may acquire the exact name of the one it replaced.
    result = io.BytesIO()
    parts = tuple(deck.part.package.iter_parts())
    with ZipFile(stream) as src, ZipFile(result, 'w', compression=ZIP_DEFLATED) as out:
        types = '[Content_Types].xml'
        out.writestr(types, src.read(types) if set(parts) == original else
                     serialize_part_xml(_ContentTypesItem.xml_for(parts)))
        out.writestr('_rels/.rels', src.read('_rels/.rels'))
        for part in parts:
            name = part.partname.membername
            if part in original and part not in changed:
                # Large embedded images need no additional in-memory copy.
                with src.open(name) as source, out.open(name, 'w') as destination:
                    copyfileobj(source, destination, length=1024 * 1024)
            else:
                out.writestr(name, part.blob)
            if part.rels:
                # The first notes slide can introduce a notes master, and editing
                # only notes should leave the associated slide XML intact.
                name = part.partname.rels_uri.membername
                rels = part.rels.xml
                out.writestr(name, src.read(name) if original_rels.get(part) == rels else rels)
    result.seek(0)
    return result


def replace_slide(stream, design, picture) -> tuple[io.BytesIO, int]:
    """Apply a single validated new layout. Caller saves a separate immutable copy."""
    if len(design.slides) != 1:
        raise ValueError('Для замены одного слайда нужен ровно один новый макет.')
    deck = Presentation(stream)
    if not deck.slide_width or not deck.slide_height:
        raise ValueError('У исходной презентации не задан размер слайда.')
    target = slide_at(deck, design.replace_slide)
    if design.style_from_slide is not None:
        if slide_at(deck, design.style_from_slide) is target:
            raise ValueError('Для образца оформления укажите другой слайд.')
    item = design.slides[0]
    previous = target.notes_slide.notes_text_frame if target.has_notes_slide else None
    if not item.notes.strip() and (previous is None or not previous.text.strip()):
        item = item.model_copy(update={'notes': speaker_notes(item)})
    original = set(deck.part.package.iter_parts())
    original_rels = {part: part.rels.xml for part in original if part.rels}
    changed = {target.part}
    if item.notes.strip():
        changed.update(changed_notes(target, original))
    _clear_slide(target)
    render(deck, design, item, picture, design.replace_slide, slide=target)
    if design.style_from_slide is not None:
        from .presentation_style import apply_reference
        apply_reference(deck, target, design)
    _fit_canvas(target, deck.slide_width, deck.slide_height)
    return save_patch(stream, deck, original, changed, original_rels), len(deck._element.sldIdLst)
