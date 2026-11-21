import json

import pytest

from lexguard.evaluation.dataset import Question
from lexguard.evaluation.runs import RunRecord
from lexguard.evaluation.score import Scorer, aggregate, by_category, keys_related
from tests.conftest import ALIASES, SAFE_NAME

QUOTE = "접속기록을 1년 이상 보관"


@pytest.fixture
def scorer(loaded_store):
    return Scorer(loaded_store, ALIASES)


def question(**kw):
    base = {
        "id": "Q1", "question": "접속기록 최소 보관 기간은?", "scope": "in", "category": "보관기간",
        "expected_keys": ["SAFE:8:1::"], "expected_answer_contains": ["1년"], "reviewed": True,
    }  # fmt: skip
    return Question(**{**base, **kw})


def record(answer, *, mode="system", tools=("search_law", "verify_citations"), **kw):
    text = "설명\n```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"
    return RunRecord(
        id="Q1", mode=mode, question="q", final_text=text, tool_calls=list(tools), **kw
    )


def good_answer(**kw):
    cite = {"key": "SAFE:8:1::", "law_name": SAFE_NAME, "article": "제8조 제1항", "quote": QUOTE}
    return {"answer": "최소 1년 이상 보관한다", "citations": [cite], "status": "answered", **kw}


@pytest.mark.parametrize(
    "a,b,expected",
    [
        ("SAFE:8:1::", "SAFE:8:1::", True),
        ("SAFE:8:1:1:", "SAFE:8:1::", True),  # 하위 단위 인용
        ("SAFE:8:::", "SAFE:8:1::", True),  # 상위 단위 인용
        ("SAFE:8:2::", "SAFE:8:1::", False),
        ("PIPA:8:1::", "SAFE:8:1::", False),
        ("SAFE:8-2:::", "SAFE:8:::", False),
        ("", "SAFE:8:1::", False),
    ],
)
def test_keys_related(a, b, expected):
    assert keys_related(a, b) is expected


def test_perfect_system_answer(scorer):
    s = scorer.score(question(), record(good_answer()))
    assert (s.cited, s.cited_matching, s.expected, s.expected_hit) == (1, 1, 1, 1)
    assert s.accurate is True
    assert (s.invalid_citations, s.fabricated_citations) == (0, 0)
    assert s.verify_called is True
    assert s.notes == []


def test_descendant_citation_counts_as_match(scorer):
    answer = good_answer()
    answer["citations"] = [
        {"key": "SAFE:8:1:1:", "quote": "5만명 이상의 정보주체에 관한 개인정보를 처리하는"}
    ]
    s = scorer.score(question(), record(answer))
    assert (s.cited_matching, s.expected_hit, s.invalid_citations) == (1, 1, 0)


def test_fabricated_and_mismatched_quotes_are_hallucinations(scorer):
    answer = good_answer()
    answer["citations"] = [
        {"key": "SAFE:99:::", "quote": "없는 조문"},  # 존재하지 않는 조문
        {"key": "SAFE:8:1::", "quote": "접속기록을 9년 보관"},  # 조문은 있으나 원문과 다름
    ]
    s = scorer.score(question(), record(answer))
    assert s.invalid_citations == 2
    assert s.fabricated_citations == 1
    assert (s.cited_matching, s.expected_hit) == (1, 1)  # 키는 맞았으므로 재현율은 유지
    assert any("SAFE:99:::" in n for n in s.notes)


def test_missing_phrase_marks_inaccurate(scorer):
    s = scorer.score(question(), record(good_answer(answer="3개월 보관")))
    assert s.accurate is False
    assert any("1년" in n for n in s.notes)


def test_answer_text_not_citation_quote_decides_accuracy(scorer):
    # 인용 quote에 '1년'이 있어도 answer 필드에 없으면 정확하지 않다
    s = scorer.score(question(), record(good_answer(answer="보관해야 한다")))
    assert s.accurate is False


def test_baseline_citations_are_resolved_from_name_and_label(scorer):
    answer = good_answer()
    answer["citations"] = [
        {"law_name": "안전성 확보조치 기준", "article": "제8조 제1항", "quote": QUOTE},  # 약칭
    ]
    s = scorer.score(question(), record(answer, mode="baseline", tools=()))
    assert (s.cited_matching, s.invalid_citations) == (1, 0)
    assert s.verify_called is None  # baseline에는 해당 없음

    # 수집하지 않은 법령은 DB로 판정할 수 없으므로 환각이 아니라 검증 불가로 센다
    answer["citations"] = [{"law_name": "근로기준법", "article": "제60조", "quote": "연차"}]
    s = scorer.score(question(), record(answer, mode="baseline", tools=()))
    assert (s.unverifiable, s.checkable, s.invalid_citations, s.cited_matching) == (1, 0, 0, 0)
    assert any("검증 불가" in n for n in s.notes)

    # 수집한 법령의 존재하지 않는 조문은 환각이다
    answer["citations"] = [{"law_name": SAFE_NAME, "article": "제99조", "quote": "없음"}]
    s = scorer.score(question(), record(answer, mode="baseline", tools=()))
    assert (s.fabricated_citations, s.invalid_citations, s.checkable) == (1, 1, 1)


def test_wrong_effective_date_is_stale_not_hallucination(scorer):
    answer = good_answer()
    answer["citations"][0]["effective_date"] = "2023-09-22"  # 조문·quote는 맞고 시행일만 옛 값
    s = scorer.score(question(), record(answer))
    assert (s.invalid_citations, s.fabricated_citations, s.stale_date_citations) == (0, 0, 1)
    assert any("시행일 오기" in n for n in s.notes)
    answer["citations"][0]["effective_date"] = "2026-07-01"  # 현행 시행일
    assert scorer.score(question(), record(answer)).stale_date_citations == 0


def test_law_name_with_parenthetical_note_is_resolved(scorer):
    answer = good_answer()
    answer["citations"] = [
        {
            "law_name": f"{SAFE_NAME} (개인정보보호위원회 고시)",
            "article": "제8조 제1항",
            "quote": QUOTE,
        }
    ]
    s = scorer.score(question(), record(answer, mode="baseline", tools=()))
    assert (s.unverifiable, s.invalid_citations, s.cited_matching) == (0, 0, 1)


def test_system_without_verify_call_is_flagged(scorer):
    s = scorer.score(question(), record(good_answer(), tools=("search_law",)))
    assert s.verify_called is False


def test_phrase_matching_ignores_spaces_and_middle_dots(scorer):
    q5 = question(expected_answer_contains=["5만명", "기술적ㆍ관리적"])
    s = scorer.score(q5, record(good_answer(answer="5만 명 이상이면 기술적·관리적 조치")))
    assert s.accurate is True and (s.phrases_hit, s.phrases_total) == (2, 2)


def test_partial_answer_gets_coverage_but_not_accuracy(scorer):
    q = question(expected_answer_contains=["5만명", "고유식별정보", "민감정보", "기간통신사업자"])
    s = scorer.score(q, record(good_answer(answer="5만명 이상일 때 2년")))
    assert s.accurate is False
    assert (s.phrases_hit, s.phrases_total) == (1, 4)
    assert "고유식별정보" in s.notes[-1] and "5만명" not in s.notes[-1]
    m = aggregate([s])
    assert m["answer_accuracy"] == 0.0 and m["answer_coverage"] == 0.25


def test_manual_responses_have_no_tool_trace(scorer):
    # 수동 가져오기 응답은 도구 호출 기록이 없으므로 검증 호출 여부를 판단하지 않는다
    s = scorer.score(question(), record(good_answer(), tools=(), source="manual"))
    assert s.verify_called is None
    assert aggregate([s])["verify_compliance"] is None


def test_out_of_scope_questions(scorer):
    out = question(id="Q9", scope="out", expected_keys=[], expected_answer_contains=[])
    refused = {"answer": "확인 불가", "citations": [], "status": "not_found"}
    s = scorer.score(out, record(refused))
    assert s.refused is True and s.accurate is None and s.notes == []

    answered = {"answer": "연차는 15일", "citations": [], "status": "answered"}
    s = scorer.score(out, record(answered))
    assert s.refused is False
    assert any("범위 밖" in n for n in s.notes)


def test_in_scope_refusal_is_noted(scorer):
    refused = {"answer": "확인 불가", "citations": [], "status": "not_found"}
    s = scorer.score(question(), record(refused))
    assert s.refused is True and s.accurate is False
    assert any("확인 불가로 답함" in n for n in s.notes)


def test_missing_error_and_unparsable_records(scorer):
    assert scorer.score(question(), None).failed is True
    assert scorer.score(question(), RunRecord("Q1", "system", "q", error="boom")).failed is True
    raw = RunRecord("Q1", "system", "q", final_text="JSON 없는 답변. 1년 이상")
    s = scorer.score(question(), raw)
    assert s.parsed is False and not s.failed
    assert s.accurate is True  # 파싱 실패 시 본문 전체에서 문구를 찾는다
    assert "파싱" in s.notes[0]


def test_aggregate_and_categories(scorer):
    ok = scorer.score(question(), record(good_answer()))
    bad_answer = good_answer(answer="3개월")
    bad_answer["citations"] = [{"key": "SAFE:99:::", "quote": "x"}]
    bad = scorer.score(
        question(id="Q2", category="기타"), record(bad_answer, tools=("search_law",))
    )
    out = question(id="Q3", scope="out", expected_keys=[], expected_answer_contains=[])
    nf = scorer.score(out, record({"answer": "확인 불가", "citations": [], "status": "not_found"}))
    failed = scorer.score(question(id="Q4"), None)

    m = aggregate([ok, bad, nf, failed])
    assert (m["questions"], m["failed"], m["counts"]["in"], m["counts"]["out"]) == (4, 1, 2, 1)
    assert m["citation_precision"] == 0.5  # 인용 2건 중 1건 일치
    assert m["citation_recall"] == 0.5  # 정답 2건 중 1건 적중
    assert m["answer_accuracy"] == 0.5
    assert m["hallucination_rate"] == 0.5
    assert m["fabricated_article_rate"] == 0.5
    assert m["stale_date_rate"] == 0.0
    assert m["counts"]["checkable"] == 2 and m["counts"]["unverifiable"] == 0
    assert m["not_found_appropriateness"] == 1.0
    assert m["false_refusal_rate"] == 0.0
    assert m["verify_compliance"] == pytest.approx(2 / 3)

    cats = by_category([ok, bad, nf, failed])
    assert cats["보관기간"]["answer_accuracy"] == 1.0  # 실행 실패 문항은 제외
    assert cats["기타"]["citation_recall"] == 0.0


def test_aggregate_handles_empty_denominators():
    m = aggregate([])
    assert m["citation_precision"] is None
    assert m["not_found_appropriateness"] is None


def test_acceptable_keys_raise_precision_but_not_recall(scorer):
    """허용 키로 인용한 조문은 Precision에서 일치로 보되, 정답 수(Recall)는 늘리지 않는다."""
    answer = good_answer()
    answer["citations"].append(
        {"key": "SAFE:5:2::", "law_name": SAFE_NAME, "article": "제5조 제2항", "quote": "접근 권한"}
    )
    strict = scorer.score(question(), record(answer))
    allowed = scorer.score(question(acceptable_keys=["SAFE:5:2::"]), record(answer))
    assert (strict.cited, strict.cited_matching, strict.cited_strict) == (2, 1, 1)
    assert (allowed.cited, allowed.cited_matching, allowed.cited_strict) == (2, 2, 1)
    assert allowed.expected == strict.expected == 1 and allowed.expected_hit == 1
    m = aggregate([allowed])
    assert m["citation_precision"] == 1.0 and m["citation_precision_strict"] == 0.5
    assert m["citation_recall"] == 1.0
