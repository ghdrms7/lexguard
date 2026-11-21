from pathlib import Path

import pytest
import yaml

from lexguard.gap.candidates import find_candidates, keyword_scores, query_tokens
from lexguard.gap.document import load_document, split_clauses
from lexguard.requirements.models import Requirement, load_requirements
from lexguard.retriever.embedder import HashEmbedder

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "samples" / "internal_privacy_plan.md"
EXPECTED = ROOT / "samples" / "internal_privacy_plan.expected.yaml"
REQ_DIR = ROOT / "data" / "requirements"

DOC = """## 제1조(목적)
개인정보를 보호한다.

## 제2조(접속기록)
접속기록은 6개월간 보관한다.

## 제3조(교육)
취급자 교육을 연 1회 실시한다.
"""


def req(**kw) -> Requirement:
    base = {
        "req_id": "REQ-SAFE-008-01",
        "source_keys": ["SAFE:8:1::"],
        "title": "접속기록의 최소 보관 기간",
        "requirement_text": "접속기록을 1년 이상 보관ㆍ관리하여야 한다.",
        "check_point": "지침의 접속기록 보관 기간이 1년 이상인가",
        "category": "접속기록",
        "applies_to": "모든 개인정보처리자",
    }
    return Requirement(**{**base, **kw})


def test_query_tokens_drop_common_words_and_keep_josa_variants():
    tokens = query_tokens(req())
    assert "접속기록" in tokens and "보관" in tokens
    assert "있는가" not in tokens and "개인정보처리자" not in tokens
    assert "접속기" in query_tokens(req(title="접속기록을"))  # 조사 변형


def test_keyword_ranking_puts_the_relevant_clause_first():
    clauses = split_clauses(DOC)
    scores = keyword_scores(req(), clauses)
    assert max(scores, key=lambda cid: scores[cid][0]) == "C002"
    assert "접속기록" in scores["C002"][1]
    assert "C001" not in scores  # 관련 없는 조항은 점수가 없다


def test_find_candidates_returns_top_k_with_matched_terms():
    found = find_candidates(req(), split_clauses(DOC), top_k=2)
    assert found[0].clause.label == "제2조(접속기록)"
    assert len(found) <= 2 and found[0].matched
    light = found[0].to_dict()  # 요건 쪽에는 본문 없이 ID와 점수만 싣는다
    assert set(light) == {"clause_id", "score", "matched"} and light["clause_id"] == "C002"


def test_unrelated_requirement_gets_no_candidates():
    unrelated = req(
        title="출입통제 절차", requirement_text="서버실 출입통제", check_point="출입통제가 있는가"
    )
    assert find_candidates(unrelated, split_clauses(DOC)) == []


def test_semantic_scores_are_fused_with_keyword_scores():
    clauses = split_clauses(DOC)
    embedder = HashEmbedder()
    vectors = dict(
        zip((c.id for c in clauses), embedder.embed([c.text for c in clauses]), strict=True)
    )
    query = embedder.embed(["취급자 교육 연 1회"])[0]
    r = req(title="교육", requirement_text="교육을 실시", check_point="교육이 있는가")
    found = find_candidates(r, clauses, top_k=3, clause_vectors=vectors, query_vector=query)
    assert found[0].clause.label == "제3조(교육)"


# ---- 가상 샘플 지침: 의도한 갭의 근거 조항이 후보에 들어오는지 --------------------------


@pytest.fixture(scope="module")
def sample_doc():
    return load_document(SAMPLE)


@pytest.fixture(scope="module")
def requirements():
    return {r.req_id: r for r in load_requirements(REQ_DIR)}


@pytest.mark.parametrize(
    "req_id,article",
    [
        ("REQ-SAFE-008-01", "제11조"),  # 접속기록 6개월
        ("REQ-SAFE-005-03", "제8조"),  # 접근 권한 내역 1년
        ("REQ-SAFE-006-02", "제9조"),  # 외부 접속 ID/비밀번호
        ("REQ-SAFE-007-01", "제10조"),  # 비밀번호 복호화 가능한 암호화
        ("REQ-SAFE-004-07", "제6조"),  # 교육
        ("REQ-SAFE-013-01", "제16조"),  # 파기
    ],
)
def test_sample_gap_clause_is_among_top_candidates(sample_doc, requirements, req_id, article):
    found = find_candidates(requirements[req_id], sample_doc.clauses, top_k=4)
    assert any(c.clause.label.startswith(article) for c in found), [c.clause.label for c in found]


def test_sample_document_matches_its_answer_key(sample_doc, requirements):
    key = yaml.safe_load(EXPECTED.read_text(encoding="utf-8"))
    text = SAMPLE.read_text(encoding="utf-8")
    gap_ids = [g["req_id"] for g in key["gaps"]]
    assert 3 <= len(gap_ids) <= 9  # PRD: 의도적 미충족 3~5개 (+부분충족 후보, 검토 후 추가분 2건)
    assert sum(g["expect"] == "미충족" for g in key["gaps"]) >= 3
    for req_id in gap_ids + key["not_applicable"]:
        assert req_id in requirements, req_id
    assert not set(gap_ids) & set(key["not_applicable"])
    for g in key["gaps"]:
        assert g["accept"] and g["expect"] in g["accept"] and g["why"]
    # 갭의 핵심 문구가 실제로 샘플에 들어 있다
    for phrase in (
        "접속기록은 6개월간 보관한다",
        "그 기록은 1년간 보관한다",
        "AES-256",
        "별도의 추가 인증수단은 운영하지 않는다",
    ):
        assert phrase in text, phrase
    # 자동 접속 차단 규정은 의도적으로 없다
    assert "자동으로 접속" not in text and "자동 접속" not in text and "세션" not in text


def test_sample_states_facts_that_make_requirements_inapplicable():
    text = SAMPLE.read_text(encoding="utf-8")
    assert "중소기업" in text and "약 35만명" in text
    assert "공공기관이 아니며" in text
    assert "가상" in text  # 실제 회사 문서가 아님을 밝힌다


def test_single_two_character_coincidence_is_not_a_candidate():
    clauses = split_clauses("## 제1조(식당)\n식당 이용 시간은 열두 시부터다.\n")
    r = req(
        title="일정 시간 미사용 시 자동 접속 차단",
        requirement_text="일정시간 이상 업무처리를 하지 않는 경우 자동으로 접속이 차단되도록 한다.",
        check_point="지침에 자동 접속 차단 규정이 있는가",
    )
    assert find_candidates(r, clauses) == []  # '시간' 하나만 겹친다
