"""Режимы повторного создания курса: course_exists / replace / allow_duplicate."""

from __future__ import annotations

import pytest
from sqlalchemy import select, text

from app.config import settings
from app.courses import generation
from app.db import SessionLocal
from app.models import Course, CourseStatus, Document, DocumentStatus, FileType, course_document


def _db_ready() -> bool:
    try:
        with SessionLocal() as s:
            s.execute(text("select 1 from course limit 1"))
            s.execute(text("select 1 from document limit 1"))
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_ready(), reason="нет доступной базы данных с миграциями")


def _courses_for_doc(session, doc_id: int) -> list[Course]:
    ids = select(course_document.c.course_id).where(course_document.c.document_id == doc_id)
    return list(session.scalars(select(Course).where(Course.id.in_(ids))))


def _mark_ready(course_id: int) -> None:
    """Фон в тестах отключён — иначе курс вечно GENERATING и мешает проверкам режимов."""
    with SessionLocal() as s:
        course = s.get(Course, course_id)
        assert course is not None
        course.status = CourseStatus.READY
        s.commit()


@pytest.fixture
def processed_doc(client, monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(generation, "run_course_generation", lambda *_a, **_k: None)

    with SessionLocal() as s:
        doc = Document(
            file_name="gen-flags.txt",
            file_type=FileType.TXT,
            file_size=10,
            file_path="none",
            status=DocumentStatus.PROCESSED,
            check_enabled=False,
            extracted_text="текст для курса",
        )
        s.add(doc)
        s.commit()
        doc_id = doc.id

    yield doc_id

    with SessionLocal() as s:
        for course in _courses_for_doc(s, doc_id):
            s.delete(course)
        doc = s.get(Document, doc_id)
        if doc is not None:
            s.delete(doc)
        s.commit()


def _generate(client, doc_id: int, **flags):
    return client.post(
        "/api/courses/generate",
        json={"document_ids": [doc_id], **flags},
    )


def test_first_generate_ok(client, processed_doc):
    r = _generate(client, processed_doc)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "GENERATING"


def test_same_set_without_flags_is_conflict(client, processed_doc):
    first = _generate(client, processed_doc)
    assert first.status_code == 202
    _mark_ready(first.json()["id"])

    r = _generate(client, processed_doc)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "course_exists"


def test_replace_deletes_previous(client, processed_doc):
    first = _generate(client, processed_doc)
    assert first.status_code == 202
    first_id = first.json()["id"]
    _mark_ready(first_id)

    second = _generate(client, processed_doc, replace=True)
    assert second.status_code == 202, second.text
    second_id = second.json()["id"]
    assert second_id != first_id

    assert client.get(f"/api/courses/{first_id}").status_code == 404
    assert client.get(f"/api/courses/{second_id}").status_code == 200

    with SessionLocal() as s:
        assert len(_courses_for_doc(s, processed_doc)) == 1


def test_allow_duplicate_keeps_both(client, processed_doc):
    first = _generate(client, processed_doc)
    assert first.status_code == 202
    first_id = first.json()["id"]
    _mark_ready(first_id)

    second = _generate(client, processed_doc, allow_duplicate=True)
    assert second.status_code == 202, second.text
    second_id = second.json()["id"]
    assert second_id != first_id

    assert client.get(f"/api/courses/{first_id}").status_code == 200
    assert client.get(f"/api/courses/{second_id}").status_code == 200

    with SessionLocal() as s:
        assert len(_courses_for_doc(s, processed_doc)) == 2


def test_both_flags_rejected(client, processed_doc):
    r = _generate(client, processed_doc, replace=True, allow_duplicate=True)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "conflicting_flags"


def test_already_generating_blocks_duplicate(client, processed_doc, monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    with SessionLocal() as s:
        course = generation.start_course_generation(s, [processed_doc])
        course_id = course.id
        assert course.status == CourseStatus.GENERATING

    r = _generate(client, processed_doc, allow_duplicate=True)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "already_generating"

    with SessionLocal() as s:
        c = s.get(Course, course_id)
        if c is not None:
            s.delete(c)
            s.commit()


def test_courses_count_in_document_list(client, processed_doc):
    first = _generate(client, processed_doc)
    assert first.status_code == 202
    _mark_ready(first.json()["id"])
    second = _generate(client, processed_doc, allow_duplicate=True)
    assert second.status_code == 202
    _mark_ready(second.json()["id"])

    listing = client.get("/api/documents").json()
    row = next(d for d in listing if d["id"] == processed_doc)
    assert row["courses_count"] == 2

    one = client.get(f"/api/documents/{processed_doc}").json()
    assert one["courses_count"] == 2
