"""Деление на фрагменты с помощью LLM по группировке абзацев."""

import json
from pathlib import Path

import pytest

from app.config import settings
from app.errors import AppError
from app.files.chunk_methods import METHODS, chunk_paragraphs
from app.files.clean import Para
from app.files.llm_based import (
    ask_llm_groups,
    limit_chunk_spans,
    llm_group_bodies,
    paragraph_bodies,
    parse_llm_groups,
    split_with_llm,
)


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def complete(self, messages):
        self.calls.append(messages)
        if not self.responses:
            raise AssertionError("лишний запрос к модели")
        response = self.responses.pop(0)
        if callable(response):
            return response(messages)
        return response


def groups_response(groups):
    return json.dumps({"groups": groups})


def test_prompt_matches_experiment():
    experiment = Path(r"C:\Users\79123\Desktop\praktika\code\chunking_experiment\src\strategies\llm_paragraphs.py")
    prompt = (Path(__file__).resolve().parents[1] / "prompts" / "chunk_groups.system.txt").read_text(encoding="utf-8")
    if experiment.is_file():
        source = experiment.read_text(encoding="utf-8")
        start = source.index('LLM_INSTRUCTIONS = """') + len('LLM_INSTRUCTIONS = """')
        end = source.index('"""', start)
        assert prompt == source[start:end]
    assert prompt.startswith("Ты размечаешь текст для нарезки на чанки.")
    assert prompt.endswith("не добавляй пояснений.")


def test_parse_valid_groups():
    assert parse_llm_groups('{"groups":[[1,2],[3]]}', 1, 3) == [(1, 2), (3, 3)]
    assert parse_llm_groups('```json\n{"groups":[[4],[5,6]]}\n```', 4, 6) == [(4, 4), (5, 6)]


@pytest.mark.parametrize(
    "raw",
    [
        "нет json",
        '{"groups":[]}',
        '{"groups":[[]]}',
        '{"groups":[[1],[3]]}',
        '{"groups":[[1,2],[2,3]]}',
        '{"groups":[[1,3]]}',
        '{"groups":[[2],[1]]}',
        '{"groups":[[1,2]]}',
        '{"groups":[["1"],[2],[3]]}',
    ],
)
def test_parse_rejects_invalid_groups(raw):
    with pytest.raises((ValueError, json.JSONDecodeError)):
        parse_llm_groups(raw, 1, 3)


def test_retry_invalid_response_then_accept():
    text = "Первый абзац.\n\nВторой абзац.\n\nТретий абзац."
    bodies = paragraph_bodies(text)
    llm = FakeLLM(['{"groups":[[1]]}', groups_response([[1, 2], [3]])])
    assert ask_llm_groups(llm, text, bodies, 0, 3) == [(1, 2), (3, 3)]
    assert len(llm.calls) == 2
    assert llm.calls[0] == llm.calls[1]
    assert llm.calls[0][1]["content"] == "Абзацы окна:\n1. Первый абзац.\n\n2. Второй абзац.\n\n3. Третий абзац."


def test_error_after_three_invalid_responses():
    text = "Первый абзац.\n\nВторой абзац."
    bodies = paragraph_bodies(text)
    llm = FakeLLM(["плохо", "плохо", "плохо"])
    with pytest.raises(AppError) as exc:
        ask_llm_groups(llm, text, bodies, 0, 2)
    assert exc.value.code == "llm_bad_chunk_groups"
    assert len(llm.calls) == 3


def test_last_group_moves_to_next_window(monkeypatch):
    monkeypatch.setattr(settings, "llm_window_paragraphs", 3)
    paragraphs = [f"Абзац {i}." for i in range(1, 6)]
    text = "\n\n".join(paragraphs)

    def answer(messages):
        numbers = []
        for line in messages[1]["content"].splitlines():
            if line[:1].isdigit() and ". " in line:
                numbers.append(int(line.split(".", 1)[0]))
        if len(numbers) == 1:
            return groups_response([numbers])
        return groups_response([[numbers[0]], numbers[1:]])

    llm = FakeLLM([answer] * 10)
    grouped = llm_group_bodies(text, llm)
    pieces = [text[start:end].strip() for start, end in grouped]
    assert pieces
    joined = "\n\n".join(pieces)
    for paragraph in paragraphs:
        assert paragraph in joined
    # Последняя группа окна 1,2,3 переносится в следующее окно.
    first_request = llm.calls[0][1]["content"]
    assert "1. Абзац 1." in first_request
    assert "3. Абзац 3." in first_request
    second_request = llm.calls[1][1]["content"]
    assert "2. Абзац 2." in second_request


def test_long_chunk_is_split_by_limit():
    first = "А" * 600
    second = "Б" * 600
    text = first + "\n\n" + second
    spans = limit_chunk_spans(text, [(0, len(text))], 1000)
    assert len(spans) == 2
    assert all(end - start <= 1000 for start, end in spans)
    assert "".join(text[start:end] for start, end in spans) == text


def test_chunks_keep_source_text_heading_and_pages():
    paras = [
        Para("Введение", 1, 1, level=1),
        Para("Текст введения про пределы.", 1, 1),
        Para("Продолжение введения.", 2, 2),
        Para("Другая тема", 3, 3, level=1),
        Para("Текст другой темы.", 3, 4),
    ]
    llm = FakeLLM([groups_response([[1, 2, 3], [4, 5]])])
    chunks = split_with_llm(paras, llm)

    assert [c.text for c in chunks] == [
        "# Введение\n\nТекст введения про пределы.\n\nПродолжение введения.",
        "# Другая тема\n\nТекст другой темы.",
    ]
    assert [c.heading for c in chunks] == ["Введение", "Другая тема"]
    assert [(c.page_from, c.page_to) for c in chunks] == [(1, 2), (3, 4)]
    assert [c.position for c in chunks] == [0, 1]
    assert llm.calls[0][0]["content"].startswith("Ты размечаешь текст для нарезки на чанки.")


def test_method_is_available(monkeypatch):
    assert "llm_based" in METHODS
    paras = [Para("Один абзац.", 1, 1), Para("Второй абзац.", 1, 1)]
    llm = FakeLLM([groups_response([[1], [2]])])
    monkeypatch.setattr("app.files.llm_based.get_llm_service", lambda: llm)
    chunks = chunk_paragraphs("llm_based", paras)
    assert [c.text for c in chunks] == ["Один абзац.", "Второй абзац."]


def test_dollar_sign_in_paragraph_is_kept():
    paras = [Para("Цена $5 и переменная ${paragraphs}.", None, None)]
    llm = FakeLLM([groups_response([[1]])])
    chunks = split_with_llm(paras, llm)
    assert chunks[0].text == "Цена $5 и переменная ${paragraphs}."
    assert "Цена $5 и переменная ${paragraphs}." in llm.calls[0][1]["content"]
