"""
Эмбеддинги текста через fastembed.
Векторы хранятся в chunk.embedding (pgvector).
"""

from __future__ import annotations

import threading

from app.config import settings
from app.errors import AppError

_lock = threading.RLock()
_cached_model = None
_ready = False
_load_error: str | None = None


def is_ready() -> bool:
    return _ready


def require_ready() -> None:
    """Для интерактивного поиска: не ждать минуты под lock, а сразу понятный ответ."""
    if _ready:
        return
    if _load_error:
        raise AppError(
            "Не удалось загрузить модель поиска. Перезапустите backend и повторите.",
            503,
            "embeddings_failed",
        )
    raise AppError(
        "Модель поиска ещё загружается. Подождите около минуты и нажмите «Найти материал» снова.",
        503,
        "embeddings_loading",
    )


def _model():
    """Один экземпляр модели на процесс. Lock нужен: при параллельной обработке
    нескольких документов fastembed/tqdm иначе падают на гонке при скачивании."""
    global _cached_model
    with _lock:
        if _cached_model is None:
            from fastembed import TextEmbedding

            kwargs: dict = {"model_name": settings.embedding_model}
            cache = settings.embedding_cache_dir
            if cache:
                cache.mkdir(parents=True, exist_ok=True)
                kwargs["cache_dir"] = str(cache)
            _cached_model = TextEmbedding(**kwargs)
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


def warmup() -> None:
    """Загрузить модель заранее, чтобы первый поиск/правка не ждал минуты."""
    global _ready, _load_error
    try:
        embed_texts(["warmup"])
        _ready = True
        _load_error = None
    except Exception as exc:
        _load_error = str(exc)
        raise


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
