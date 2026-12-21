from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.courses import content as C
from app.courses import generation, service, topic_section
from app.db import get_db

router = APIRouter(tags=["courses"])


class CoursePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1)
    description: str | None = None
    goals: list[str] | None = None


class OrderIn(BaseModel):
    section_ids: list[int]


class NewSection(BaseModel):
    title: str = Field(min_length=1)


class GenerateIn(BaseModel):
    document_ids: list[int] | None = Field(
        default=None, min_length=1,
        description="Документы курса. Не указаны - берутся все обработанные документы",
    )
    replace: bool = False
    allow_duplicate: bool = False
    chunk_set_ids: list[int] | None = Field(
        default=None,
        description="Наборы фрагментов выбранных документов, созданные на шаге метода",
    )


class RegenerateIn(BaseModel):
    hint: str = Field(default="", max_length=2000)


class TopicSearchIn(BaseModel):
    topic: str = Field(min_length=1, max_length=500)
    document_ids: list[int] | None = Field(
        default=None,
        description="Подмножество документов курса; не указаны — все документы курса",
    )


class TopicGenerateIn(BaseModel):
    topic: str = Field(min_length=1, max_length=500)
    chunk_ids: list[int] = Field(min_length=1)
    after_section_id: int | None = Field(
        default=None,
        description="Вставить после этого раздела; не указан — в конец курса",
    )


# курсы

@router.get("/courses")
def list_courses(session: Session = Depends(get_db)) -> list[dict]:
    return service.list_courses(session)


@router.get("/courses/{course_id}")
def get_course(course_id: int, session: Session = Depends(get_db)) -> dict:
    return service.course_view(session, service.get_course(session, course_id))


@router.patch("/courses/{course_id}")
def edit_course(course_id: int, body: CoursePatch, session: Session = Depends(get_db)) -> dict:
    course = service.edit_course(session, course_id, body.title, body.description, body.goals)
    return service.course_view(session, course)


@router.delete("/courses/{course_id}", status_code=204)
def delete_course(course_id: int, session: Session = Depends(get_db)) -> None:
    service.delete_course_with_sets(session, service.get_course(session, course_id))
    session.commit()


@router.put("/courses/{course_id}/order")
def reorder(course_id: int, body: OrderIn, session: Session = Depends(get_db)) -> dict:
    service.reorder_sections(session, course_id, body.section_ids)
    return service.course_view(session, service.get_course(session, course_id))


@router.post("/courses/{course_id}/sections", status_code=201)
def add_section(course_id: int, body: NewSection, session: Session = Depends(get_db)) -> dict:
    service.add_section(session, course_id, body.title.strip())
    return service.course_view(session, service.get_course(session, course_id))


@router.post("/courses/{course_id}/sections/search-by-topic")
def search_sections_by_topic(
    course_id: int, body: TopicSearchIn, session: Session = Depends(get_db),
) -> dict:
    """Найти фрагменты документов курса по теме"""
    hits = topic_section.search_chunks_by_topic(
        session, course_id, body.topic, body.document_ids,
    )
    session.commit()  
    return {"topic": body.topic.strip(), "hits": hits}


@router.post("/courses/{course_id}/sections/generate-by-topic", status_code=202)
def generate_section_by_topic(
    course_id: int,
    body: TopicGenerateIn,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> dict:
    """Создать раздел по теме из выбранных фрагментов"""
    section = topic_section.start_topic_section(
        session,
        course_id,
        body.topic,
        body.chunk_ids,
        body.after_section_id,
    )
    background.add_task(
        topic_section.run_topic_section_generation,
        section.id,
        list(dict.fromkeys(body.chunk_ids)),
        body.topic.strip(),
    )
    return _section(session, section.id)


@router.get("/courses/{course_id}/export.md")
def export_course(course_id: int, session: Session = Depends(get_db)) -> Response:
    course = service.course_view(session, service.get_course(session, course_id))
    filename = quote(f"{course['title']}.md")
    return Response(
        C.export_markdown(course),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


# создание курса через LLM

@router.post("/courses/generate", status_code=202)
def generate_course_from_documents(
    body: GenerateIn, background: BackgroundTasks, session: Session = Depends(get_db),
) -> dict:
    """Создать курс из указанных документов."""
    course = generation.start_course_generation(
        session,
        body.document_ids,
        replace=body.replace,
        allow_duplicate=body.allow_duplicate,
        chunk_set_ids=body.chunk_set_ids,
    )
    background.add_task(generation.run_course_generation, course.id)
    return service.course_view(session, course)


@router.post("/documents/{document_id}/course/generate", status_code=202)
def generate_course(
    document_id: int,
    background: BackgroundTasks,
    replace: bool = Query(False, description="Заменить уже созданный курс с этим набором"),
    allow_duplicate: bool = Query(False, description="Создать ещё один курс с тем же набором"),
    session: Session = Depends(get_db),
) -> dict:
    """Курс из одного документа (то же, что POST /courses/generate с одним документом)."""
    course = generation.start_course_generation(
        session,
        [document_id],
        replace=replace,
        allow_duplicate=allow_duplicate,
    )
    background.add_task(generation.run_course_generation, course.id)
    return service.course_view(session, course)


# разделы

class SectionPatch(C.ContentPatch):
    pass


@router.patch("/sections/{section_id}")
def edit_section(section_id: int, body: SectionPatch, session: Session = Depends(get_db)) -> dict:
    section = service.edit_section(session, section_id, body)
    return _section(session, section.id)


@router.delete("/sections/{section_id}", status_code=204)
def delete_section(section_id: int, session: Session = Depends(get_db)) -> None:
    service.delete_section(session, section_id)


@router.get("/sections/{section_id}/versions")
def versions(section_id: int, session: Session = Depends(get_db)) -> list[dict]:
    return service.list_versions(session, section_id)


@router.post("/sections/{section_id}/versions/{version_id}/restore")
def restore(section_id: int, version_id: int, session: Session = Depends(get_db)) -> dict:
    service.restore_version(session, section_id, version_id)
    return _section(session, section_id)


@router.post("/sections/{section_id}/regenerate")
def regenerate(section_id: int, body: RegenerateIn, session: Session = Depends(get_db)) -> dict:
    """Заново написать выбранный раздел через LLM. Остальной курс не меняется."""
    generation.regenerate_section(session, section_id, body.hint)
    return _section(session, section_id)


def _section(session: Session, section_id: int) -> dict:
    section = service.get_section(session, section_id)
    session.refresh(section)
    course = service.course_view(session, service.get_course(session, section.course_id))
    return next(s for s in course["sections"] if s["id"] == section_id)
