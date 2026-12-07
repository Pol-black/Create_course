"""Поиск и создание раздела по теме."""

from __future__ import annotations

import pytest
from sqlalchemy import select, text

from app.config import settings
from app.courses import generation, service, topic_section
from app.courses.planning import SourceChunk, format_chunks
from app.db import SessionLocal
from app.errors import AppError
from app.llm.service import GenerationResult
from app.llm.schemas import SectionContent
from app.models import (
    Chunk,
    Course,
    CourseStatus,
    Document,
    DocumentStatus,
    FileType,
    Section,
    SectionVersion,
)


def _db_ready() -> bool:
    try:
        with SessionLocal() as s:
            s.execute(text("select 1 from chunk limit 1"))
            s.execute(text("select 1 from course limit 1"))
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_ready(), reason="нет доступной базы данных с миграциями")


def _vec(*ones: int, dim: int = 384) -> list[float]:
    """Базисный вектор длины EMBEDDING_DIMS (иначе pgvector не примет запись)."""
    out = [0.0] * dim
    for i in ones:
        out[i] = 1.0
    return out


@pytest.fixture
def topic_course(client, monkeypatch):
    """Курс READY с тремя chunk и заранее заданными embedding."""
    monkeypatch.setattr(settings, "topic_search_min_score", 0.5)
    monkeypatch.setattr(settings, "topic_search_top_k", 8)
    monkeypatch.setattr(settings, "llm_api_key", "test-key")

    with SessionLocal() as s:
        doc = Document(
            file_name="linq.txt",
            file_type=FileType.TXT,
            file_size=10,
            file_path="none",
            status=DocumentStatus.PROCESSED,
            check_enabled=False,
        )
        s.add(doc)
        s.flush()
        c_linq = Chunk(
            document_id=doc.id, position=0, heading="LINQ",
            text="Language Integrated Query Where Select",
            embedding=_vec(0),
        )
        c_async = Chunk(
            document_id=doc.id, position=1, heading="async",
            text="async await Task",
            embedding=_vec(1),
        )
        c_near = Chunk(
            document_id=doc.id, position=2, heading="запросы",
            text="запросы к коллекциям Select",
            embedding=_vec(0, 1),  # cosine к [1,0,...] = 1/sqrt(2) ≈ 0.707
        )
        s.add_all([c_linq, c_async, c_near])
        course = Course(title="C#", status=CourseStatus.READY, goals=[])
        s.add(course)
        s.flush()
        service.link_documents(s, course.id, [doc.id])
        intro = service.add_section(s, course.id, "Введение")
        s.commit()
        data = {
            "course_id": course.id,
            "doc_id": doc.id,
            "linq_id": c_linq.id,
            "async_id": c_async.id,
            "near_id": c_near.id,
            "section_id": intro.id,
        }

    yield data

    with SessionLocal() as s:
        c = s.get(Course, data["course_id"])
        if c is not None:
            s.delete(c)
        d = s.get(Document, data["doc_id"])
        if d is not None:
            s.delete(d)
        s.commit()


def test_search_empty_topic(client, topic_course):
    r = client.post(
        f"/api/courses/{topic_course['course_id']}/sections/search-by-topic",
        json={"topic": "   "},
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "empty_topic"


def test_search_order_and_threshold(client, topic_course, monkeypatch):
    # тема = тот же вектор, что у LINQ
    monkeypatch.setattr(topic_section, "embed_text", lambda _t: _vec(0))
    monkeypatch.setattr(
        topic_section, "ensure_embeddings",
        lambda session, doc_ids: {
            topic_course["linq_id"]: _vec(0),
            topic_course["async_id"]: _vec(1),
            topic_course["near_id"]: _vec(0, 1),
        },
    )

    r = client.post(
        f"/api/courses/{topic_course['course_id']}/sections/search-by-topic",
        json={"topic": "LINQ"},
    )
    assert r.status_code == 200, r.text
    hits = r.json()["hits"]
    ids = [h["chunk_id"] for h in hits]
    # async (ортогональный) ниже порога 0.5 — не в выдаче
    assert topic_course["async_id"] not in ids
    assert ids[0] == topic_course["linq_id"]  # score 1.0
    assert topic_course["near_id"] in ids
    assert all(h["preselected"] for h in hits)
    assert hits[0]["score"] >= hits[-1]["score"]


def test_search_no_hits(client, topic_course, monkeypatch):
    monkeypatch.setattr(topic_section, "embed_text", lambda _t: _vec(7))
    monkeypatch.setattr(
        topic_section, "ensure_embeddings",
        lambda session, doc_ids: {
            topic_course["linq_id"]: _vec(0),
            topic_course["async_id"]: _vec(1),
            topic_course["near_id"]: _vec(0, 1),
        },
    )
    r = client.post(
        f"/api/courses/{topic_course['course_id']}/sections/search-by-topic",
        json={"topic": "борщ Kubernetes"},
    )
    assert r.status_code == 200
    assert r.json()["hits"] == []


def test_search_rejects_foreign_document(client, topic_course):
    r = client.post(
        f"/api/courses/{topic_course['course_id']}/sections/search-by-topic",
        json={"topic": "LINQ", "document_ids": [999999]},
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_document_ids"


def test_format_chunks_respects_limit():
    chunks = [
        SourceChunk(1, 0, "A", None, None, "слово " * 50),
        SourceChunk(2, 1, "B", None, None, "ещё " * 50),
    ]
    text, used = format_chunks(chunks, max_chars=250)
    assert used  # хотя бы первый
    assert len(text) <= 250 + 50  # обрезка с хвостом допускает небольшой запас в format_chunks


def test_generate_by_topic_creates_section(client, topic_course, monkeypatch):
    fake = GenerationResult(
        data=SectionContent(
            title="LINQ в C#",
            intro="i",
            content_md="текст",
            terms=[],
            summary=["s"],
            questions=[],
            source_chunk_ids=[topic_course["linq_id"]],
            missing_info=[],
            conflicts=[],
        ),
        model="fake",
        prompt_name="section",
        attempts=1,
        duration_ms=1,
    )

    def fake_write(session, section, course, document_ids, chunks, llm, hint="", topic=""):
        assert topic == "LINQ"
        assert [c.id for c in chunks] == [topic_course["linq_id"], topic_course["near_id"]]
        data = fake.data.model_dump()
        data["source_chunk_ids"] = [c.id for c in chunks]
        generation.store_generated(
            session, section, data, fake, {"ok": True, "skipped": True},
            hint=topic, prompt_name=generation.TOPIC_PROMPT,
        )
        return fake

    monkeypatch.setattr(generation, "write_section", fake_write)
    monkeypatch.setattr(topic_section, "get_llm_service", lambda: object())

    r = client.post(
        f"/api/courses/{topic_course['course_id']}/sections/generate-by-topic",
        json={
            "topic": "LINQ",
            "chunk_ids": [topic_course["linq_id"], topic_course["near_id"]],
            "after_section_id": topic_course["section_id"],
        },
    )
    assert r.status_code == 202, r.text
    section_id = r.json()["id"]

    # BackgroundTasks в TestClient успевают до возврата из client.post
    course = client.get(f"/api/courses/{topic_course['course_id']}").json()
    body = next(s for s in course["sections"] if s["id"] == section_id)
    assert body["status"] in ("READY", "HAS_ISSUES")
    assert body["content"]["source_chunk_ids"] == [topic_course["linq_id"], topic_course["near_id"]]

    with SessionLocal() as s:
        section = s.get(Section, section_id)
        assert section is not None
        assert section.position == 1  # после «Введение» (position 0)
        ver = s.get(SectionVersion, section.current_version_id)
        assert ver is not None
        assert ver.prompt_name == generation.TOPIC_PROMPT
        assert ver.user_hint == "LINQ"


def test_insert_after_middle_shifts_positions(topic_course, monkeypatch):
    """Вставка между разделами не должна падать на UNIQUE (course_id, position)."""
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    course_id = topic_course["course_id"]
    first_id = topic_course["section_id"]

    with SessionLocal() as s:
        second = service.add_section(s, course_id, "Второй")
        third = service.add_section(s, course_id, "Третий")
        second_id, third_id = second.id, third.id

    with SessionLocal() as s:
        new = topic_section.start_topic_section(
            s,
            course_id,
            "Вставка",
            [topic_course["linq_id"]],
            after_section_id=first_id,
        )
        new_id = new.id

    with SessionLocal() as s:
        rows = list(
            s.scalars(
                select(Section).where(Section.course_id == course_id).order_by(Section.position)
            )
        )
        assert [r.position for r in rows] == [0, 1, 2, 3]
        assert [r.id for r in rows] == [first_id, new_id, second_id, third_id]


def test_generate_rejects_empty_chunks(client, topic_course):
    r = client.post(
        f"/api/courses/{topic_course['course_id']}/sections/generate-by-topic",
        json={"topic": "LINQ", "chunk_ids": []},
    )
    assert r.status_code == 422  # pydantic min_length


def test_generate_rejects_foreign_chunk(client, topic_course):
    r = client.post(
        f"/api/courses/{topic_course['course_id']}/sections/generate-by-topic",
        json={"topic": "LINQ", "chunk_ids": [999999]},
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_chunk_ids"


def test_start_topic_requires_api_key(topic_course, monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "")
    with SessionLocal() as s:
        with pytest.raises(AppError) as exc:
            topic_section.start_topic_section(
                s, topic_course["course_id"], "LINQ", [topic_course["linq_id"]],
            )
        assert exc.value.code == "llm_no_api_key"
