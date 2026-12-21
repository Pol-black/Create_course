"""
Кластеризация похожих фрагментов по cosine similarity эмбеддингов.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.courses.planning import SourceChunk
from app.embeddings import cosine, embed_texts
from app.models import Chunk


def _as_list(vec) -> list[float] | None:
    if vec is None:
        return None
    return [float(x) for x in vec]


def ensure_embeddings(
    session: Session, document_ids: list[int], chunk_ids: list[int] | None = None
) -> dict[int, list[float]]:
    """id -> вектор. Отсутствующие эмбеддинги досчитываются и пишутся в БД."""
    condition = Chunk.document_id.in_(document_ids)
    if chunk_ids is not None:
        condition = Chunk.id.in_(chunk_ids)
    rows = list(
        session.scalars(
            select(Chunk)
            .where(condition)
            .order_by(Chunk.document_id, Chunk.position)
        )
    )
    missing = [c for c in rows if c.embedding is None]
    if missing:
        vectors = embed_texts([c.text for c in missing])
        for chunk, vec in zip(missing, vectors):
            chunk.embedding = vec
        session.flush()
    return {c.id: _as_list(c.embedding) for c in rows if c.embedding is not None}


def cluster_ids(
    items: list[tuple[int, list[float]]],
    threshold: float | None = None,
) -> list[list[int]]:
    """
    items: (chunk_id, embedding), порядок = желаемый порядок представителей
    (обычно position по документам курса).
    Возвращает кластеры: внутри — в исходном порядке; сами кластеры — по первому id.
    """
    if not items:
        return []
    thr = settings.chunk_similarity_threshold if threshold is None else threshold
    n = len(items)
    ids = [i for i, _ in items]
    vectors = [v for _, v in items]
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    for i in range(n):
        for j in range(i + 1, n):
            if cosine(vectors[i], vectors[j]) >= thr:
                union(i, j)

    buckets: dict[int, list[int]] = {}
    order: list[int] = []
    for i, chunk_id in enumerate(ids):
        root = find(i)
        if root not in buckets:
            buckets[root] = []
            order.append(root)
        buckets[root].append(chunk_id)
    return [buckets[r] for r in order]


def cluster_sources(
    session: Session,
    document_ids: list[int],
    chunks: list[SourceChunk],
    threshold: float | None = None,
    course_id: int | None = None,
) -> list[list[SourceChunk]]:
    """Кластеры SourceChunk: представитель = первый в каждом списке."""
    if not chunks:
        return []
    chunk_ids = [c.id for c in chunks] if course_id is not None else None
    vectors = ensure_embeddings(session, document_ids, chunk_ids)
    by_id = {c.id: c for c in chunks}
    items = [(c.id, vectors[c.id]) for c in chunks if c.id in vectors]
    alone = [c for c in chunks if c.id not in vectors]
    groups = cluster_ids(items, threshold)
    result = [[by_id[i] for i in g] for g in groups]
    result.extend([[c] for c in alone])
    return result
