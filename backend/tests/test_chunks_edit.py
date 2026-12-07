"""
Ручные фрагменты: API create / patch / delete / merge.
"""

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.models import Chunk, Document, DocumentStatus, FileType


def _db_ready() -> bool:
    try:
        with SessionLocal() as s:
            s.execute(text("select 1 from chunk limit 1"))
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_ready(), reason="нет доступной базы данных с миграциями")


@pytest.fixture(autouse=True)
def _fast_embeddings(monkeypatch):
    """Не тянуть fastembed в API-тестах правок фрагментов."""
    dims = 384

    def fake(texts):
        return [[0.1] * dims for _ in texts]

    monkeypatch.setattr("app.files.chunks_edit.embed_texts", fake)
    monkeypatch.setattr("app.embeddings.embed_texts", fake)


def _make_doc(session, *, status=DocumentStatus.PROCESSED, name="chunks.txt") -> Document:
    doc = Document(
        file_name=name,
        file_type=FileType.TXT,
        file_size=10,
        file_path="none",
        status=status,
        check_enabled=False,
        extracted_text="alpha\n\nbeta\n\ngamma",
    )
    session.add(doc)
    session.flush()
    return doc


def _add_chunk(session, doc: Document, position: int, text: str, heading: str | None = None) -> Chunk:
    chunk = Chunk(
        document_id=doc.id,
        position=position,
        heading=heading,
        page_from=None,
        page_to=None,
        text=text,
    )
    session.add(chunk)
    session.flush()
    return chunk


@pytest.fixture
def processed_doc(client):
    with SessionLocal() as s:
        doc = _make_doc(s)
        c0 = _add_chunk(s, doc, 0, "первый текст", "Заголовок A")
        c1 = _add_chunk(s, doc, 1, "второй текст", "Заголовок B")
        c2 = _add_chunk(s, doc, 2, "третий текст")
        s.commit()
        doc_id = doc.id
        ids = [c0.id, c1.id, c2.id]

    yield {"id": doc_id, "chunk_ids": ids}

    with SessionLocal() as s:
        doc = s.get(Document, doc_id)
        if doc is not None:
            s.delete(doc)
            s.commit()


def test_create_chunk(client, processed_doc):
    doc_id = processed_doc["id"]
    response = client.post(
        f"/api/documents/{doc_id}/chunks",
        json={"text": "новый фрагмент", "heading": "Новый", "position": 1},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["text"] == "новый фрагмент"
    assert body["heading"] == "Новый"
    assert body["position"] == 1

    listing = client.get(f"/api/documents/{doc_id}/chunks").json()
    assert [c["position"] for c in listing] == [0, 1, 2, 3]
    assert listing[1]["text"] == "новый фрагмент"
    assert listing[2]["text"] == "второй текст"


def test_patch_chunk(client, processed_doc):
    doc_id = processed_doc["id"]
    chunk_id = processed_doc["chunk_ids"][0]
    response = client.patch(
        f"/api/documents/{doc_id}/chunks/{chunk_id}",
        json={"text": "обновлённый", "heading": None},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["text"] == "обновлённый"
    assert body["heading"] is None


def test_delete_chunk_renumbers(client, processed_doc):
    doc_id = processed_doc["id"]
    chunk_id = processed_doc["chunk_ids"][1]
    response = client.delete(f"/api/documents/{doc_id}/chunks/{chunk_id}")
    assert response.status_code == 204, response.text

    listing = client.get(f"/api/documents/{doc_id}/chunks").json()
    assert len(listing) == 2
    assert [c["position"] for c in listing] == [0, 1]
    assert [c["text"] for c in listing] == ["первый текст", "третий текст"]

    meta = client.get(f"/api/documents/{doc_id}").json()
    assert meta["chunks_count"] == 2


def test_merge_chunks(client, processed_doc):
    doc_id = processed_doc["id"]
    a, b, c = processed_doc["chunk_ids"]
    response = client.post(
        f"/api/documents/{doc_id}/chunks/merge",
        json={"chunk_ids": [a, b]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["text"] == "первый текст\n\nвторой текст"
    assert body["heading"] == "Заголовок A"
    assert body["id"] == a

    listing = client.get(f"/api/documents/{doc_id}/chunks").json()
    assert len(listing) == 2
    assert listing[0]["id"] == a
    assert listing[1]["id"] == c
    assert all(item["id"] != b for item in listing)


def test_not_processed_conflict(client):
    with SessionLocal() as s:
        doc = _make_doc(s, status=DocumentStatus.UPLOADED, name="uploaded.txt")
        s.commit()
        doc_id = doc.id
    try:
        response = client.post(
            f"/api/documents/{doc_id}/chunks",
            json={"text": "нельзя"},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "not_processed"
    finally:
        with SessionLocal() as s:
            doc = s.get(Document, doc_id)
            if doc is not None:
                s.delete(doc)
                s.commit()


def test_foreign_chunk_not_found(client, processed_doc):
    with SessionLocal() as s:
        other = _make_doc(s, name="other.txt")
        foreign = _add_chunk(s, other, 0, "чужой")
        s.commit()
        other_id = other.id
        foreign_id = foreign.id
    try:
        doc_id = processed_doc["id"]
        response = client.patch(
            f"/api/documents/{doc_id}/chunks/{foreign_id}",
            json={"text": "нет"},
        )
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"
    finally:
        with SessionLocal() as s:
            doc = s.get(Document, other_id)
            if doc is not None:
                s.delete(doc)
                s.commit()


def test_empty_text_bad_request(client, processed_doc):
    doc_id = processed_doc["id"]
    response = client.post(
        f"/api/documents/{doc_id}/chunks",
        json={"text": "   "},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "empty_text"


def test_merge_too_few_validation(client, processed_doc):
    doc_id = processed_doc["id"]
    chunk_id = processed_doc["chunk_ids"][0]
    response = client.post(
        f"/api/documents/{doc_id}/chunks/merge",
        json={"chunk_ids": [chunk_id]},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_split_chunk(client, processed_doc):
    doc_id = processed_doc["id"]
    a, b, c = processed_doc["chunk_ids"]
    response = client.post(
        f"/api/documents/{doc_id}/chunks/{a}/split",
        json={
            "parts": [
                {"text": "часть один", "heading": "Левая"},
                {"text": "часть два", "heading": "Правая"},
            ]
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body) == 2
    assert body[0]["id"] == a
    assert body[0]["text"] == "часть один"
    assert body[0]["heading"] == "Левая"
    assert body[1]["text"] == "часть два"
    assert body[1]["heading"] == "Правая"
    assert body[0]["position"] == 0
    assert body[1]["position"] == 1

    listing = client.get(f"/api/documents/{doc_id}/chunks").json()
    assert len(listing) == 4
    assert [row["text"] for row in listing] == [
        "часть один",
        "часть два",
        "второй текст",
        "третий текст",
    ]
    assert listing[2]["id"] == b
    assert listing[3]["id"] == c


def test_split_empty_part(client, processed_doc):
    doc_id = processed_doc["id"]
    chunk_id = processed_doc["chunk_ids"][0]
    response = client.post(
        f"/api/documents/{doc_id}/chunks/{chunk_id}/split",
        json={"parts": [{"text": "ok"}, {"text": "   "}]},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "empty_text"


def test_split_too_few_validation(client, processed_doc):
    doc_id = processed_doc["id"]
    chunk_id = processed_doc["chunk_ids"][0]
    response = client.post(
        f"/api/documents/{doc_id}/chunks/{chunk_id}/split",
        json={"parts": [{"text": "только одна"}]},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
