"""Выбор метода деления текста на фрагменты."""

from app.config import settings
from app.errors import AppError
from app.files.chunking import ChunkData, split_into_chunks
from app.files.clean import Para
from app.files.document_based import split_by_structure
from app.files.llm_based import split_with_llm

METHODS = ("baseline", "document_based", "llm_based")


def chunk_paragraphs(method: str, paras: list[Para]) -> list[ChunkData]:
    if method == "baseline":
        return split_into_chunks(
            paras,
            target_words=settings.chunk_target_words,
            max_words=settings.chunk_max_words,
            min_words=settings.chunk_min_words,
        )
    if method == "document_based":
        return split_by_structure(paras)
    if method == "llm_based":
        return split_with_llm(paras)
    raise AppError(
        f"Неизвестный метод деления на фрагменты: {method}",
        422,
        "unknown_chunk_method",
    )
