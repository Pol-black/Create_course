"""
Подготовка данных для LLM и разбор её ответа. Без базы данных и без обращений к модели,
поэтому всё здесь проверяется обычными тестами.
"""

from dataclasses import dataclass

from app.llm.schemas import CourseOutline


@dataclass
class SourceChunk:
    id: int
    position: int
    heading: str | None
    page_from: int | None
    page_to: int | None
    text: str
    document_name: str | None = None  # заполняется, только если курс строится из нескольких документов


def pages_text(ranges: list[tuple[int | None, int | None]]) -> str:
    """Страницы из диапазонов фрагментов одной строкой: «стр. 3-5, 8»."""
    pages = sorted({p for a, b in ranges if a for p in range(a, (b or a) + 1)})
    if not pages:
        return ""
    parts: list[str] = []
    start = prev = pages[0]
    for p in pages[1:] + [None]:
        if p is not None and p == prev + 1:
            prev = p
            continue
        parts.append(str(start) if start == prev else f"{start}-{prev}")
        if p is not None:
            start = prev = p
    return "стр. " + ", ".join(parts)


def pages_label(c: SourceChunk) -> str:
    if not c.page_from:
        return ""
    if c.page_to and c.page_to != c.page_from:
        return f", стр. {c.page_from}-{c.page_to}"
    return f", стр. {c.page_from}"


def format_chunks(chunks: list[SourceChunk], max_chars: int) -> tuple[str, list[int]]:
    """Текст фрагментов для промпта раздела, не длиннее max_chars.
    Возвращает (текст, номера фрагментов, которые в него вошли)."""
    parts: list[str] = []
    used: list[int] = []
    left = max_chars
    for c in chunks:
        source = f", файл «{c.document_name}»" if c.document_name else ""
        header = f"[Фрагмент {c.id}{source}{pages_label(c)}]\n"
        room = left - len(header)
        if room < 200 and parts: 
            break
        text = c.text
        if len(text) > room:
            text = text[: max(room, 200)].rsplit(" ", 1)[0] + " […фрагмент обрезан]"
        parts.append(header + text)
        used.append(c.id)
        left -= len(header) + len(text) + 2
        if left <= 0:
            break
    return "\n\n".join(parts), used


MIN_EXCERPT = 80  # меньше этого начало фрагмента в обзоре не сокращаем


def _head(c: SourceChunk) -> str:
    source = f"{c.document_name} / " if c.document_name else ""
    return f"[{c.id}] {source}{(c.heading or 'без заголовка').strip()}"


def overview_groups(chunks: list[SourceChunk], max_chars: int) -> list[list[SourceChunk]]:
    """Как показать документы модели при составлении плана.
    Пока обзор помещается в max_chars, каждый фрагмент идёт отдельной записью. Если документов много
    и обзор не помещается, соседние фрагменты одного документа объединяются: сначала с одинаковым
    заголовком, затем попарно, пока обзор не поместится. В обзор от группы идёт номер первого фрагмента."""
    groups = [[c] for c in chunks]

    def needed() -> int:
        return sum(len(_head(g[0])) + MIN_EXCERPT + 8 for g in groups)

    if needed() <= max_chars:
        return groups

    merged: list[list[SourceChunk]] = []
    for c in chunks:
        last = merged[-1][-1] if merged else None
        if last and last.document_name == c.document_name and c.heading and last.heading == c.heading:
            merged[-1].append(c)
        else:
            merged.append([c])
    groups = merged

    while needed() > max_chars:
        step: list[list[SourceChunk]] = []
        i, changed = 0, False
        while i < len(groups):
            nxt = groups[i + 1] if i + 1 < len(groups) else None
            if nxt and nxt[0].document_name == groups[i][0].document_name:
                step.append(groups[i] + nxt)
                i += 2
                changed = True
            else:
                step.append(groups[i])
                i += 1
        if not changed:
            break  # дальше объединять нечего: в каждом документе осталась одна группа
        groups = step
    return groups


def outline_overview(chunks: list[SourceChunk], max_chars: int) -> str:
    """Обзор документов для плана курса: «[номер] файл / заголовок: начало текста»."""
    if not chunks:
        return ""
    groups = overview_groups(chunks, max_chars)
    heads = [_head(g[0]) + (f" (фрагментов: {len(g)})" if len(g) > 1 else "") + ": " for g in groups]
    fixed = sum(len(h) + 1 for h in heads)
    excerpt = max(MIN_EXCERPT, (max_chars - fixed) // len(groups))
    lines = []
    for head, g in zip(heads, groups):
        text = " ".join(g[0].text.split())
        if len(text) > excerpt:
            text = text[:excerpt].rsplit(" ", 1)[0] + "…"
        lines.append(head + text)
    return "\n".join(lines)


def expand_groups(outline: CourseOutline, groups: list[list[SourceChunk]]) -> CourseOutline:
    """Номер, под которым в обзоре шла группа, заменить на все фрагменты группы."""
    by_first = {g[0].id: [c.id for c in g] for g in groups if len(g) > 1}
    if not by_first:
        return outline
    sections = []
    for s in outline.sections:
        ids: list[int] = []
        for i in s.chunk_ids:
            ids += by_first.get(i, [i])
        sections.append(s.model_copy(update={"chunk_ids": list(dict.fromkeys(ids))}))
    return outline.model_copy(update={"sections": sections})


def clean_outline(outline: CourseOutline, valid_ids: set[int]) -> CourseOutline:
    """Оставить в плане только существующие фрагменты и убрать разделы без источников.
    Модель может выдумать номер фрагмента: такие ссылки отбрасываются."""
    sections = []
    for s in outline.sections:
        ids = [i for i in dict.fromkeys(s.chunk_ids) if i in valid_ids]
        if ids:
            sections.append(s.model_copy(update={"chunk_ids": ids}))
    if not sections:
        raise ValueError("в плане нет разделов с существующими фрагментами документа")
    return outline.model_copy(update={"sections": sections})


def uncovered_chunks(outline: CourseOutline, all_ids: list[int]) -> list[int]:
    covered = {i for s in outline.sections for i in s.chunk_ids}
    return [i for i in all_ids if i not in covered]
