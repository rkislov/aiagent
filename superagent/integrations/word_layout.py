"""Formatting shared by generated Word reports and office documents."""

from docx.shared import Cm


BODY_TAB = Cm(1.25)


def add_body_tab(paragraph):
    paragraph.paragraph_format.tab_stops.add_tab_stop(BODY_TAB)
    paragraph.add_run('\t')


def body_text(paragraph):
    value = paragraph.text
    if value.startswith('\t') and paragraph.runs and paragraph.runs[0].text == '\t':
        if any(stop.position.twips == BODY_TAB.twips for stop in paragraph.paragraph_format.tab_stops):
            return value[1:]
    return value
