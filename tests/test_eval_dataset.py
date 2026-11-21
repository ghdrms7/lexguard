import json

import pytest

from lexguard.evaluation.dataset import (
    DatasetError,
    Question,
    check_dataset,
    load_dataset,
    phrase_form,
    select,
)


def q(**kw):
    base = {
        "id": "Q1", "question": "접속기록 최소 보관 기간은?", "scope": "in", "category": "보관기간",
        "expected_keys": ["SAFE:8:1::"], "expected_answer_contains": ["1년"], "reviewed": True,
    }  # fmt: skip
    return Question(**{**base, **kw})


def test_load_skips_blank_and_comment_lines(tmp_path):
    path = tmp_path / "d.jsonl"
    row = json.dumps(q().to_dict(), ensure_ascii=False)
    path.write_text(f"# 주석\n\n{row}\n", encoding="utf-8")
    (loaded,) = load_dataset(path)
    assert loaded.id == "Q1"
    assert loaded.reviewed is True


def test_load_rejects_bad_lines(tmp_path):
    path = tmp_path / "d.jsonl"
    path.write_text("{not json}\n", encoding="utf-8")
    with pytest.raises(DatasetError, match="1번째 줄"):
        load_dataset(path)
    path.write_text('{"id": "Q1", "question": "", "scope": "in", "category": "c"}\n', "utf-8")
    with pytest.raises(DatasetError, match="question"):
        load_dataset(path)


def test_reviewed_defaults_to_false(tmp_path):
    path = tmp_path / "d.jsonl"
    path.write_text('{"id": "Q1", "question": "x", "scope": "out", "category": "c"}\n', "utf-8")
    (loaded,) = load_dataset(path)
    assert loaded.reviewed is False


def test_select_reviewed_only():
    items = [q(id="A"), q(id="B", reviewed=False)]
    assert [x.id for x in select(items, reviewed_only=True)] == ["A"]
    assert len(select(items, reviewed_only=False)) == 2


def test_check_passes_valid_dataset(loaded_store):
    out = q(id="Q2", scope="out", expected_keys=[], expected_answer_contains=[])
    assert check_dataset([q(), out], loaded_store) == []


def test_check_reports_structural_problems():
    problems = check_dataset(
        [
            q(),
            q(),  # id 중복
            q(id="Q3", scope="maybe"),
            q(id="Q4", scope="out"),  # 범위 밖인데 정답이 있음
            q(id="Q5", expected_keys=[]),
            q(id="Q6", expected_answer_contains=[]),
        ]
    )
    text = "\n".join(problems)
    assert "Q1: id가 중복" in text
    assert "Q3: scope" in text
    assert "Q4: 범위 밖" in text
    assert "Q5: 범위 내 문항에는 expected_keys" in text
    assert "Q6: 범위 내 문항에는 expected_answer_contains" in text


def test_check_compares_with_stored_text(loaded_store):
    problems = check_dataset(
        [
            q(id="A", expected_keys=["SAFE:99:::"]),
            q(id="B", expected_answer_contains=["99년"]),
            q(id="C", expected_keys=["SAFE:8:::"]),  # 조 단위 키는 하위 단위 원문까지 본다
        ],
        loaded_store,
    )
    text = "\n".join(problems)
    assert "A: 정답 키 SAFE:99:::" in text
    assert "B: '99년'" in text
    assert "C:" not in text


def test_phrase_form_ignores_whitespace_and_middle_dot_variants():
    assert phrase_form("5만 명 이상") == phrase_form("5만명이상")
    assert phrase_form("기술적ㆍ관리적") == phrase_form("기술적·관리적")
    assert phrase_form("1년") != phrase_form("2년")


def test_check_matches_phrases_with_spacing_differences(loaded_store):
    ok = q(id="Q7", expected_answer_contains=["1년 이상 보관"], expected_keys=["SAFE:8:1::"])
    assert check_dataset([ok], loaded_store) == []
