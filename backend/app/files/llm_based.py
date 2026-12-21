"""
Деление текста на фрагменты с помощью LLM
"""

from __future__ import annotations

import json
import re

from app.config import settings
from app.errors import AppError
from app.files.chunking import ChunkData, count_words
from app.files.clean import Para, render_text
from app.llm.prompts import PROMPTS_DIR
from app.llm.service import LLMService, get_llm_service

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
SENTENCE_END_RE = re.compile(r"[.!?…](?:[\"»\")\]]*)?(?=\s|$)")


def _prompt_text(kind: str) -> str:
    path = PROMPTS_DIR / f"chunk_groups.{kind}.txt"
    return path.read_text(encoding="utf-8")


def paragraph_bodies(text: str) -> list[tuple[int, int]]:
    """Интервалы непустых абзацев: [start, end), без пустых строк вокруг."""
    bodies: list[tuple[int, int]] = []
    offset = 0
    current_start: int | None = None
    current_end: int | None = None

    for line in text.splitlines(keepends=True):
        end = offset + len(line)
        if line.strip() == "":
            if current_start is not None and current_end is not None:
                bodies.append((current_start, current_end))
                current_start = None
                current_end = None
        else:
            if current_start is None:
                current_start = offset
            current_end = end
        offset = end

    if current_start is not None and current_end is not None:
        bodies.append((current_start, current_end))
    return bodies


def heading_of(text: str, start: int, end: int) -> str | None:
    piece = text[start:end].strip()
    if not piece:
        return None
    first_line = piece.splitlines()[0]
    match = HEADING_RE.match(first_line)
    if not match:
        return None
    return match.group(2)


def spans_from_bodies(text: str, bodies: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if text == "":
        return []
    if not bodies:
        return [(0, len(text))]
    spans: list[tuple[int, int]] = []
    for index, (body_start, _body_end) in enumerate(bodies):
        start = 0 if index == 0 else body_start
        end = bodies[index + 1][0] if index + 1 < len(bodies) else len(text)
        spans.append((start, end))
    return spans


def parse_llm_groups(raw: str, first_id: int, last_id: int) -> list[tuple[int, int]]:
    cleaned = re.sub(r"```(?:json)?", "", raw or "", flags=re.IGNORECASE).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("в ответе LLM нет JSON-объекта")
    data = json.loads(cleaned[start : end + 1])
    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("в ответе LLM нет groups")

    parsed: list[tuple[int, int]] = []
    expected = first_id
    for group in groups:
        if not isinstance(group, list) or not group:
            raise ValueError("группа LLM пустая")
        ids = []
        for item in group:
            if not isinstance(item, int):
                raise ValueError("номер абзаца должен быть целым")
            ids.append(item)
        if ids != list(range(ids[0], ids[-1] + 1)):
            raise ValueError("группа LLM должна содержать соседние номера подряд")
        if ids[0] != expected:
            raise ValueError("группы LLM идут не по порядку или с пропуском")
        parsed.append((ids[0], ids[-1]))
        expected = ids[-1] + 1
    if expected != last_id + 1:
        raise ValueError("группы LLM покрывают не всё окно")
    return parsed


def ask_llm_groups(llm: LLMService, text: str, bodies: list[tuple[int, int]], start: int, end: int) -> list[tuple[int, int]]:
    lines = []
    for index in range(start, end):
        body_start, body_end = bodies[index]
        piece = text[body_start:body_end].strip()
        lines.append(f"{index + 1}. {piece}")
    paragraphs = "\n\n".join(lines)
    system = _prompt_text("system")
    user = _prompt_text("user").replace("${paragraphs}", paragraphs)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    last_error = "нет ответа"
    for _attempt in range(3):
        raw = llm.complete(messages)
        try:
            return parse_llm_groups(raw, start + 1, end)
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = str(exc)
    raise AppError(
        "Модель вернула непригодные группы для деления на фрагменты: "
        f"{last_error}. Повторите попытку.",
        502,
        "llm_bad_chunk_groups",
    )


def llm_group_bodies(text: str, llm: LLMService) -> list[tuple[int, int]]:
    bodies = paragraph_bodies(text)
    if not bodies:
        return []

    window_paragraphs = settings.llm_window_paragraphs
    window_chars = settings.llm_window_chars
    grouped: list[tuple[int, int]] = []
    start = 0
    while start < len(bodies):
        end = start
        chars = 0
        while end < len(bodies):
            next_chars = chars + (bodies[end][1] - bodies[end][0])
            if end > start and ((end - start) >= window_paragraphs or next_chars > window_chars):
                break
            chars = next_chars
            end += 1

        groups = ask_llm_groups(llm, text, bodies, start, end)
        last_window = end == len(bodies)
        if last_window:
            chosen = groups
            start = end
        elif len(groups) == 1:
            # Окно целиком одна тема: сдвигаем начало, последний абзац оставляем для стыка.
            only_start, only_end = groups[0]
            if only_end > only_start:
                grouped.append((bodies[only_start - 1][0], bodies[only_end - 2][1]))
                start = only_end - 1
            else:
                grouped.append((bodies[only_start - 1][0], bodies[only_end - 1][1]))
                start = only_end
            continue
        else:
            chosen = groups[:-1]
            start = groups[-1][0] - 1

        for group_start, group_end in chosen:
            grouped.append((bodies[group_start - 1][0], bodies[group_end - 1][1]))
    return grouped


def sentence_cuts(text: str, start: int, end: int) -> list[int]:
    cuts = []
    for match in SENTENCE_END_RE.finditer(text[start:end]):
        cut = start + match.end()
        if start < cut < end:
            cuts.append(cut)
    return cuts


def split_span_to_limit(text: str, start: int, end: int, bodies: list[tuple[int, int]], limit: int) -> list[tuple[int, int]]:
    if end - start <= limit:
        return [(start, end)]

    points = [start]
    for body_start, _body_end in bodies:
        if start < body_start < end:
            points.append(body_start)
    points.append(end)

    spans: list[tuple[int, int]] = []
    cursor = start
    while cursor < end:
        limit_pos = cursor + limit
        chosen = None
        for point in points:
            if cursor < point <= limit_pos:
                chosen = point
        if chosen is None:
            sentence_points = [cut for cut in sentence_cuts(text, cursor, end) if cut <= limit_pos]
            chosen = sentence_points[-1] if sentence_points else min(end, limit_pos)
        spans.append((cursor, chosen))
        cursor = chosen
    return spans


def limit_chunk_spans(text: str, spans: list[tuple[int, int]], limit: int) -> list[tuple[int, int]]:
    bodies = paragraph_bodies(text)
    limited: list[tuple[int, int]] = []
    for start, end in spans:
        limited.extend(split_span_to_limit(text, start, end, bodies, limit))
    return limited


def _paragraph_ranges(paras: list[Para]) -> tuple[str, list[tuple[int, int, Para]]]:
    text = render_text(paras)
    ranges: list[tuple[int, int, Para]] = []
    offset = 0
    for index, para in enumerate(paras):
        if index:
            offset += 2
        piece = ("#" * para.level + " " + para.text) if para.level else para.text
        ranges.append((offset, offset + len(piece), para))
        offset += len(piece)
    return text, ranges


def _pages_for_span(ranges: list[tuple[int, int, Para]], start: int, end: int) -> tuple[int | None, int | None]:
    covered = [para for para_start, para_end, para in ranges if para_start < end and para_end > start]
    starts = [p.page_from for p in covered if p.page_from is not None]
    ends = [p.page_to for p in covered if p.page_to is not None]
    return (min(starts) if starts else None, max(ends) if ends else None)


def split_with_llm(paras: list[Para], llm: LLMService | None = None) -> list[ChunkData]:
    if not paras:
        return []
    text, ranges = _paragraph_ranges(paras)
    if not paragraph_bodies(text):
        return []

    service = llm or get_llm_service()
    spans = spans_from_bodies(text, llm_group_bodies(text, service))
    spans = limit_chunk_spans(text, spans, settings.llm_max_chunk_chars)

    chunks: list[ChunkData] = []
    for start, end in spans:
        piece = text[start:end].strip()
        if not piece:
            continue
        page_from, page_to = _pages_for_span(ranges, start, end)
        chunks.append(
            ChunkData(
                len(chunks),
                heading_of(text, start, end),
                page_from,
                page_to,
                piece,
                count_words(piece),
            )
        )
    return chunks
