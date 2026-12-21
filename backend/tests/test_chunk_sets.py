"""Наборы фрагментов: отдельные наборы для разных созданий курса."""

import pytest
from sqlalchemy import select, text

from app.config import settings
from app.courses import generation, service
from app.db import SessionLocal
from app.errors import AppError
from app.files.chunk_sets import course_chunks
from app.models import (
    Chunk,
    ChunkSet,
    Course,
    CourseStatus,
    Document,
    DocumentStatus,
    FileType,
    course_document,
)


def _db_ready() -> bool:
    try:
        with SessionLocal() as s:
            s.execute(text("select 1 from chunk_set limit 1"))
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_ready(), reason="нет доступной базы данных с миграциями")


@pytest.fixture(autouse=True)
def _fast_embeddings(monkeypatch):
    def fake(texts):
        return [[0.1] * settings.embedding_dims for _ in texts]

    monkeypatch.setattr("app.files.chunk_sets.embed_texts", fake)
    monkeypatch.setattr("app.files.chunks_edit.embed_texts", fake)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")


@pytest.fixture
def document_id():
    text_value = "\n\n".join(
        [
            "# Введение",
            "Текст введения про пределы.",
            "# Первый раздел",
            "Текст первого раздела.",
            "# Второй раздел",
            "Текст второго раздела.",
        ]
    )
    with SessionLocal() as s:
        doc = Document(
            file_name="chunk-sets.txt",
            file_type=FileType.TXT,
            file_size=len(text_value),
            file_path="none",
            status=DocumentStatus.PROCESSED,
            check_enabled=False,
            extracted_text=text_value,
        )
        s.add(doc)
        s.flush()
        baseline = ChunkSet(document_id=doc.id, method="baseline")
        s.add(baseline)
        s.flush()
        s.add(Chunk(document_id=doc.id, chunk_set_id=baseline.id, position=0, text=text_value))
        s.commit()
        doc_id = doc.id
    yield doc_id
    with SessionLocal() as s:
        course_ids = list(
            s.scalars(select(course_document.c.course_id).where(course_document.c.document_id == doc_id))
        )
        for course_id in course_ids:
            course = service.get_course(s, course_id)
            service.delete_course_with_sets(s, course)
        doc = s.get(Document, doc_id)
        if doc is not None:
            s.delete(doc)
        s.commit()


def _create_sets(client, document_id, method):
    response = client.post(
        "/api/documents/chunk-sets",
        json={"document_ids": [document_id], "method": method},
    )
    assert response.status_code == 201, response.text
    return response.json()["sets"][0]["chunk_set_id"]


def _chunks(client, set_id):
    response = client.get(f"/api/documents/chunk-sets/{set_id}/chunks")
    assert response.status_code == 200, response.text
    return response.json()


def test_different_methods_create_separate_sets(client, document_id):
    baseline = _create_sets(client, document_id, "baseline")
    structured = _create_sets(client, document_id, "document_based")
    assert baseline != structured
    headings = [c["heading"] for c in _chunks(client, structured)]
    assert headings == ["Введение", "Первый раздел", "Второй раздел"]
    assert client.get(f"/api/documents/{document_id}/chunks").json()[0]["heading"] is None


def test_same_method_creates_separate_sets_and_edits_stay_separate(client, document_id):
    first = _create_sets(client, document_id, "document_based")
    second = _create_sets(client, document_id, "document_based")
    assert first != second

    chunk = _chunks(client, second)[0]
    response = client.patch(
        f"/api/documents/chunk-sets/{second}/chunks/{chunk['id']}",
        json={"text": "Изменённый текст второго набора"},
    )
    assert response.status_code == 200, response.text

    assert _chunks(client, second)[0]["text"] == "Изменённый текст второго набора"
    assert _chunks(client, first)[0]["text"] != "Изменённый текст второго набора"

    foreign = _chunks(client, first)[0]
    response = client.patch(
        f"/api/documents/chunk-sets/{second}/chunks/{foreign['id']}",
        json={"text": "Чужой фрагмент"},
    )
    assert response.status_code == 404


def test_courses_use_their_own_sets(client, document_id):
    first_set = _create_sets(client, document_id, "baseline")
    second_set = _create_sets(client, document_id, "document_based")

    with SessionLocal() as s:
        first = generation.start_course_generation(s, [document_id], chunk_set_ids=[first_set])
        first_id = first.id
    with SessionLocal() as s:
        first_course = s.get(Course, first_id)
        first_course.status = CourseStatus.READY
        s.commit()
    with SessionLocal() as s:
        second = generation.start_course_generation(
            s, [document_id], allow_duplicate=True, chunk_set_ids=[second_set]
        )
        second_id = second.id

    with SessionLocal() as s:
        links = dict(
            s.execute(
                select(course_document.c.course_id, course_document.c.chunk_set_id).where(
                    course_document.c.course_id.in_([first_id, second_id])
                )
            ).all()
        )
        assert links == {first_id: first_set, second_id: second_set}
        first_chunks = {c.id for c in course_chunks(s, first_id)}
        second_chunks = {c.id for c in course_chunks(s, second_id)}
        assert first_chunks == {c["id"] for c in _chunks(client, first_set)}
        assert second_chunks == {c["id"] for c in _chunks(client, second_set)}
        assert not first_chunks & second_chunks

    response = client.patch(
        f"/api/documents/chunk-sets/{first_set}/chunks/{_chunks(client, first_set)[0]['id']}",
        json={"text": "Правка набора курса"},
    )
    assert response.status_code == 409

    with SessionLocal() as s:
        s.get(Course, second_id).status = CourseStatus.READY
        s.commit()

    with SessionLocal() as s:
        with pytest.raises(AppError) as exc:
            generation.start_course_generation(
                s, [document_id], allow_duplicate=True, chunk_set_ids=[first_set]
            )
        assert exc.value.code == "chunk_set_in_use"


def test_deleting_course_removes_its_sets(client, document_id):
    set_id = _create_sets(client, document_id, "document_based")
    other_set = _create_sets(client, document_id, "baseline")
    with SessionLocal() as s:
        course = generation.start_course_generation(s, [document_id], chunk_set_ids=[set_id])
        course_id = course.id

    response = client.delete(f"/api/courses/{course_id}")
    assert response.status_code == 204
    with SessionLocal() as s:
        assert s.get(ChunkSet, set_id) is None
        assert s.get(ChunkSet, other_set) is not None


def test_unknown_method_is_rejected(client, document_id):
    response = client.post(
        "/api/documents/chunk-sets",
        json={"document_ids": [document_id], "method": "unknown"},
    )
    assert response.status_code == 422
    assert "Неизвестный метод" in response.text
