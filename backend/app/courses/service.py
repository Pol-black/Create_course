"""
Курсы в базе.
"""

from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.courses import content as C
from app.courses.planning import pages_text
from app.errors import AppError
from app.files.chunk_sets import course_chunk_ids, delete_unused_sets_of_courses
from app.models import (
    Author,
    Chunk,
    Course,
    CourseStatus,
    Document,
    Section,
    SectionStatus,
    SectionVersion,
    course_document,
)

OFFSET = 1_000_000  


def not_found(what: str) -> AppError:
    return AppError(f"{what} не найден", 404, "not_found")


def get_course(session: Session, course_id: int) -> Course:
    course = session.get(Course, course_id)
    if course is None:
        raise not_found("Курс")
    return course


def touch_course(session: Session, course_id: int) -> None:
    """Время изменения курса."""
    session.execute(update(Course).where(Course.id == course_id).values(title=Course.title))


def get_section(session: Session, section_id: int) -> Section:
    section = session.get(Section, section_id)
    if section is None:
        raise not_found("Раздел")
    return section


# чтение

def section_view(
    section: Section, version: SectionVersion | None, versions_count: int, sources: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "id": section.id,
        "position": section.position,
        "title": section.title,
        "status": section.status.value,
        "version_id": version.id if version else None,
        "version_no": version.version_no if version else None,
        "author": version.author.value if version else None,
        "versions_count": versions_count,
        "check": version.check_result if version else None,
        "model": version.model if version else None,
        "updated_at": section.updated_at.isoformat(),
        "content": version.content if version else C.empty_content(section.title),
        "sources": sources or [],  
    }


# источники разделов

def section_sources(session: Session, version_ids: list[int]) -> dict[int, list[dict[str, str]]]:
    """Источники версий разделов."""
    if not version_ids:
        return {}
    versions = session.execute(
        select(SectionVersion.id, SectionVersion.content, Section.course_id)
        .join(Section, Section.id == SectionVersion.section_id)
        .where(SectionVersion.id.in_(version_ids))
    ).all()

    allowed_by_course: dict[int, set[int]] = {}
    wanted_by_version: dict[int, list[int]] = {}
    chunk_ids: set[int] = set()
    for version_id, content, course_id in versions:
        if course_id not in allowed_by_course:
            allowed_by_course[course_id] = course_chunk_ids(session, course_id)
        allowed = allowed_by_course[course_id]
        wanted: list[int] = []
        for item in (content or {}).get("source_chunk_ids") or []:
            try:
                chunk_id = int(item)
            except (TypeError, ValueError):
                continue
            if chunk_id in allowed and chunk_id not in wanted:
                wanted.append(chunk_id)
        wanted_by_version[version_id] = wanted
        chunk_ids.update(wanted)

    if not chunk_ids:
        return {}

    rows = session.execute(
        select(Chunk.id, Document.id, Document.file_name, Chunk.page_from, Chunk.page_to, Chunk.position)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.id.in_(chunk_ids))
        .order_by(Document.id, Chunk.position)
    ).all()
    by_chunk = {row[0]: row for row in rows}

    grouped: dict[int, dict[str, list[tuple[int | None, int | None]]]] = {}
    for version_id, wanted in wanted_by_version.items():
        ordered = sorted(
            (by_chunk[chunk_id] for chunk_id in wanted if chunk_id in by_chunk),
            key=lambda row: (row[1], row[5]),
        )
        for _chunk_id, _doc_id, name, page_from, page_to, _position in ordered:
            grouped.setdefault(version_id, {}).setdefault(name, []).append((page_from, page_to))
    return {
        v: [{"file": name, "pages": pages_text(ranges)} for name, ranges in files.items()]
        for v, files in grouped.items()
    }


# документы курса

def course_document_ids(session: Session, course_id: int) -> list[int]:
    """Номера документов курса в порядке их добавления."""
    return list(session.scalars(
        select(course_document.c.document_id).where(course_document.c.course_id == course_id)
        .order_by(course_document.c.position)
    ))


def link_documents(
    session: Session,
    course_id: int,
    document_ids: list[int],
    chunk_set_ids: dict[int, int] | None = None,
) -> None:
    chunk_set_ids = chunk_set_ids or {}
    session.execute(
        course_document.insert(),
        [
            {
                "course_id": course_id,
                "document_id": d,
                "position": i,
                "chunk_set_id": chunk_set_ids.get(d),
            }
            for i, d in enumerate(document_ids)
        ],
    )


def courses_with_documents(session: Session, document_ids: list[int]) -> list[Course]:
    """Курсы из этого набора документов."""
    wanted = set(document_ids)
    rows = session.execute(
        select(course_document.c.course_id, course_document.c.document_id).where(
            course_document.c.course_id.in_(
                select(course_document.c.course_id).where(course_document.c.document_id.in_(wanted))
            )
        )
    ).all()
    sets: dict[int, set[int]] = {}
    for course_id, document_id in rows:
        sets.setdefault(course_id, set()).add(document_id)
    ids = [c for c, docs in sets.items() if docs == wanted]
    return list(session.scalars(select(Course).where(Course.id.in_(ids)))) if ids else []


def delete_courses_only_of(session: Session, document_id: int) -> int:
    """Удаление курсов из одного документа."""
    single = select(course_document.c.course_id).group_by(course_document.c.course_id).having(func.count() == 1)
    mine = select(course_document.c.course_id).where(
        course_document.c.document_id == document_id, course_document.c.course_id.in_(single)
    )
    courses = list(session.scalars(select(Course).where(Course.id.in_(mine))))
    for course in courses:
        delete_course_with_sets(session, course)
    return len(courses)


def course_linked_set_ids(session: Session, course_id: int) -> list[int]:
    return [
        set_id
        for set_id in session.scalars(
            select(course_document.c.chunk_set_id).where(
                course_document.c.course_id == course_id,
                course_document.c.chunk_set_id.is_not(None),
            )
        )
    ]


def delete_course_with_sets(session: Session, course: Course) -> None:
    """Удаление курса и неиспользуемых наборов фрагментов."""
    set_ids = course_linked_set_ids(session, course.id)
    session.delete(course)
    session.flush()
    delete_unused_sets_of_courses(session, set_ids)


def course_view(session: Session, course: Course) -> dict[str, Any]:
    sections = session.scalars(
        select(Section).where(Section.course_id == course.id).order_by(Section.position)
    ).all()
    ids = [s.id for s in sections]
    versions = {}
    counts: dict[int, int] = {}
    if ids:
        current_ids = [s.current_version_id for s in sections if s.current_version_id]
        if current_ids:
            versions = {v.id: v for v in session.scalars(select(SectionVersion).where(SectionVersion.id.in_(current_ids)))}
        counts = dict(
            session.execute(
                select(SectionVersion.section_id, func.count()).where(SectionVersion.section_id.in_(ids)).group_by(SectionVersion.section_id)
            ).all()
        )
    sources = section_sources(session, [v.id for v in versions.values()])
    conflicts_count = sum(len((v.content or {}).get("conflicts") or []) for v in versions.values())
    documents = session.execute(
        select(Document.id, Document.file_name)
        .join(course_document, course_document.c.document_id == Document.id)
        .where(course_document.c.course_id == course.id)
        .order_by(course_document.c.position)
    ).all()
    return {
        "id": course.id,
        "title": course.title,
        "description": course.description or "",
        "goals": list(course.goals or []),
        "status": course.status.value,
        "error_message": course.error_message,
        "documents": [{"id": d_id, "file_name": name} for d_id, name in documents],
        "conflicts_count": conflicts_count,
        "created_at": course.created_at.isoformat(),
        "updated_at": course.updated_at.isoformat(),
        "sections": [
            section_view(
                s, versions.get(s.current_version_id), counts.get(s.id, 0), sources.get(s.current_version_id)
            )
            for s in sections
        ],
    }


def list_courses(session: Session) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Course, func.count(Section.id))
        .outerjoin(Section, Section.course_id == Course.id)
        .group_by(Course.id)
        .order_by(Course.id.desc())
    ).all()
    docs: dict[int, list[tuple[int, str]]] = {}
    for course_id, document_id, name in session.execute(
        select(course_document.c.course_id, Document.id, Document.file_name)
        .join(Document, Document.id == course_document.c.document_id)
        .order_by(course_document.c.course_id, course_document.c.position)
    ):
        docs.setdefault(course_id, []).append((document_id, name))
    return [
        {
            "id": c.id,
            "title": c.title,
            "description": c.description or "",
            "status": c.status.value,
            "document_ids": [d for d, _ in docs.get(c.id, [])],
            "document_names": [n for _, n in docs.get(c.id, [])],
            "sections_count": count,
            "updated_at": c.updated_at.isoformat(),
        }
        for c, count in rows
    ]


# версии

def add_version(
    session: Session,
    section: Section,
    content: dict[str, Any],
    author: Author,
    *,
    model: str | None = None,
    prompt_name: str | None = None,
    user_hint: str | None = None,
    check_result: dict[str, Any] | None = None,
) -> SectionVersion:
    """Новая версия раздела."""
    content = C.SectionContentIn.model_validate(content).model_dump()  
    last = session.scalar(select(func.max(SectionVersion.version_no)).where(SectionVersion.section_id == section.id)) or 0
    version = SectionVersion(
        section_id=section.id, version_no=last + 1, content=content, author=author,
        model=model, prompt_name=prompt_name, user_hint=user_hint, check_result=check_result,
    )
    session.add(version)
    session.flush()

    section.current_version_id = version.id
    section.title = content["title"]
    section.status = SectionStatus.READY
    session.flush()
    touch_course(session, section.course_id)
    return version


def current_content(session: Session, section: Section) -> dict[str, Any]:
    if section.current_version_id:
        version = session.get(SectionVersion, section.current_version_id)
        if version:
            return dict(version.content)
    return C.empty_content(section.title)


def edit_section(session: Session, section_id: int, patch: C.ContentPatch) -> Section:
    section = get_section(session, section_id)
    current = current_content(session, section)
    try:
        new = C.merge_content(current, patch)
    except ValueError as exc:
        raise AppError(f"Некорректное содержимое раздела: {exc}", 422, "invalid_section") from exc
    if section.current_version_id and C.content_equal(current, new):
        return section  
    add_version(session, section, new, Author.USER)
    session.commit()
    return section


def list_versions(session: Session, section_id: int) -> list[dict[str, Any]]:
    section = get_section(session, section_id)
    versions = session.scalars(
        select(SectionVersion).where(SectionVersion.section_id == section_id).order_by(SectionVersion.version_no.desc())
    ).all()
    return [
        {
            "id": v.id,
            "version_no": v.version_no,
            "author": v.author.value,
            "model": v.model,
            "user_hint": v.user_hint,
            "check_result": v.check_result,
            "created_at": v.created_at.isoformat(),
            "is_current": v.id == section.current_version_id,
            "content": v.content,
        }
        for v in versions
    ]


def restore_version(session: Session, section_id: int, version_id: int) -> Section:
    """Возврат к прошлой версии."""
    section = get_section(session, section_id)
    old = session.get(SectionVersion, version_id)
    if old is None or old.section_id != section.id:
        raise not_found("Версия")
    add_version(session, section, dict(old.content), Author.USER, prompt_name=f"restore:v{old.version_no}")
    session.commit()
    return section


# структура

def renumber(session: Session, course_id: int, ordered_ids: list[int]) -> None:
    """Позиции разделов."""
    session.execute(update(Section).where(Section.course_id == course_id).values(position=Section.position + OFFSET))
    for position, section_id in enumerate(ordered_ids):
        session.execute(update(Section).where(Section.id == section_id).values(position=position))
    session.expire_all()


def reorder_sections(session: Session, course_id: int, section_ids: list[int]) -> None:
    get_course(session, course_id)
    existing = list(session.scalars(select(Section.id).where(Section.course_id == course_id)))
    try:
        C.check_permutation(section_ids, existing)
    except ValueError as exc:
        raise AppError(str(exc), 422, "invalid_order") from exc
    renumber(session, course_id, section_ids)
    touch_course(session, course_id)
    session.commit()


def add_section(session: Session, course_id: int, title: str) -> Section:
    get_course(session, course_id)
    max_pos = session.scalar(select(func.max(Section.position)).where(Section.course_id == course_id))
    position = (max_pos if max_pos is not None else -1) + 1
    section = Section(course_id=course_id, position=position, title=title, status=SectionStatus.READY)
    session.add(section)
    session.flush()
    add_version(session, section, C.empty_content(title), Author.USER)
    session.commit()
    return section


def delete_section(session: Session, section_id: int) -> None:
    section = get_section(session, section_id)
    course_id = section.course_id
    count = session.scalar(select(func.count()).select_from(Section).where(Section.course_id == course_id))
    if count <= 1:
        raise AppError("Нельзя удалить единственный раздел курса", 409, "last_section")
    session.delete(section)
    session.flush()
    rest = list(session.scalars(select(Section.id).where(Section.course_id == course_id).order_by(Section.position)))
    renumber(session, course_id, rest)
    touch_course(session, course_id)
    session.commit()


def edit_course(session: Session, course_id: int, title: str | None, description: str | None, goals: list[str] | None) -> Course:
    course = get_course(session, course_id)
    if title is not None:
        course.title = title.strip()
    if description is not None:
        course.description = description.strip()
    if goals is not None:
        course.goals = [g.strip() for g in goals if g and g.strip()]
    session.commit()
    return course


# создание курса

def create_course(
    session: Session,
    document_ids: list[int],
    title: str,
    description: str,
    goals: list[str],
    sections: list[tuple[str, dict[str, Any]]],
    *,
    author: Author = Author.AI,
    model: str | None = None,
    prompt_name: str | None = None,
) -> Course:
    """Сохранение курса."""
    course = Course(title=title, description=description, goals=goals, status=CourseStatus.READY)
    session.add(course)
    session.flush()
    link_documents(session, course.id, document_ids)
    for position, (section_title, content) in enumerate(sections):
        section = Section(course_id=course.id, position=position, title=section_title, status=SectionStatus.READY)
        session.add(section)
        session.flush()
        add_version(session, section, content, author, model=model, prompt_name=prompt_name)
    session.commit()
    return course
