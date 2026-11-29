from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.courses import content as C
from app.courses import generation, service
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


class RegenerateIn(BaseModel):
    hint: str = Field(default="", max_length=2000)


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
    session.delete(service.get_course(session, course_id))
    session.commit()


@router.put("/courses/{course_id}/order")
def reorder(course_id: int, body: OrderIn, session: Session = Depends(get_db)) -> dict:
    service.reorder_sections(session, course_id, body.section_ids)
    return service.course_view(session, service.get_course(session, course_id))


@router.post("/courses/{course_id}/sections", status_code=201)
def add_section(course_id: int, body: NewSection, session: Session = Depends(get_db)) -> dict:
    service.add_section(session, course_id, body.title.strip())
    return service.course_view(session, service.get_course(session, course_id))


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
    """Создать ОДИН курс из всех обработанных документов (или из указанных) через LLM: общий план и
    разделы. Работает в фоне, прогресс виден в статусах курса и разделов."""
    course = generation.start_course_generation(session, body.document_ids, body.replace)
    background.add_task(generation.run_course_generation, course.id)
    return service.course_view(session, course)


@router.post("/documents/{document_id}/course/generate", status_code=202)
def generate_course(
    document_id: int,
    background: BackgroundTasks,
    replace: bool = Query(False, description="Заменить уже созданный курс"),
    session: Session = Depends(get_db),
) -> dict:
    """Курс из одного документа (то же, что POST /courses/generate с одним документом)."""
    course = generation.start_course_generation(session, [document_id], replace)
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
