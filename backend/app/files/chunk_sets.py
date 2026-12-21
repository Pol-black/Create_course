"""Наборы фрагментов."""

from __future__ import annotations

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.embeddings import embed_texts
from app.errors import AppError
from app.files.chunk_methods import METHODS, chunk_paragraphs
from app.files.document_based import paragraphs_from_json, text_to_paragraphs
from app.journal.processing_log import Stage, write_log
from app.models import (
    Chunk,
    ChunkSet,
    Document,
    DocumentStatus,
    SectionVersion,
    course_document,
)


def document_paragraphs(doc: Document):
    if doc.paragraphs:
        return paragraphs_from_json(doc.paragraphs)
    return text_to_paragraphs(doc.extracted_text or "")


def document_baseline_set_id(session: Session, document_id: int) -> int | None:
    """Первый набор baseline документа."""
    return session.scalar(
        select(ChunkSet.id)
        .where(ChunkSet.document_id == document_id, ChunkSet.method == "baseline")
        .order_by(ChunkSet.id)
        .limit(1)
    )


def document_chunk_filter(session: Session, document_id: int):
    """Условие для фрагментов документа на странице документа."""
    set_id = document_baseline_set_id(session, document_id)
    if set_id is None:
        return (Chunk.document_id == document_id) & Chunk.chunk_set_id.is_(None)
    return (Chunk.document_id == document_id) & or_(
        Chunk.chunk_set_id == set_id,
        Chunk.chunk_set_id.is_(None),
    )


def course_set_ids(session: Session, course_id: int, document_ids: list[int] | None = None) -> list[int]:
    stmt = select(course_document.c.document_id, course_document.c.chunk_set_id).where(
        course_document.c.course_id == course_id
    ).order_by(course_document.c.position)
    result = []
    for document_id, set_id in session.execute(stmt).all():
        if document_ids is not None and document_id not in document_ids:
            continue
        if set_id is None:
            set_id = document_baseline_set_id(session, document_id)
        if set_id is not None:
            result.append(set_id)
    return result


def course_chunks(session: Session, course_id: int, document_ids: list[int] | None = None) -> list[Chunk]:
    """Фрагменты наборов, которые использует курс."""
    links = session.execute(
        select(course_document.c.document_id, course_document.c.chunk_set_id)
        .where(course_document.c.course_id == course_id)
        .order_by(course_document.c.position)
    ).all()
    order = {doc_id: i for i, (doc_id, _) in enumerate(links)}
    chunks: list[Chunk] = []
    for document_id, set_id in links:
        if document_ids is not None and document_id not in document_ids:
            continue
        if set_id is None:
            condition = document_chunk_filter(session, document_id)
        else:
            condition = Chunk.chunk_set_id == set_id
        chunks.extend(session.scalars(select(Chunk).where(condition).order_by(Chunk.position)))
    chunks.sort(key=lambda c: (order.get(c.document_id, 0), c.position))
    return chunks


def course_chunk_ids(session: Session, course_id: int) -> set[int]:
    return {c.id for c in course_chunks(session, course_id)}


def create_chunk_sets(session: Session, document_ids: list[int], method: str) -> list[dict]:
    if method not in METHODS:
        raise AppError(f"Неизвестный метод деления на фрагменты: {method}", 422, "unknown_chunk_method")
    ids = list(dict.fromkeys(document_ids))
    if not ids:
        raise AppError("Выберите хотя бы один документ", 422, "no_documents")
    if len(ids) > settings.max_documents_per_course:
        raise AppError(
            f"В один курс можно взять не больше {settings.max_documents_per_course} документов",
            422,
            "too_many_documents",
        )

    documents = {d.id: d for d in session.scalars(select(Document).where(Document.id.in_(ids)))}
    missing = [i for i in ids if i not in documents]
    if missing:
        raise AppError(f"Документ не найден: {', '.join(map(str, missing))}", 404, "not_found")
    not_ready = [documents[i].file_name for i in ids if documents[i].status != DocumentStatus.PROCESSED]
    if not_ready:
        raise AppError(
            "Сначала обработайте документы: " + ", ".join(f"«{name}»" for name in not_ready),
            409,
            "not_processed",
        )

    prepared = []
    for doc_id in ids:
        doc = documents[doc_id]
        chunks = chunk_paragraphs(method, document_paragraphs(doc))
        if not chunks:
            raise AppError(f"В документе «{doc.file_name}» не получилось выделить фрагменты", 422, "no_chunks")
        vectors = embed_texts([c.text for c in chunks])
        prepared.append((doc, chunks, vectors))

    result = []
    for doc, chunks, vectors in prepared:
        chunk_set = ChunkSet(document_id=doc.id, method=method)
        session.add(chunk_set)
        session.flush()
        session.add_all(
            Chunk(
                document_id=doc.id,
                chunk_set_id=chunk_set.id,
                position=c.position,
                heading=c.heading,
                page_from=c.page_from,
                page_to=c.page_to,
                text=c.text,
                embedding=vec,
            )
            for c, vec in zip(chunks, vectors)
        )
        result.append(
            {
                "document_id": doc.id,
                "file_name": doc.file_name,
                "chunk_set_id": chunk_set.id,
                "method": method,
                "chunks_count": len(chunks),
            }
        )
        write_log(doc.id, Stage.CHUNK, f"Набор фрагментов {chunk_set.id}, метод {method}: фрагментов {len(chunks)}")
    session.commit()
    return result


def create_baseline_set(session: Session, doc: Document) -> ChunkSet | None:
    """Новый набор baseline."""
    chunks = chunk_paragraphs("baseline", document_paragraphs(doc))
    if not chunks:
        return None
    vectors = embed_texts([c.text for c in chunks])
    chunk_set = ChunkSet(document_id=doc.id, method="baseline")
    session.add(chunk_set)
    session.flush()
    session.add_all(
        Chunk(
            document_id=doc.id,
            chunk_set_id=chunk_set.id,
            position=c.position,
            heading=c.heading,
            page_from=c.page_from,
            page_to=c.page_to,
            text=c.text,
            embedding=vec,
        )
        for c, vec in zip(chunks, vectors)
    )
    session.flush()
    return chunk_set


def get_chunk_set(session: Session, chunk_set_id: int) -> ChunkSet:
    chunk_set = session.get(ChunkSet, chunk_set_id)
    if chunk_set is None:
        raise AppError("Набор фрагментов не найден", 404, "not_found")
    return chunk_set


def set_is_used_by_course(session: Session, chunk_set_id: int) -> bool:
    return bool(
        session.scalar(
            select(func.count())
            .select_from(course_document)
            .where(course_document.c.chunk_set_id == chunk_set_id)
        )
    )


def copy_chunk_set(session: Session, source: ChunkSet) -> ChunkSet:
    """Копия набора фрагментов."""
    copied = ChunkSet(document_id=source.document_id, method=source.method)
    session.add(copied)
    session.flush()
    rows = session.scalars(
        select(Chunk).where(Chunk.chunk_set_id == source.id).order_by(Chunk.position)
    ).all()
    session.add_all(
        Chunk(
            document_id=c.document_id,
            chunk_set_id=copied.id,
            position=c.position,
            heading=c.heading,
            page_from=c.page_from,
            page_to=c.page_to,
            text=c.text,
            embedding=c.embedding,
        )
        for c in rows
    )
    session.flush()
    return copied


def delete_unused_sets_of_courses(session: Session, set_ids: list[int]) -> None:
    """Удаление неиспользуемых наборов фрагментов."""
    ids = [i for i in set_ids if i is not None]
    if not ids:
        return
    session.flush()
    still_used = set(
        session.scalars(
            select(course_document.c.chunk_set_id).where(course_document.c.chunk_set_id.in_(ids))
        )
    )
    source_ids: set[int] = set()
    for content in session.scalars(select(SectionVersion.content)):
        for item in (content or {}).get("source_chunk_ids") or []:
            try:
                source_ids.add(int(item))
            except (TypeError, ValueError):
                continue
    referenced = set()
    if source_ids:
        referenced = set(
            session.scalars(
                select(Chunk.chunk_set_id).where(
                    Chunk.id.in_(source_ids),
                    Chunk.chunk_set_id.in_(ids),
                )
            )
        )
    removable = [i for i in ids if i not in still_used and i not in referenced]
    if removable:
        session.execute(delete(ChunkSet).where(ChunkSet.id.in_(removable)))
