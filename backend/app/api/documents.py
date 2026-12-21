import logging
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.courses import service
from app.db import get_db
from app.errors import AppError
from app.files import save_upload
from app.files.chunking import count_words
from app.files.chunk_sets import (
    create_chunk_sets,
    document_chunk_filter,
    get_chunk_set,
    set_is_used_by_course,
)
from app.files.chunks_edit import (
    KEEP_HEADING,
    create_chunk,
    delete_chunk,
    merge_chunks,
    refresh_chunk_embeddings,
    split_chunk,
    update_chunk,
)
from app.files.storage import delete_file
from app.journal.processing_log import Stage, write_log
from app.models import Chunk, ChunkSet, Document, DocumentStatus, ProcessingLog, course_document
from app.processing import process_document

logger = logging.getLogger("app.documents")

router = APIRouter(tags=["documents"], prefix="/documents")


class DocumentOut(BaseModel):
    id: int
    file_name: str
    file_type: str | None
    file_size: int | None
    status: str
    error_message: str | None
    text_length: int
    chunks_count: int
    courses_count: int = 0
    created_at: str

    @classmethod
    def of(
        cls,
        doc: Document,
        chunks_count: int = 0,
        courses_count: int = 0,
    ) -> "DocumentOut":
        return cls(
            id=doc.id,
            file_name=doc.file_name,
            file_type=doc.file_type.value if doc.file_type else None,
            file_size=doc.file_size,
            status=doc.status.value,
            error_message=doc.error_message,
            text_length=len(doc.extracted_text or ""),
            chunks_count=chunks_count,
            courses_count=courses_count,
            created_at=doc.created_at.isoformat(),
        )


class DocumentTextOut(BaseModel):
    id: int
    text: str
    text_length: int


class ChunkOut(BaseModel):
    id: int
    position: int
    heading: str | None
    page_from: int | None
    page_to: int | None
    words: int
    text: str


class ChunkCreate(BaseModel):
    text: str
    heading: str | None = None
    position: int | None = Field(None, ge=0)


class ChunkUpdate(BaseModel):
    text: str | None = None
    heading: str | None = None


class ChunkMergeIn(BaseModel):
    chunk_ids: list[int] = Field(..., min_length=2)


class ChunkSplitPart(BaseModel):
    text: str
    heading: str | None = None


class ChunkSplitIn(BaseModel):
    parts: list[ChunkSplitPart] = Field(..., min_length=2)


class ChunkSetCreateIn(BaseModel):
    document_ids: list[int] = Field(..., min_length=1)
    method: str


class LogOut(BaseModel):
    id: int
    stage: str
    level: str
    message: str
    duration_ms: int | None
    created_at: str


def get_document_or_404(doc_id: int, session: Session) -> Document:
    doc = session.get(Document, doc_id)
    if doc is None:
        raise HTTPException(404, "Документ не найден")
    return doc


def chunks_count_of(session: Session, doc_id: int) -> int:
    return session.scalar(
        select(func.count()).select_from(Chunk).where(document_chunk_filter(session, doc_id))
    ) or 0


def courses_count_of(session: Session, doc_id: int) -> int:
    return session.scalar(
        select(func.count())
        .select_from(course_document)
        .where(course_document.c.document_id == doc_id)
    ) or 0


def chunk_out(c: Chunk) -> ChunkOut:
    return ChunkOut(
        id=c.id,
        position=c.position,
        heading=c.heading,
        page_from=c.page_from,
        page_to=c.page_to,
        words=count_words(c.text),
        text=c.text,
    )


# Загрузка: сохраняем файл. Текст извлекается по кнопке «Обработать».

@router.post("", response_model=DocumentOut, status_code=201)
def upload_document(
    file: UploadFile = File(..., description="PDF, DOCX или TXT"),
    check_enabled: bool = Query(True, description="Проверять курс на соответствие документу"),
    session: Session = Depends(get_db),
) -> DocumentOut:
    saved = save_upload(file)

    # Запись в БД
    try:
        doc = Document(
            file_name=Path(file.filename or "без имени").name,
            file_type=saved.file_type,
            file_size=saved.size,
            file_path=str(saved.path),
            status=DocumentStatus.UPLOADED,
            check_enabled=check_enabled,
        )
        session.add(doc)
        session.commit()
    except Exception:
        session.rollback()
        delete_file(saved.path)
        raise

    doc_id = doc.id
    write_log(doc_id, Stage.UPLOAD, f"Файл загружен: {doc.file_name} ({saved.size} байт)")
    return DocumentOut.of(doc)


# Обработка по кнопке

@router.post("/{doc_id}/process", response_model=DocumentOut, status_code=202)
def start_processing(
    doc_id: int,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> DocumentOut:
    doc = get_document_or_404(doc_id, session)
    if doc.status == DocumentStatus.PROCESSING:
        raise AppError("Документ уже обрабатывается", 409, "already_processing")
    if not doc.file_path or not Path(doc.file_path).is_file():
        raise AppError(
            "Файл документа не найден на сервере. Удалите документ и загрузите его заново",
            410, "file_missing",
        )

    doc.status = DocumentStatus.PROCESSING
    doc.error_message = None
    session.commit()
    write_log(doc_id, Stage.UPLOAD, "Обработка запущена пользователем")
    background.add_task(process_document, doc_id)
    return DocumentOut.of(
        doc,
        chunks_count_of(session, doc_id),
        courses_count_of(session, doc_id),
    )


# Чтение

@router.get("", response_model=list[DocumentOut])
def list_documents(
    limit: int = Query(200, ge=1, le=200),
    session: Session = Depends(get_db),
) -> list[DocumentOut]:
    docs = session.scalars(select(Document).order_by(Document.id.desc()).limit(limit)).all()
    doc_ids = [d.id for d in docs]
    chunk_counts: dict[int, int] = {}
    course_counts: dict[int, int] = {}
    if doc_ids:
        chunk_counts = {doc_id: chunks_count_of(session, doc_id) for doc_id in doc_ids}
        course_counts = dict(
            session.execute(
                select(course_document.c.document_id, func.count())
                .where(course_document.c.document_id.in_(doc_ids))
                .group_by(course_document.c.document_id)
            ).all()
        )
    return [
        DocumentOut.of(doc, chunk_counts.get(doc.id, 0), course_counts.get(doc.id, 0))
        for doc in docs
    ]


@router.get("/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: int, session: Session = Depends(get_db)) -> DocumentOut:
    doc = get_document_or_404(doc_id, session)
    return DocumentOut.of(
        doc,
        chunks_count_of(session, doc_id),
        courses_count_of(session, doc_id),
    )


@router.get("/{doc_id}/text", response_model=DocumentTextOut)
def get_document_text(doc_id: int, session: Session = Depends(get_db)) -> DocumentTextOut:
    doc = get_document_or_404(doc_id, session)
    text = doc.extracted_text or ""
    if not text:
        raise HTTPException(404, "Текст ещё не извлечён: нажмите «Обработать»")
    return DocumentTextOut(id=doc.id, text=text, text_length=len(text))


# Наборы фрагментов для создания курса

@router.post("/chunk-sets", status_code=201)
def create_document_chunk_sets(body: ChunkSetCreateIn, session: Session = Depends(get_db)) -> dict:
    """Создать новый набор фрагментов выбранного метода для каждого документа."""
    sets = create_chunk_sets(session, body.document_ids, body.method)
    return {"method": body.method, "sets": sets}


def _editable_set(session: Session, chunk_set_id: int) -> ChunkSet:
    chunk_set = get_chunk_set(session, chunk_set_id)
    if set_is_used_by_course(session, chunk_set_id):
        raise AppError(
            "Этот набор фрагментов уже используется курсом. Его нельзя изменить при создании другого курса",
            409,
            "chunk_set_in_use",
        )
    return chunk_set


@router.get("/chunk-sets/{chunk_set_id}")
def get_chunk_set_info(chunk_set_id: int, session: Session = Depends(get_db)) -> dict:
    chunk_set = get_chunk_set(session, chunk_set_id)
    chunks = session.scalars(
        select(Chunk).where(Chunk.chunk_set_id == chunk_set.id).order_by(Chunk.position)
    ).all()
    return {
        "id": chunk_set.id,
        "document_id": chunk_set.document_id,
        "method": chunk_set.method,
        "used_by_course": set_is_used_by_course(session, chunk_set.id),
        "chunks": [chunk_out(c).model_dump() for c in chunks],
    }


@router.get("/chunk-sets/{chunk_set_id}/chunks", response_model=list[ChunkOut])
def get_chunk_set_chunks(chunk_set_id: int, session: Session = Depends(get_db)) -> list[ChunkOut]:
    chunk_set = get_chunk_set(session, chunk_set_id)
    chunks = session.scalars(
        select(Chunk).where(Chunk.chunk_set_id == chunk_set.id).order_by(Chunk.position)
    ).all()
    return [chunk_out(c) for c in chunks]


@router.post("/chunk-sets/{chunk_set_id}/chunks", response_model=ChunkOut, status_code=201)
def create_chunk_set_chunk(
    chunk_set_id: int,
    body: ChunkCreate,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> ChunkOut:
    chunk_set = _editable_set(session, chunk_set_id)
    doc = get_document_or_404(chunk_set.document_id, session)
    chunk = create_chunk(
        session, doc, body.text, heading=body.heading, position=body.position, chunk_set_id=chunk_set.id
    )
    session.commit()
    background.add_task(refresh_chunk_embeddings, [chunk.id])
    write_log(doc.id, Stage.CHUNK_EDIT, f"Набор {chunk_set.id}: создан фрагмент #{chunk.position + 1} (id={chunk.id})")
    return chunk_out(chunk)


@router.post("/chunk-sets/{chunk_set_id}/chunks/merge", response_model=ChunkOut)
def merge_chunk_set_chunks(
    chunk_set_id: int,
    body: ChunkMergeIn,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> ChunkOut:
    chunk_set = _editable_set(session, chunk_set_id)
    doc = get_document_or_404(chunk_set.document_id, session)
    chunk = merge_chunks(session, doc, body.chunk_ids, chunk_set_id=chunk_set.id)
    session.commit()
    background.add_task(refresh_chunk_embeddings, [chunk.id])
    write_log(doc.id, Stage.CHUNK_EDIT, f"Набор {chunk_set.id}: объединены фрагменты {body.chunk_ids}")
    return chunk_out(chunk)


@router.post("/chunk-sets/{chunk_set_id}/chunks/{chunk_id}/split", response_model=list[ChunkOut])
def split_chunk_set_chunk(
    chunk_set_id: int,
    chunk_id: int,
    body: ChunkSplitIn,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> list[ChunkOut]:
    chunk_set = _editable_set(session, chunk_set_id)
    doc = get_document_or_404(chunk_set.document_id, session)
    parts: list[tuple] = []
    for part in body.parts:
        heading = part.heading if "heading" in part.model_fields_set else KEEP_HEADING
        parts.append((part.text, heading))
    created = split_chunk(session, doc, chunk_id, parts, chunk_set_id=chunk_set.id)
    session.commit()
    background.add_task(refresh_chunk_embeddings, [c.id for c in created])
    write_log(doc.id, Stage.CHUNK_EDIT, f"Набор {chunk_set.id}: фрагмент id={chunk_id} разделён на {len(created)} частей")
    return [chunk_out(c) for c in created]


@router.patch("/chunk-sets/{chunk_set_id}/chunks/{chunk_id}", response_model=ChunkOut)
def update_chunk_set_chunk(
    chunk_set_id: int,
    chunk_id: int,
    body: ChunkUpdate,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> ChunkOut:
    chunk_set = _editable_set(session, chunk_set_id)
    doc = get_document_or_404(chunk_set.document_id, session)
    fields = body.model_fields_set
    kwargs: dict = {}
    if "text" in fields:
        kwargs["text"] = body.text
    if "heading" in fields:
        kwargs["heading"] = body.heading
    chunk = update_chunk(session, doc, chunk_id, chunk_set_id=chunk_set.id, **kwargs)
    session.commit()
    if "text" in fields:
        background.add_task(refresh_chunk_embeddings, [chunk.id])
    write_log(doc.id, Stage.CHUNK_EDIT, f"Набор {chunk_set.id}: изменён фрагмент id={chunk.id}")
    return chunk_out(chunk)


@router.delete("/chunk-sets/{chunk_set_id}/chunks/{chunk_id}", status_code=204)
def delete_chunk_set_chunk(
    chunk_set_id: int,
    chunk_id: int,
    session: Session = Depends(get_db),
) -> None:
    chunk_set = _editable_set(session, chunk_set_id)
    doc = get_document_or_404(chunk_set.document_id, session)
    delete_chunk(session, doc, chunk_id, chunk_set_id=chunk_set.id)
    session.commit()
    write_log(doc.id, Stage.CHUNK_EDIT, f"Набор {chunk_set.id}: удалён фрагмент id={chunk_id}")


@router.get("/{doc_id}/chunks", response_model=list[ChunkOut])
def get_document_chunks(doc_id: int, session: Session = Depends(get_db)) -> list[ChunkOut]:
    get_document_or_404(doc_id, session)
    chunks = session.scalars(
        select(Chunk).where(document_chunk_filter(session, doc_id)).order_by(Chunk.position)
    ).all()
    return [chunk_out(c) for c in chunks]


@router.post("/{doc_id}/chunks", response_model=ChunkOut, status_code=201)
def create_document_chunk(
    doc_id: int,
    body: ChunkCreate,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> ChunkOut:
    doc = get_document_or_404(doc_id, session)
    chunk = create_chunk(session, doc, body.text, heading=body.heading, position=body.position)
    session.commit()
    background.add_task(refresh_chunk_embeddings, [chunk.id])
    write_log(doc_id, Stage.CHUNK_EDIT, f"Создан фрагмент #{chunk.position + 1} (id={chunk.id})")
    return chunk_out(chunk)


@router.post("/{doc_id}/chunks/merge", response_model=ChunkOut)
def merge_document_chunks(
    doc_id: int,
    body: ChunkMergeIn,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> ChunkOut:
    doc = get_document_or_404(doc_id, session)
    chunk = merge_chunks(session, doc, body.chunk_ids)
    session.commit()
    background.add_task(refresh_chunk_embeddings, [chunk.id])
    write_log(
        doc_id,
        Stage.CHUNK_EDIT,
        f"Объединены фрагменты {body.chunk_ids} → id={chunk.id} (#{chunk.position + 1})",
    )
    return chunk_out(chunk)


@router.post("/{doc_id}/chunks/{chunk_id}/split", response_model=list[ChunkOut])
def split_document_chunk(
    doc_id: int,
    chunk_id: int,
    body: ChunkSplitIn,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> list[ChunkOut]:
    doc = get_document_or_404(doc_id, session)
    parts: list[tuple] = []
    for part in body.parts:
        heading = part.heading if "heading" in part.model_fields_set else KEEP_HEADING
        parts.append((part.text, heading))
    created = split_chunk(session, doc, chunk_id, parts)
    session.commit()
    background.add_task(refresh_chunk_embeddings, [c.id for c in created])
    write_log(
        doc_id,
        Stage.CHUNK_EDIT,
        f"Фрагмент id={chunk_id} разделён на {len(created)} частей",
    )
    return [chunk_out(c) for c in created]


@router.patch("/{doc_id}/chunks/{chunk_id}", response_model=ChunkOut)
def update_document_chunk(
    doc_id: int,
    chunk_id: int,
    body: ChunkUpdate,
    background: BackgroundTasks,
    session: Session = Depends(get_db),
) -> ChunkOut:
    doc = get_document_or_404(doc_id, session)
    fields = body.model_fields_set
    kwargs: dict = {}
    if "text" in fields:
        kwargs["text"] = body.text
    if "heading" in fields:
        kwargs["heading"] = body.heading
    chunk = update_chunk(session, doc, chunk_id, **kwargs)
    session.commit()
    if "text" in fields:
        background.add_task(refresh_chunk_embeddings, [chunk.id])
    write_log(doc_id, Stage.CHUNK_EDIT, f"Изменён фрагмент id={chunk.id} (#{chunk.position + 1})")
    return chunk_out(chunk)

@router.delete("/{doc_id}/chunks/{chunk_id}", status_code=204)
def delete_document_chunk(
    doc_id: int,
    chunk_id: int,
    session: Session = Depends(get_db),
) -> None:
    doc = get_document_or_404(doc_id, session)
    delete_chunk(session, doc, chunk_id)
    session.commit()
    write_log(doc_id, Stage.CHUNK_EDIT, f"Удалён фрагмент id={chunk_id}")


@router.get("/{doc_id}/log", response_model=list[LogOut])
def get_document_log(doc_id: int, session: Session = Depends(get_db)) -> list[LogOut]:
    get_document_or_404(doc_id, session)
    rows = session.scalars(
        select(ProcessingLog).where(ProcessingLog.document_id == doc_id).order_by(ProcessingLog.id)
    ).all()
    return [
        LogOut(
            id=r.id, stage=r.stage, level=r.level.value, message=r.message,
            duration_ms=r.duration_ms, created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]


# Удаление

@router.delete("/{doc_id}", status_code=204)
def delete_document(doc_id: int, session: Session = Depends(get_db)) -> None:
    doc = get_document_or_404(doc_id, session)
    if doc.status == DocumentStatus.PROCESSING:
        raise AppError("Документ обрабатывается: дождитесь окончания и удалите его снова", 409, "already_processing")
    path = doc.file_path
    service.delete_courses_only_of(session, doc_id) 
    session.delete(doc)
    session.commit()
    delete_file(path)
