"""
Деление текста на фрагменты по структуре документа: заголовки и разделы.
Раздел длиннее SOFT_MAX_WORDS делится по абзацам.

Алгоритм перенесён из эксперимента chunking_experiment, стратегия document_based.
"""

from __future__ import annotations

import re

from app.files.chunking import ChunkData, count_words
from app.files.clean import Para

SOFT_MAX_WORDS = 800

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
_CHAPTER = re.compile(
    r"^(глава|раздел|часть|section|chapter)\s+[\dIVXLC]+",
    re.IGNORECASE,
)


def paragraphs_to_json(paras: list[Para]) -> list[dict]:
    """Очищенные абзацы для сохранения в document.paragraphs."""
    return [
        {
            "text": p.text,
            "level": p.level,
            "page_from": p.page_from,
            "page_to": p.page_to,
        }
        for p in paras
    ]


def paragraphs_from_json(data: list[dict]) -> list[Para]:
    return [
        Para(
            text=item["text"],
            page_from=item.get("page_from"),
            page_to=item.get("page_to"),
            level=item.get("level", 0),
        )
        for item in data
    ]


def _looks_like_title(line: str) -> bool:
    if len(line) > 80 or line.endswith((".", "!", "?", "…")):
        return False
    letters = [c for c in line if c.isalpha()]
    if len(letters) < 4:
        return False
    upper = sum(1 for c in letters if c.isupper())
    return upper / len(letters) >= 0.7


def _line_to_para(line: str) -> Para:
    match = _MD_HEADING.match(line.strip())
    if match:
        return Para(match.group(2).strip(), None, None, level=len(match.group(1)))
    stripped = line.strip()
    if _CHAPTER.match(stripped) or _looks_like_title(stripped):
        return Para(stripped, None, None, level=1)
    return Para(stripped, None, None, level=0)


def text_to_paragraphs(text: str) -> list[Para]:
    """Абзацы из сохранённого текста документа, если очищенные абзацы не сохранены."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return []

    paras: list[Para] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [line.rstrip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        if len(lines) == 1:
            paras.append(_line_to_para(lines[0]))
            continue
        first = _line_to_para(lines[0])
        if first.level:
            paras.append(first)
            body = " ".join(lines[1:]).strip()
            if body:
                paras.append(Para(body, None, None))
        else:
            paras.append(Para(" ".join(lines), None, None))
    return paras


def _render(paras: list[Para]) -> str:
    return "\n\n".join(("#" * p.level + " " + p.text) if p.level else p.text for p in paras)


def _pages(paras: list[Para]) -> tuple[int | None, int | None]:
    starts = [p.page_from for p in paras if p.page_from is not None]
    ends = [p.page_to for p in paras if p.page_to is not None]
    return (min(starts) if starts else None, max(ends) if ends else None)


def _split_oversized(section: list[Para], heading: str | None) -> list[tuple[list[Para], str | None]]:
    body = [p for p in section if not p.level]
    head_paras = [p for p in section if p.level]
    if count_words(_render(section)) <= SOFT_MAX_WORDS:
        return [(section, heading)]

    groups: list[list[Para]] = []
    current: list[Para] = list(head_paras)
    current_words = sum(count_words(p.text) for p in current)
    for para in body:
        words = count_words(para.text)
        if current_words and current_words + words > SOFT_MAX_WORDS and any(not p.level for p in current):
            groups.append(current)
            current = []
            current_words = 0
        current.append(para)
        current_words += words
    if current:
        groups.append(current)
    return [(group, heading) for group in groups]


def split_by_structure(paras: list[Para]) -> list[ChunkData]:
    if not paras:
        return []

    sections: list[list[Para]] = []
    current: list[Para] = []
    for para in paras:
        if para.level and current and any(not p.level for p in current):
            sections.append(current)
            current = [para]
        else:
            current.append(para)
    if current:
        sections.append(current)

    pieces: list[tuple[list[Para], str | None]] = []
    if len(sections) == 1 and not any(p.level for p in sections[0]):
        pieces.extend(_split_oversized(sections[0], None))
    else:
        for section in sections:
            heading = next((p.text for p in section if p.level), None)
            pieces.extend(_split_oversized(section, heading))

    chunks: list[ChunkData] = []
    for position, (group, heading) in enumerate(pieces):
        text = _render(group)
        page_from, page_to = _pages(group)
        chunks.append(ChunkData(position, heading, page_from, page_to, text, count_words(text)))
    return chunks
