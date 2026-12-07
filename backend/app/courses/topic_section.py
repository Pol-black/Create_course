"""
Поиск фрагментов курса по теме пользователя (эмбеддинги + cosine)
и создание раздела по выбранным chunk (generate-by-topic).
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.courses import content as C
from app.courses import generation, service
from app.courses.similarity import ensure_embeddings
from app.db import SessionLocal
from app.embeddings import cosine, embed_text, require_ready
from app.errors import AppError
from app.journal.processing_log import Stage, log_stage, write_log
from app.llm.errors import LLMError
from app.llm.service import get_llm_service
from app.models import (
    Author,
    Chunk,
    Course,
    CourseStatus,
    Document,
    LogLevel,
    Section,
    SectionStatus,
)

logger = logging.getLogger("app.topic_section")

EXCERPT_CHARS = 200


def _require_searchable(course: Course) -> None:
    if course.status == CourseStatus.GENERATING:
        raise AppError(
            "Курс ещё создаётся. Дождитесь окончания генерации и повторите поиск",
            409,
            "course_generating",
        )


def resolve_course_doc_ids(
    session: Session,
    course_id: int,
    document_ids: list[int] | None,
) -> list[int]:
    """Документы курса; если переданы id — только их пересечение с курсом."""
    course_ids = service.course_document_ids(session, course_id)
    if not course_ids:
        raise AppError("У курса нет документов", 422, "no_documents")
    if not document_ids:
        return course_ids
    wanted = list(dict.fromkeys(document_ids))
    allowed = set(course_ids)
    unknown = [i for i in wanted if i not in allowed]
    if unknown:
        raise AppError(
            f"Документы не входят в курс: {', '.join(map(str, unknown))}",
            400,
            "bad_document_ids",
        )
    # сохранить порядок курса
    return [i for i in course_ids if i in set(wanted)]


def _excerpt(text: str, limit: int = EXCERPT_CHARS) -> str:
    flat = " ".join((text or "").split())
    if len(flat) <= limit:
        return flat
    return flat[:limit].rsplit(" ", 1)[0] + "…"


def search_chunks_by_topic(
    session: Session,
    course_id: int,
    topic: str,
    document_ids: list[int] | None = None,
) -> list[dict]:
    """Top-k фрагментов курса по cosine к теме"""
    topic = (topic or "").strip()
    if not topic:
        raise AppError("Укажите тему раздела", 400, "empty_topic")
    require_ready()

    course = service.get_course(session, course_id)
    _require_searchable(course)
    doc_ids = resolve_course_doc_ids(session, course_id, document_ids)

    vectors = ensure_embeddings(session, doc_ids)
    if not vectors:
        return []

    topic_vec = embed_text(topic)
    min_score = settings.topic_search_min_score
    top_k = settings.topic_search_top_k

    rows = list(
        session.scalars(
            select(Chunk)
            .where(Chunk.document_id.in_(doc_ids), Chunk.id.in_(vectors.keys()))
            .order_by(Chunk.document_id, Chunk.position)
        )
    )
    names = dict(
        session.execute(select(Document.id, Document.file_name).where(Document.id.in_(doc_ids))).all()
    )

    scored: list[tuple[float, Chunk]] = []
    for chunk in rows:
        score = cosine(topic_vec, vectors[chunk.id])
        if score >= min_score:
            scored.append((score, chunk))
    scored.sort(key=lambda x: x[0], reverse=True)
    scored = scored[:top_k]

    hits: list[dict] = []
    for score, chunk in scored:
        hits.append(
            {
                "chunk_id": chunk.id,
                "document_id": chunk.document_id,
                "file_name": names.get(chunk.document_id),
                "heading": chunk.heading,
                "page_from": chunk.page_from,
                "page_to": chunk.page_to,
                "score": round(score, 4),
                "excerpt": _excerpt(chunk.text),
                "preselected": True,
            }
        )
    return hits


def _validate_chunk_ids(session: Session, course_id: int, chunk_ids: list[int]) -> list[int]:
    ids = list(dict.fromkeys(int(i) for i in chunk_ids))
    if not ids:
        raise AppError("Выберите хотя бы один фрагмент", 400, "empty_chunks")
    doc_ids = service.course_document_ids(session, course_id)
    if not doc_ids:
        raise AppError("У курса нет документов", 422, "no_documents")
    valid = list(
        session.scalars(
            select(Chunk.id).where(Chunk.id.in_(ids), Chunk.document_id.in_(doc_ids))
        )
    )
    missing = [i for i in ids if i not in set(valid)]
    if missing:
        raise AppError(
            f"Фрагменты не входят в документы курса: {', '.join(map(str, missing))}",
            400,
            "bad_chunk_ids",
        )
    # порядок как у пользователя (релевантность с шага поиска)
    return ids


def start_topic_section(
    session: Session,
    course_id: int,
    topic: str,
    chunk_ids: list[int],
    after_section_id: int | None = None,
) -> Section:
    """Создать раздел GENERATING с placeholder-версией. Генерацию запускает API в фоне."""
    topic = (topic or "").strip()
    if not topic:
        raise AppError("Укажите тему раздела", 400, "empty_topic")
    if not settings.llm_api_key:
        raise LLMError(
            "Не задан ключ LLM_API_KEY. Укажите ключ в файле .env и перезапустите backend",
            code="llm_no_api_key",
            status_code=503,
        )

    course = service.get_course(session, course_id)
    _require_searchable(course)
    chunk_ids = _validate_chunk_ids(session, course_id, chunk_ids)

    if after_section_id is not None:
        after = service.get_section(session, after_section_id)
        if after.course_id != course_id:
            raise AppError("Раздел не принадлежит этому курсу", 400, "bad_section")
        insert_at = after.position + 1
        # Двухшаговый сдвиг: иначе UNIQUE (course_id, position) при position+1
        session.execute(
            update(Section)
            .where(Section.course_id == course_id, Section.position >= insert_at)
            .values(position=Section.position + service.OFFSET)
        )
        session.execute(
            update(Section)
            .where(Section.course_id == course_id, Section.position >= insert_at + service.OFFSET)
            .values(position=Section.position - service.OFFSET + 1)
        )
        session.expire_all()
    else:
        max_pos = session.scalar(
            select(func.max(Section.position)).where(Section.course_id == course_id)
        )
        insert_at = (max_pos if max_pos is not None else -1) + 1

    title = topic if len(topic) <= 120 else topic[:117] + "…"
    section = Section(
        course_id=course_id,
        position=insert_at,
        title=title,
        status=SectionStatus.GENERATING,
    )
    session.add(section)
    session.flush()

    placeholder = C.empty_content(title)
    placeholder["source_chunk_ids"] = chunk_ids
    # PLACEHOLDER ("outline"), чтобы write_section заполнил эту же версию
    service.add_version(
        session, section, placeholder, Author.AI,
        prompt_name=generation.PLACEHOLDER, user_hint=topic,
    )
    section.status = SectionStatus.GENERATING
    service.touch_course(session, course_id)
    session.commit()

    doc_id = service.course_document_ids(session, course_id)[0]
    write_log(
        doc_id, Stage.SECTION,
        f"Раздел по теме «{topic}»: выбрано фрагментов {len(chunk_ids)}, создание запущено",
    )
    return section


def run_topic_section_generation(section_id: int, chunk_ids: list[int], topic: str) -> None:
    """Фон: write_section по выбранным фрагментам."""
    topic = (topic or "").strip()
    try:
        with SessionLocal() as session:
            section = session.get(Section, section_id)
            if section is None:
                return
            course = session.get(Course, section.course_id)
            doc_ids = service.course_document_ids(session, course.id)
            if not doc_ids:
                section.status = SectionStatus.FAILED
                session.commit()
                return

            by_id = {c.id: c for c in generation.load_sources(session, doc_ids)}
            chunks = [by_id[i] for i in chunk_ids if i in by_id]
            if not chunks:
                section.status = SectionStatus.FAILED
                session.commit()
                write_log(
                    doc_ids[0], Stage.SECTION,
                    f"Раздел по теме «{topic}»: нет фрагментов",
                    LogLevel.ERROR,
                )
                return

            llm = get_llm_service()
            with log_stage(doc_ids[0], Stage.SECTION, f"Раздел по теме «{topic}»"):
                generation.write_section(
                    session, section, course, doc_ids, chunks, llm, topic=topic,
                )
            if course.status == CourseStatus.FAILED and section.status != SectionStatus.FAILED:
                course.status = CourseStatus.READY
                course.error_message = None
            session.commit()
            write_log(
                doc_ids[0], Stage.SECTION,
                f"Раздел по теме создан: «{section.title}» (фрагментов в промпте до лимита)",
            )
    except LLMError as exc:
        logger.warning("Раздел %s по теме: %s", section_id, exc.message)
        _fail_section(section_id, exc.message)
    except Exception:
        logger.exception("Раздел %s по теме: неожиданная ошибка", section_id)
        _fail_section(section_id, "Не удалось создать раздел по теме")


def _fail_section(section_id: int, message: str) -> None:
    with SessionLocal() as session:
        section = session.get(Section, section_id)
        if section is None:
            return
        section.status = SectionStatus.FAILED
        session.commit()
        doc_ids = service.course_document_ids(session, section.course_id)
        if doc_ids:
            write_log(doc_ids[0], Stage.SECTION, f"Раздел по теме: ошибка: {message}")
