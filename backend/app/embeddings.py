"""
Эмбеддинги текста через fastembed.
Векторы хранятся в chunk.embedding (pgvector).
"""

from __future__ import annotations

import threading

from app.config import settings

_lock = threading.RLock()
_cached_model = None


def _model():
    """Один экземпляр модели на процесс. Lock нужен: при параллельной обработке
    нескольких документов fastembed/tqdm иначе падают на гонке при скачивании."""
    global _cached_model
    with _lock:
        if _cached_model is None:
            from fastembed import TextEmbedding

            _cached_model = TextEmbedding(model_name=settings.embedding_model)
        return _cached_model


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Векторы для списка строк"""
    if not texts:
        return []

    dims = settings.embedding_dims
    cleaned = [(t or "").strip() for t in texts]
    non_empty_idx = [i for i, t in enumerate(cleaned) if t]
    result: list[list[float] | None] = [None] * len(cleaned)

    if non_empty_idx:
        batch = [cleaned[i] for i in non_empty_idx]
 
        with _lock:
            vectors = list(_model().embed(batch))
        for i, vec in zip(non_empty_idx, vectors):
            arr = list(map(float, vec))
            if len(arr) != dims:
                raise ValueError(
                    f"Размерность эмбеддинга {len(arr)} не совпадает с EMBEDDING_DIMS={dims}. "
                    "Проверьте модель и миграцию V3."
                )
            result[i] = arr

    zero = [0.0] * dims
    return [v if v is not None else zero for v in result]


def embed_text(text: str) -> list[float]:
    return embed_texts([text])[0]


def cosine(a: list[float], b: list[float]) -> float:
    """Косинусная близость"""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)
