"""
Ручное создание, правка, удаление, объединение и разделение фрагментов.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.embeddings import embed_texts
from app.errors import AppError
from app.files.chunk_sets import document_baseline_set_id, document_chunk_filter
from app.models import Chunk, ChunkSet, Document, DocumentStatus

KEEP_HEADING = object()
_KEEP = KEEP_HEADING 
_OFFSET = 1_000_000


def _require_processed(doc: Document) -> None:
    if doc.status != DocumentStatus.PROCESSED:
        raise AppError(
            "Фрагменты можно менять только у обработанного документа",
            409,
            "not_processed",
        )


def _scope(session: Session, document_id: int, chunk_set_id: int | None):
    if chunk_set_id is not None:
        return Chunk.chunk_set_id == chunk_set_id
    return document_chunk_filter(session, document_id)


def _target_set_id(session: Session, document_id: int, chunk_set_id: int | None) -> int | None:
    if chunk_set_id is not None:
        return chunk_set_id
    return document_baseline_set_id(session, document_id)


def _ordered_chunks(session: Session, document_id: int, chunk_set_id: int | None = None) -> list[Chunk]:
    return list(
        session.scalars(
            select(Chunk)
            .where(_scope(session, document_id, chunk_set_id))
            .order_by(Chunk.position)
        )
    )


def _renumber(
    session: Session, document_id: int, ordered_ids: list[int], chunk_set_id: int | None = None
) -> None:
    """Выставить position 0..n-1 в заданном порядке (через сдвиг, из‑за UNIQUE)."""
    session.execute(
        update(Chunk)
        .where(_scope(session, document_id, chunk_set_id))
        .values(position=Chunk.position + _OFFSET)
    )
    for position, chunk_id in enumerate(ordered_ids):
        session.execute(update(Chunk).where(Chunk.id == chunk_id).values(position=position))
    session.expire_all()


def _get_chunk(
    session: Session, doc: Document, chunk_id: int, chunk_set_id: int | None = None
) -> Chunk:
    chunk = session.get(Chunk, chunk_id)
    if chunk is None or chunk.document_id != doc.id:
        raise AppError("Фрагмент не найден", 404, "not_found")
    allowed = {c.id for c in _ordered_chunks(session, doc.id, chunk_set_id)}
    if chunk.id not in allowed:
        raise AppError("Фрагмент не найден", 404, "not_found")
    return chunk


def require_set_of_document(session: Session, doc: Document, chunk_set_id: int) -> ChunkSet:
    chunk_set = session.get(ChunkSet, chunk_set_id)
    if chunk_set is None or chunk_set.document_id != doc.id:
        raise AppError("Набор фрагментов не найден", 404, "not_found")
    return chunk_set


def _normalize_text(text: str) -> str:
    cleaned = text.strip()
    if not cleaned:
        raise AppError("Текст фрагмента не может быть пустым", 400, "empty_text")
    return cleaned


def _set_embeddings(chunks: list[Chunk]) -> None:
    """Посчитать и записать embedding для переданных фрагментов."""
    if not chunks:
        return
    vectors = embed_texts([c.text for c in chunks])
    for chunk, vec in zip(chunks, vectors):
        chunk.embedding = vec


def refresh_chunk_embeddings(chunk_ids: list[int]) -> None:
    """Фоновый досчёт эмбеддингов после ручной правки"""
    ids = [int(x) for x in chunk_ids if x is not None]
    if not ids:
        return
    with SessionLocal() as session:
        chunks = list(session.scalars(select(Chunk).where(Chunk.id.in_(ids))))
        _set_embeddings(chunks)
        session.commit()


def create_chunk(
    session: Session,
    doc: Document,
    text: str,
    *,
    heading: str | None = None,
    position: int | None = None,
    chunk_set_id: int | None = None,
) -> Chunk:
    _require_processed(doc)
    text = _normalize_text(text)
    heading = heading.strip() if heading and heading.strip() else None

    chunks = _ordered_chunks(session, doc.id, chunk_set_id)
    n = len(chunks)
    insert_at = n if position is None else max(0, min(int(position), n))

    chunk = Chunk(
        document_id=doc.id,
        chunk_set_id=_target_set_id(session, doc.id, chunk_set_id),
        position=n,
        heading=heading,
        page_from=None,
        page_to=None,
        text=text,
        embedding=None,
    )
    session.add(chunk)
    session.flush()

    ordered_ids = [c.id for c in chunks]
    ordered_ids.insert(insert_at, chunk.id)
    _renumber(session, doc.id, ordered_ids, chunk_set_id)
    session.refresh(chunk)
    return chunk


def update_chunk(
    session: Session,
    doc: Document,
    chunk_id: int,
    *,
    text: str | None = None,
    heading: Any = _KEEP,
    chunk_set_id: int | None = None,
) -> Chunk:
    _require_processed(doc)
    chunk = _get_chunk(session, doc, chunk_id, chunk_set_id)

    if text is not None:
        chunk.text = _normalize_text(text)
        chunk.embedding = None
    if heading is not _KEEP:
        if heading is None:
            chunk.heading = None
        else:
            value = str(heading).strip()
            chunk.heading = value or None

    session.flush()
    session.refresh(chunk)
    return chunk


def delete_chunk(
    session: Session, doc: Document, chunk_id: int, chunk_set_id: int | None = None
) -> None:
    _require_processed(doc)
    chunk = _get_chunk(session, doc, chunk_id, chunk_set_id)
    session.delete(chunk)
    session.flush()

    rest = [c.id for c in _ordered_chunks(session, doc.id, chunk_set_id)]
    if rest:
        _renumber(session, doc.id, rest, chunk_set_id)


def merge_chunks(
    session: Session, doc: Document, chunk_ids: list[int], chunk_set_id: int | None = None
) -> Chunk:
    _require_processed(doc)
    if len(chunk_ids) < 2:
        raise AppError("Для объединения нужно минимум два фрагмента", 400, "merge_too_few")
    if len(set(chunk_ids)) != len(chunk_ids):
        raise AppError("В списке есть повторяющиеся фрагменты", 400, "merge_duplicate")

    by_id = {c.id: c for c in _ordered_chunks(session, doc.id, chunk_set_id)}
    missing = [cid for cid in chunk_ids if cid not in by_id]
    if missing:
        raise AppError("Фрагмент не найден", 404, "not_found")

    ordered = [by_id[cid] for cid in chunk_ids]
    keeper = min(ordered, key=lambda c: c.position)

    starts = [c.page_from for c in ordered if c.page_from is not None]
    ends = [c.page_to for c in ordered if c.page_to is not None]

    keeper.text = "\n\n".join(c.text for c in ordered)
    keeper.heading = ordered[0].heading
    keeper.page_from = min(starts) if starts else None
    keeper.page_to = max(ends) if ends else None
    keeper.embedding = None

    for c in ordered:
        if c.id != keeper.id:
            session.delete(c)
    session.flush()

    rest = [c.id for c in _ordered_chunks(session, doc.id, chunk_set_id)]
    _renumber(session, doc.id, rest, chunk_set_id)
    session.refresh(keeper)
    return keeper


def split_chunk(
    session: Session,
    doc: Document,
    chunk_id: int,
    parts: list[tuple[str, Any]],
    chunk_set_id: int | None = None,
) -> list[Chunk]:
    """Разбить один фрагмент на части. Первая часть остаётся в исходной записи"""
    _require_processed(doc)
    if len(parts) < 2:
        raise AppError("Для разделения нужно минимум две части", 400, "split_too_few")

    normalized: list[tuple[str, Any]] = []
    for text, heading in parts:
        clean = _normalize_text(text)
        if heading is _KEEP:
            normalized.append((clean, _KEEP))
        elif heading is None:
            normalized.append((clean, None))
        else:
            value = str(heading).strip()
            normalized.append((clean, value or None))

    source = _get_chunk(session, doc, chunk_id, chunk_set_id)
    first_text, first_heading = normalized[0]
    source.text = first_text
    source.embedding = None
    if first_heading is not _KEEP:
        source.heading = first_heading

    ordered = _ordered_chunks(session, doc.id, chunk_set_id)
    insert_at = next(i for i, c in enumerate(ordered) if c.id == source.id) + 1
    ordered_ids = [c.id for c in ordered]

    created: list[Chunk] = [source]
    for text, heading in normalized[1:]:
        chunk = Chunk(
            document_id=doc.id,
            chunk_set_id=source.chunk_set_id,
            position=len(ordered_ids),
            heading=None if heading is _KEEP else heading,
            page_from=None,
            page_to=None,
            text=text,
            embedding=None,
        )
        session.add(chunk)
        session.flush()
        ordered_ids.insert(insert_at, chunk.id)
        insert_at += 1
        created.append(chunk)

    _renumber(session, doc.id, ordered_ids, chunk_set_id)
    for chunk in created:
        session.refresh(chunk)
    return created
