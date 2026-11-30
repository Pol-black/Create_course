"""Юнит-тесты кластеризации похожих фрагментов."""

from app.courses.similarity import cluster_ids
from app.courses.planning import SourceChunk, expand_groups
from app.llm.schemas import CourseOutline, OutlineSection


def _v(*ones: int, dim: int = 4) -> list[float]:
    """Единичный базисный вектор (для ортогональных/совпадающих)."""
    out = [0.0] * dim
    for i in ones:
        out[i] = 1.0
    return out


def test_cluster_identical_merge():
    a = _v(0)
    groups = cluster_ids([(1, a), (2, a), (3, _v(1))], threshold=0.8)
    assert groups == [[1, 2], [3]]


def test_cluster_orthogonal_separate():
    groups = cluster_ids(
        [(10, _v(0)), (20, _v(1)), (30, _v(2))],
        threshold=0.8,
    )
    assert groups == [[10], [20], [30]]


def test_cluster_transitive():
    # A~B и B~C при пороге 0.5 → один кластер (union-find)
    a = [1.0, 0.0]
    b = [0.8, 0.6]  # cosine(a,b)=0.8
    c = [0.6, 0.8]  # cosine(b,c)=0.96, cosine(a,c)=0.6
    groups = cluster_ids([(1, a), (2, b), (3, c)], threshold=0.55)
    assert groups == [[1, 2, 3]]


def test_cluster_empty():
    assert cluster_ids([]) == []


def test_expand_clusters_into_outline():
    chunks = [
        SourceChunk(1, 0, "A", 1, 1, "текст один"),
        SourceChunk(2, 1, "A", 2, 2, "текст похожий"),
        SourceChunk(3, 2, "B", 3, 3, "другое"),
    ]
    clusters = [[chunks[0], chunks[1]], [chunks[2]]]
    outline = CourseOutline(
        title="Курс",
        description="d",
        goals=["g"],
        sections=[
            OutlineSection(title="Раздел A", chunk_ids=[1]),
            OutlineSection(title="Раздел B", chunk_ids=[3]),
        ],
    )
    expanded = expand_groups(outline, clusters)
    assert expanded.sections[0].chunk_ids == [1, 2]
    assert expanded.sections[1].chunk_ids == [3]
