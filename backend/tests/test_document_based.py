import pytest

from app.errors import AppError
from app.files.chunk_methods import chunk_paragraphs
from app.files.clean import Para
from app.files.document_based import (
    paragraphs_from_json,
    paragraphs_to_json,
    split_by_structure,
    text_to_paragraphs,
)


def para(text, level=0, page=None):
    return Para(text, page, page, level)


def test_splits_by_headings():
    paras = [
        para("Введение", 1),
        para("Текст введения."),
        para("Первый раздел", 2),
        para("Текст первого раздела."),
        para("Второй раздел", 2),
        para("Текст второго раздела."),
    ]
    chunks = split_by_structure(paras)
    assert [c.heading for c in chunks] == ["Введение", "Первый раздел", "Второй раздел"]
    assert [c.position for c in chunks] == [0, 1, 2]
    assert "Текст первого раздела." in chunks[1].text


def test_long_section_is_split_by_paragraphs():
    paragraph = " ".join(["слово"] * 300)
    paras = [para("Глава", 1), para(paragraph), para(paragraph), para(paragraph)]
    chunks = split_by_structure(paras)
    assert len(chunks) > 1
    assert all(c.heading == "Глава" for c in chunks)
    assert all(c.words <= 800 + 1 for c in chunks)


def test_pages_are_kept():
    paras = [para("Раздел", 1, 2), para("Текст раздела.", page=3)]
    chunks = split_by_structure(paras)
    assert chunks[0].page_from == 2
    assert chunks[0].page_to == 3


def test_paragraphs_json_roundtrip():
    paras = [para("Заголовок", 1, 1), para("Абзац", page=2)]
    assert paragraphs_from_json(paragraphs_to_json(paras)) == paras


def test_text_to_paragraphs_reads_markdown_headings():
    paras = text_to_paragraphs("# Название\n\nАбзац один.\n\n## Раздел\n\nАбзац два.")
    assert [(p.text, p.level) for p in paras] == [
        ("Название", 1),
        ("Абзац один.", 0),
        ("Раздел", 2),
        ("Абзац два.", 0),
    ]


def test_method_selection():
    paras = [para("Раздел", 1), para("Текст."), para("Другой", 1), para("Ещё текст.")]
    assert len(chunk_paragraphs("document_based", paras)) == 2
    assert chunk_paragraphs("baseline", paras)
    with pytest.raises(AppError):
        chunk_paragraphs("unknown", paras)
