import logging
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.courses import content as C
from app.courses import planning, service, similarity, verify
from app.db import SessionLocal
from app.errors import AppError
from app.files.chunk_sets import (
    course_chunk_ids,
    course_chunks,
    create_baseline_set,
    set_is_used_by_course,
)
from app.journal.processing_log import Stage, log_stage, write_log
from app.llm.errors import LLMError
from app.llm.schemas import CourseOutline, SectionContent
from app.llm.service import GenerationResult, LLMService, get_llm_service
from app.models import (
    Author,
    Chunk,
    ChunkSet,
    Course,
    CourseStatus,
    Document,
    DocumentStatus,
    LogLevel,
    Section,
    SectionStatus,
    SectionVersion,
    section_version_chunk,
)

logger = logging.getLogger("app.generation")

PLACEHOLDER = "outline" 
FATAL_CODES = {"llm_no_api_key", "llm_auth", "llm_rate_limit_daily"}  
INTERRUPTED_MESSAGE = "Генерация была прервана перезапуском сервера. Создайте курс заново или сгенерируйте разделы по одному"


# данные

def source_of(chunk: Chunk, document_name: str | None = None) -> planning.SourceChunk:
    return planning.SourceChunk(
        chunk.id, chunk.position, chunk.heading, chunk.page_from, chunk.page_to, chunk.text, document_name
    )


def load_sources(
    session: Session, document_ids: list[int], course_id: int | None = None
) -> list[planning.SourceChunk]:
    """Фрагменты наборов, которые использует курс. Без курса — фрагменты документов."""
    multi = len(document_ids) > 1
    names = dict(session.execute(select(Document.id, Document.file_name).where(Document.id.in_(document_ids))).all())
    if course_id is not None:
        rows = course_chunks(session, course_id, document_ids)
        return [source_of(c, names.get(c.document_id) if multi else None) for c in rows]
    result: list[planning.SourceChunk] = []
    for doc_id in document_ids:
        rows = session.scalars(select(Chunk).where(Chunk.document_id == doc_id).order_by(Chunk.position))
        result += [source_of(c, names.get(doc_id) if multi else None) for c in rows]
    return result


def assign_chunk_sets(
    session: Session,
    document_ids: list[int],
    chunk_set_ids: list[int] | None,
) -> dict[int, int]:
    """Проверить наборы выбранных документов и вернуть соответствие документ -> набор."""
    if chunk_set_ids is None:
        assigned: dict[int, int] = {}
        for doc_id in document_ids:
            doc = session.get(Document, doc_id)
            chunk_set = create_baseline_set(session, doc)
            if chunk_set is not None:
                assigned[doc_id] = chunk_set.id
        return assigned

    ids = list(chunk_set_ids)
    if len(ids) != len(set(ids)):
        raise AppError("В списке наборов фрагментов есть повторы", 422, "bad_chunk_sets")
    sets = {s.id: s for s in session.scalars(select(ChunkSet).where(ChunkSet.id.in_(ids)))}
    missing = [i for i in ids if i not in sets]
    if missing:
        raise AppError(
            f"Набор фрагментов не найден: {', '.join(map(str, missing))}",
            404,
            "chunk_set_not_found",
        )

    assigned = {}
    for set_id in ids:
        chunk_set = sets[set_id]
        if chunk_set.document_id not in document_ids:
            raise AppError(
                f"Набор фрагментов {set_id} относится к документу, который не выбран для курса",
                422,
                "bad_chunk_sets",
            )
        if chunk_set.document_id in assigned:
            raise AppError(
                "Для одного документа передано несколько наборов фрагментов",
                422,
                "bad_chunk_sets",
            )
        if set_is_used_by_course(session, set_id):
            raise AppError(
                f"Набор фрагментов {set_id} уже используется другим курсом. Вернитесь к выбору метода и создайте набор заново",
                409,
                "chunk_set_in_use",
            )
        assigned[chunk_set.document_id] = set_id

    without_set = [doc_id for doc_id in document_ids if doc_id not in assigned]
    if without_set:
        raise AppError(
            "Не для всех выбранных документов передан набор фрагментов. Вернитесь к выбору метода",
            422,
            "bad_chunk_sets",
        )
    return assigned


def check_enabled_for(session: Session, document_ids: list[int]) -> bool:
    """Проверка на выдумки выключена, только если пользователь выключил её у всех документов курса."""
    flags = session.scalars(select(Document.check_enabled).where(Document.id.in_(document_ids))).all()
    return any(flags)


def is_placeholder(version: SectionVersion | None) -> bool:
    return version is not None and version.prompt_name == PLACEHOLDER


TOPIC_PROMPT = "section_by_topic"


def store_generated(
    session: Session, section: Section, data: dict[str, Any], result: GenerationResult,
    check: dict[str, Any], hint: str = "", prompt_name: str | None = None,
) -> None:
    """Записать сгенерированный раздел."""
    name = prompt_name or result.prompt_name
    current = session.get(SectionVersion, section.current_version_id) if section.current_version_id else None
    if is_placeholder(current):
        content = C.SectionContentIn.model_validate(data).model_dump()
        current.content = content
        current.author = Author.AI
        current.model = result.model
        current.prompt_name = name
        current.user_hint = hint or None
        current.check_result = check
        session.execute(delete(section_version_chunk).where(section_version_chunk.c.section_version_id == current.id))
        allowed = course_chunk_ids(session, section.course_id)
        valid = [i for i in content["source_chunk_ids"] if i in allowed]
        if valid:
            session.execute(section_version_chunk.insert(), [{"section_version_id": current.id, "chunk_id": c} for c in valid])
        section.title = content["title"]
    else:
        service.add_version(
            session, section, data, Author.AI, model=result.model,
            prompt_name=name, user_hint=hint or None, check_result=check,
        )
    section.status = SectionStatus.READY if check.get("ok", True) else SectionStatus.HAS_ISSUES


def write_section(
    session: Session, section: Section, course: Course, document_ids: list[int],
    chunks: list[planning.SourceChunk], llm: LLMService, hint: str = "", topic: str = "",
) -> GenerationResult:
    """Один раздел: текст источников -> модель -> проверка -> запись."""
    hint = (hint or "").strip()
    topic = (topic or "").strip()
    text, used = planning.format_chunks(chunks, settings.llm_max_input_chars)
    result = llm.generate(
        "section", SectionContent,
        course_title=course.title, section_title=section.title,
        user_hint=hint, topic=topic, chunks=text,
    )
    data = result.data.model_dump()  

    data["source_chunk_ids"] = [i for i in dict.fromkeys(data["source_chunk_ids"]) if i in used] or used
    if check_enabled_for(session, document_ids):
        by_id = {c.id: c.text for c in chunks}
        known_files = None
        if len(document_ids) > 1:
            known_files = list(session.scalars(select(Document.file_name).where(Document.id.in_(document_ids))))
        check = verify.check_section(data, "\n".join(by_id[i] for i in used), set(used), known_files)
        check["unknown_chunk_ids"] = [i for i in result.data.source_chunk_ids if i not in used]  
        check["ok"] = not check["unsupported"] and not check["unknown_chunk_ids"] and not check.get("unknown_files")
    else:
        check = {"ok": True, "skipped": True}
    # Тема сохраняется в user_hint, чтобы «Сгенерировать заново» её подставило снова
    stored_hint = topic or hint
    store_generated(
        session, section, data, result, check, stored_hint,
        prompt_name=TOPIC_PROMPT if topic else None,
    )
    return result


# создание курса

def start_course_generation(
    session: Session,
    document_ids: list[int] | None = None,
    replace: bool = False,
    allow_duplicate: bool = False,
    chunk_set_ids: list[int] | None = None,
) -> Course:
    """Проверить условия и создать пустой курс из одного или нескольких документов."""
    if replace and allow_duplicate:
        raise AppError(
            "Укажите либо replace, либо allow_duplicate, не оба сразу",
            422,
            "conflicting_flags",
        )
    if document_ids is None:
        document_ids = list(session.scalars(
            select(Document.id).where(Document.status == DocumentStatus.PROCESSED).order_by(Document.id)
        ))
    ids = list(dict.fromkeys(document_ids))
    if not ids:
        raise AppError("Нет обработанных документов: загрузите файлы и нажмите «Обработать»", 422, "no_documents")
    if len(ids) > settings.max_documents_per_course:
        raise AppError(
            f"В один курс можно взять не больше {settings.max_documents_per_course} документов, сейчас {len(ids)}. "
            "Удалите лишние документы", 422, "too_many_documents",
        )
    documents = {d.id: d for d in session.scalars(select(Document).where(Document.id.in_(ids)))}
    missing = [i for i in ids if i not in documents]
    if missing:
        raise AppError(f"Документ не найден: {', '.join(map(str, missing))}", 404, "not_found")
    not_ready = [documents[i].file_name for i in ids if documents[i].status != DocumentStatus.PROCESSED]
    if not_ready:
        raise AppError(
            "Сначала обработайте документы (кнопка «Обработать»): " + ", ".join(f"«{n}»" for n in not_ready),
            409, "not_processed",
        )
    if not settings.active_llm_api_key:
        raise LLMError(
            f"Не задан ключ {settings.active_llm_key_name}. Укажите ключ в файле .env и перезапустите backend",
            code="llm_no_api_key", status_code=503,
        )
    existing = service.courses_with_documents(session, ids)
    # replace может снять и «застрявший» GENERATING; иначе блок до удаления
    if any(c.status == CourseStatus.GENERATING for c in existing) and not replace:
        raise AppError("Такой курс уже создаётся", 409, "already_generating")
    if existing and not replace and not allow_duplicate:
        raise AppError("Курс из этого набора документов уже создан", 409, "course_exists")
    assigned_sets = assign_chunk_sets(session, ids, chunk_set_ids)
    if existing and replace:
        for course in existing:
            service.delete_course_with_sets(session, course)
        session.flush()
    title = documents[ids[0]].file_name if len(ids) == 1 else f"Курс из документов: {len(ids)}"
    course = Course(title=title, description="", goals=[], status=CourseStatus.GENERATING)
    session.add(course)
    session.flush()
    service.link_documents(session, course.id, ids, assigned_sets)
    session.commit()
    for doc_id in ids:
        write_log(doc_id, Stage.OUTLINE, "Создание курса запущено пользователем"
                  + (f" (документов в курсе: {len(ids)})" if len(ids) > 1 else ""))
    return course


def mark_course_failed(course_id: int, message: str) -> None:
    with SessionLocal() as session:
        course = session.get(Course, course_id)
        if course is not None:
            course.status = CourseStatus.FAILED
            course.error_message = message
            for s in session.scalars(select(Section).where(Section.course_id == course_id, Section.status == SectionStatus.GENERATING)):
                s.status = SectionStatus.FAILED
            session.commit()


def make_outline(
    llm: LLMService,
    chunks: list[planning.SourceChunk],
    clusters: list[list[planning.SourceChunk]] | None = None,
) -> CourseOutline:
    """Составление плана курса."""
    reps = [g[0] for g in clusters] if clusters else chunks
    groups = planning.overview_groups(reps, settings.llm_max_input_chars)
    outline = llm.generate(
        "course_outline", CourseOutline,
        chunks=planning.outline_overview(reps, settings.llm_max_input_chars),
    ).data
    outline = planning.expand_groups(outline, groups)
    if clusters:
        outline = planning.expand_groups(outline, clusters)
    try:
        return planning.clean_outline(outline, {c.id for c in chunks})
    except ValueError as exc:
        raise LLMError(f"Модель составила неверный план курса: {exc}. Повторите создание курса",
                       code="llm_bad_outline") from exc


def run_course_generation(course_id: int, llm: LLMService | None = None) -> None:
    """Фоновая задача: план курса -> разделы по одному. Ход работы в БД и в журнале."""
    try:
        _run(course_id, llm or get_llm_service())
    except LLMError as exc:
        logger.warning("Курс %s: %s", course_id, exc.message)
        mark_course_failed(course_id, exc.message)
    except Exception:
        logger.exception("Курс %s: неожиданная ошибка генерации", course_id)
        mark_course_failed(course_id, "Не удалось создать курс из-за внутренней ошибки. Подробности в журнале")


def _run(course_id: int, llm: LLMService) -> None:
    with SessionLocal() as session:
        course = session.get(Course, course_id)
        doc_ids = service.course_document_ids(session, course_id)
        if not doc_ids:
            raise LLMError("У курса нет документов: создайте курс заново", code="no_documents", status_code=409)
        doc_id = doc_ids[0]  
        chunks = load_sources(session, doc_ids, course_id)
        if not chunks:
            raise LLMError("У документов нет фрагментов: сначала нажмите «Обработать»", code="no_chunks", status_code=409)

        clusters = similarity.cluster_sources(session, doc_ids, chunks, course_id=course_id)
        merged = sum(1 for g in clusters if len(g) > 1)
        if merged:
            write_log(
                doc_id, Stage.OUTLINE,
                f"Схожих групп фрагментов: {merged} (порог {settings.chunk_similarity_threshold})",
            )

        # 1. План курса
        with log_stage(doc_id, Stage.OUTLINE, "План курса"):
            outline = make_outline(llm, chunks, clusters)
        course.title = outline.title.strip()
        course.description = outline.description.strip()
        course.goals = outline.goals
        for old in session.scalars(select(Section).where(Section.course_id == course_id)):
            session.delete(old)
        session.flush()

        # Разделы появляются сразу (статус GENERATING).
        sections: list[tuple[int, list[int]]] = []
        for position, item in enumerate(outline.sections):
            section = Section(course_id=course_id, position=position, title=item.title.strip(), status=SectionStatus.GENERATING)
            session.add(section)
            session.flush()
            placeholder = C.empty_content(section.title)
            placeholder["source_chunk_ids"] = item.chunk_ids
            service.add_version(session, section, placeholder, Author.AI, prompt_name=PLACEHOLDER)
            section.status = SectionStatus.GENERATING
            sections.append((section.id, item.chunk_ids))
        session.commit()
        uncovered = planning.uncovered_chunks(outline, [c.id for c in chunks])
        if uncovered:
            write_log(doc_id, Stage.OUTLINE, f"В плане нет фрагментов: {len(uncovered)} из {len(chunks)}", LogLevel.WARN)

    # 2. Разделы по одному; ошибка одного раздела не останавливает остальные
    by_id = {c.id: c for c in chunks}
    errors: list[str] = []
    fatal = False
    for number, (section_id, chunk_ids) in enumerate(sections, start=1):
        with SessionLocal() as session:
            section = session.get(Section, section_id)
            if fatal:
                section.status = SectionStatus.FAILED
                session.commit()
                continue
            course = session.get(Course, course_id)
            title = section.title
            try:
                with log_stage(doc_id, Stage.SECTION, f"Раздел {number}/{len(sections)} «{title}»"):
                    write_section(session, section, course, doc_ids, [by_id[i] for i in chunk_ids], llm)
                session.commit()
            except LLMError as exc:
                session.rollback()
                section = session.get(Section, section_id)
                section.status = SectionStatus.FAILED
                session.commit()
                errors.append(f"«{title}»: {exc.message}")
                fatal = exc.code in FATAL_CODES

    # 3. Итог
    with SessionLocal() as session:
        course = session.get(Course, course_id)
        statuses = [s.status for s in session.scalars(select(Section).where(Section.course_id == course_id))]
        done = sum(1 for s in statuses if s != SectionStatus.FAILED)
        course.status = CourseStatus.READY if done else CourseStatus.FAILED
        course.error_message = (
            f"Не удалось сгенерировать разделов: {len(statuses) - done}. " + errors[0] if errors else None
        )
        session.commit()
    write_log(doc_id, Stage.SECTION, f"Курс готов: разделов {done} из {len(statuses)}",
              LogLevel.INFO if not errors else LogLevel.WARN)


def recover_interrupted_courses() -> int:
    """При запуске сервера: курсы, которые генерировались в момент перезапуска, помечаем ошибкой."""
    with SessionLocal() as session:
        stuck = list(session.scalars(select(Course).where(Course.status == CourseStatus.GENERATING)))
        for course in stuck:
            course.status = CourseStatus.FAILED
            course.error_message = INTERRUPTED_MESSAGE
            for s in session.scalars(select(Section).where(Section.course_id == course.id, Section.status == SectionStatus.GENERATING)):
                s.status = SectionStatus.FAILED
        session.commit()
        return len(stuck)


# повторная генерация раздела

def source_chunks(session: Session, section: Section) -> list[planning.SourceChunk]:
    """Фрагменты раздела: те, на которые он ссылается; если ссылок нет - весь документ."""
    course = session.get(Course, section.course_id)
    ids = service.current_content(session, section).get("source_chunk_ids") or []
    chunks = load_sources(session, service.course_document_ids(session, course.id), course.id)
    return [c for c in chunks if c.id in ids] if ids else chunks


def regenerate_section(session: Session, section_id: int, hint: str = "", llm: LLMService | None = None) -> Section:
    """Заново написать один раздел. Остальной курс не меняется, прежний текст остаётся в истории версий."""
    section = service.get_section(session, section_id)
    course = session.get(Course, section.course_id)
    doc_ids = service.course_document_ids(session, course.id)
    llm = llm or get_llm_service()
    chunks = source_chunks(session, section)
    if not chunks:
        raise AppError("У документов нет фрагментов: сначала нажмите «Обработать»", 409, "no_chunks")
    current = session.get(SectionVersion, section.current_version_id) if section.current_version_id else None
    topic = ""
    if current and current.prompt_name == TOPIC_PROMPT and current.user_hint:
        topic = current.user_hint
    write_section(session, section, course, doc_ids, chunks, llm, hint.strip(), topic=topic)
    if course.status == CourseStatus.FAILED and section.status != SectionStatus.FAILED:
        course.status = CourseStatus.READY  # курс снова пригоден: хотя бы раздел получился
        course.error_message = None
    session.commit()
    write_log(doc_ids[0], Stage.SECTION, f"Раздел «{section.title}» сгенерирован заново")
    return section
