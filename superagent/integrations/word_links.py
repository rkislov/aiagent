"""Make web addresses in new Word documents readable, without fetching their targets."""
from copy import deepcopy
import re
from urllib.parse import unquote, urlsplit

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import RGBColor
from docx.text.run import Run


_SOURCES = {
    'consultant.ru': 'КонсультантПлюс',
    'base.garant.ru': 'ГАРАНТ', 'garant.ru': 'ГАРАНТ',
    'government.ru': 'Правительство России', 'static.government.ru': 'Правительство России',
    'pravo.gov.ru': 'Правовая информация', 'publication.pravo.gov.ru': 'Правовая информация',
    'kad.arbitr.ru': 'Картотека арбитражных дел',
    'vsrf.ru': 'Верховный Суд РФ',
}
_MAIL = r'[\w.+-]{1,64}@[\w.-]{1,250}\.[a-zа-яё]{2,63}'
_LINK = re.compile(
    r'(?P<code>`[^`\n]*`)'
    r'|(?<!!)\[(?P<label>[^\[\]\n]{1,300})\]\('
    r'(?P<target>(?:https?://|www\.|mailto:)(?:[^\s()<>]|\([^\s()<>]*\))+)\)'
    r'|(?<![\w./@-])(?:https?://|www\.|mailto:)[^\s<>"«»“”`]+'
    rf'|(?<![\w.+/@-]){_MAIL}\b', re.I)
_TEXT_CHILDREN = {qn('w:' + tag) for tag in ('rPr', 't', 'tab', 'br', 'cr')}
_PROTECTED = tuple(qn('w:' + tag) for tag in ('fldChar', 'instrText', 'fldSimple', 'ins', 'del', 'moveFrom', 'moveTo'))


def _trim(value):
    """Keep balanced parentheses in URLs, and sentence punctuation outside."""
    end = len(value)
    unmatched = {c: value.count(c) - value.count(b) for b, c in ('()', '[]', '{}')}
    while end:
        char = value[end - 1]
        if unmatched.get(char, 0) > 0:
            unmatched[char] -= 1
        elif char not in '.,;:!?…’\'':
            break
        end -= 1
    return value[:end]


def _caption(url, visible, labels):
    """Only exact hosts receive a source name. Never infer a publication title."""
    try:
        parts = urlsplit(url)
        if parts.scheme == 'mailto':
            return visible if re.fullmatch(_MAIL, parts.path, re.I) else None
        if parts.scheme not in ('http', 'https') or not parts.hostname or '@' in parts.netloc or '\\' in url:
            return None
        # A Markdown autolink may have a percent-encoded target and readable Cyrillic text.
        if visible not in (url, url.removeprefix('https://'), unquote(url)):
            return visible
        if len(visible) <= 40 and not parts.query:
            return visible
        host = parts.hostname.removeprefix('www.')
        if parts.port is not None:
            base = parts.netloc
        elif host == 'sudrf.ru' or host.endswith('.sudrf.ru'):
            base = 'ГАС «Правосудие»'
        else:
            base = _SOURCES.get(host, host)
    except ValueError:
        return None
    if parts.path.lower().endswith('.pdf'):
        base += ' (PDF)'
    targets = labels.setdefault(base, {})
    index = targets.setdefault(url, len(targets) + 1)
    return base if index == 1 else f'{base} ({index})'


def _copy_run(source, text):
    run = Run(OxmlElement('w:r'), source._parent)
    if source._r.rPr is not None:
        run._r.append(deepcopy(source._r.rPr))
    run.text = text
    return run


def _link_text(part, element, labels):
    run = Run(element, part)
    text = run.text
    lowered = text.lower()
    if not any(marker in lowered for marker in ('://', 'www.', '@')):
        return
    if run.font.name == 'Courier New' or any(node.tag not in _TEXT_CHILDREN for node in element):
        return
    start = 0
    for match in _LINK.finditer(text):
        if match['code']:
            continue
        literal = match['target'] or _trim(match[0])
        target = literal
        if target.lower().startswith('www.'):
            target = 'https://' + target
        elif '://' not in target and not target.lower().startswith('mailto:'):
            target = 'mailto:' + target
        label = _caption(target, match['label'] or literal, labels)
        if not label:
            continue
        if start < match.start():
            element.addprevious(_copy_run(run, text[start:match.start()])._r)
        link = OxmlElement('w:hyperlink')
        link.set(qn('r:id'), part.relate_to(target, RT.HYPERLINK, is_external=True))
        caption = _copy_run(run, label)
        caption.font.color.rgb = RGBColor.from_string('214F76')
        caption.underline = True
        link.append(caption._r)
        element.addprevious(link)
        start = match.end() if match['target'] else match.start() + len(literal)
    if start:
        if start < len(text):
            run.text = text[start:]
        else:
            element.getparent().remove(element)


def polish_links(document, *, paragraphs=None):
    """Polish the body, or only the supplied w:p elements when extending a template."""
    labels = {}
    if paragraphs is None:
        paragraphs = document.element.body.xpath('.//w:p')
    for paragraph in paragraphs:
        if next(paragraph.iter(*_PROTECTED), None) is not None or any(
                node.tag in _PROTECTED for node in paragraph.iterancestors()):
            continue
        for element in list(paragraph):
            if element.tag == qn('w:r'):
                _link_text(document.part, element, labels)
            elif element.tag == qn('w:hyperlink'):
                # Markdown links already have native relationships and run formatting.
                rel = document.part.rels.get(element.get(qn('r:id')))
                if not rel or not rel.is_external or rel.reltype != RT.HYPERLINK:
                    continue
                runs = [Run(r, document.part) for r in element.xpath('./w:r')]
                if not runs or any(run.font.name == 'Courier New' for run in runs):
                    continue
                if any(n.tag not in _TEXT_CHILDREN for run in runs for n in run._r):
                    continue
                visible = ''.join(run.text for run in runs)
                caption = _caption(rel.target_ref, visible, labels)
                if caption and caption != visible:
                    runs[0].text = caption
                    for run in runs[1:]:
                        element.remove(run._r)
