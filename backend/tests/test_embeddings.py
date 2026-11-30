"""Юнит-тесты эмбеддингов"""

from app import embeddings as emb


def test_cosine_identical():
    v = [1.0, 0.0, 0.0]
    assert emb.cosine(v, v) == 1.0


def test_cosine_orthogonal():
    assert emb.cosine([1.0, 0.0], [0.0, 1.0]) == 0.0


def test_cosine_empty():
    assert emb.cosine([], [1.0]) == 0.0
    assert emb.cosine([0.0, 0.0], [1.0, 0.0]) == 0.0


def test_embed_texts_uses_model(monkeypatch):
    calls: list[list[str]] = []

    class FakeModel:
        def embed(self, batch):
            calls.append(list(batch))
            for _ in batch:
                yield [0.5] * 384

    monkeypatch.setattr(emb.settings, "embedding_dims", 384)
    monkeypatch.setattr(emb, "_model", lambda: FakeModel())

    out = emb.embed_texts(["привет", "", "мир"])
    assert len(out) == 3
    assert out[0] == [0.5] * 384
    assert out[1] == [0.0] * 384
    assert out[2] == [0.5] * 384
    assert calls == [["привет", "мир"]]
