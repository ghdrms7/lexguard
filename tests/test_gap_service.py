import json
from datetime import date

import pytest
import yaml
from openpyxl import load_workbook

from lexguard.gap.service import GapService
from lexguard.retriever.embedder import HashEmbedder
from tests.conftest import ALIASES, SAFE_NAME

DOC = """# 가상 내부 관리계획

## 제1조(목적)

개인정보를 안전하게 처리한다.

## 제2조(접속기록)

접속기록은 6개월간 보관한다. 월 1회 점검한다.

## 제3조(안전조치)

내부 관리계획을 수립하고 접속기록 보관 등 안전성 확보 조치를 시행한다.

## 제4조(사내 식당)

식당 메뉴는 매주 월요일에 공지한다. 구내식당 이용 시간은 열두 시부터 한 시까지다.
"""

REQUIREMENTS = [
    {
        "req_id": "REQ-SAFE-008-01",
        "source_keys": ["SAFE:8:1::"],
        "source_effective_date": "2026-07-01",
        "title": "접속기록의 최소 보관 기간",
        "requirement_text": "접속기록을 1년 이상 보관ㆍ관리하여야 한다.",
        "check_point": "지침의 접속기록 보관 기간이 1년 이상인가",
        "category": "접속기록",
        "applies_to": "모든 개인정보처리자",
        "reviewed": True,
    },
    {
        "req_id": "REQ-SAFE-006-04",
        "source_keys": ["SAFE:6:4::"],
        "source_effective_date": "2026-07-01",
        "title": "일정 시간 미사용 시 자동 접속 차단",
        "requirement_text": "일정시간 이상 업무처리를 하지 않는 경우 자동으로 접속이 차단되도록 한다.",
        "check_point": "지침에 자동 접속 차단 규정이 있는가",
        "category": "접근통제",
        "applies_to": "모든 개인정보처리자",
        "reviewed": False,
    },
    {
        "req_id": "REQ-PIPA-029-01",
        "source_keys": ["PIPA:29:::"],
        "source_effective_date": "2026-09-11",
        "title": "안전조치의무",
        "requirement_text": "대통령령으로 정하는 바에 따라 안전성 확보에 필요한 조치를 하여야 한다.",
        "check_point": "지침이 안전성 확보 조치를 시행하도록 규정하는가",
        "category": "안전조치",
        "applies_to": "모든 개인정보처리자",
        "reviewed": False,
    },
]
NOW = date(2026, 11, 5)


@pytest.fixture
def req_dir(tmp_path):
    directory = tmp_path / "req"
    directory.mkdir()
    (directory / "a.yaml").write_text(
        yaml.safe_dump({"requirements": REQUIREMENTS}, allow_unicode=True), encoding="utf-8"
    )
    return directory


@pytest.fixture
def doc_path(tmp_path):
    path = tmp_path / "plan.md"
    path.write_text(DOC, encoding="utf-8")
    return path


@pytest.fixture
def gap(loaded_store, req_dir, tmp_path):
    return GapService(loaded_store, ALIASES, req_dir, tmp_path / "reports", today=lambda: NOW)


def cite(key, name, article, quote):
    return {"key": key, "law_name": name, "article": article, "quote": quote}


SAFE_8_1 = cite("SAFE:8:1::", SAFE_NAME, "제8조 제1항", "접속기록을 1년 이상 보관")
SAFE_6_4 = cite("SAFE:6:4::", SAFE_NAME, "제6조 제4항", "자동으로 접속이 차단되도록")
PIPA_29 = cite("PIPA:29:::", "개인정보 보호법", "제29조", "내부 관리계획 수립, 접속기록 보관 등")


def good_judgments():
    return [
        {
            "req_id": "REQ-SAFE-008-01", "verdict": "미충족", "reason": "법은 1년 이상, 지침은 6개월",
            "guideline": {"clause_id": "C002", "quote": "접속기록은 6개월간 보관한다"},
            "law_citations": [SAFE_8_1], "recommendation": "2년 이상으로 변경",
        },
        {
            "req_id": "REQ-SAFE-006-04", "verdict": "미충족", "reason": "자동 차단 규정이 지침에 없음",
            "law_citations": [SAFE_6_4], "recommendation": "자동 차단 규정 신설",
        },
        {
            "req_id": "REQ-PIPA-029-01", "verdict": "충족", "reason": "안전조치를 시행하도록 규정",
            "guideline": {"clause_id": "C003", "quote": "접속기록 보관 등 안전성 확보 조치를 시행한다"},
            "law_citations": [PIPA_29],
        },
    ]  # fmt: skip


# ---- get_gap_context ---------------------------------------------------------------


def test_context_returns_requirements_with_law_text_and_candidates(gap, doc_path):
    r = gap.get_gap_context(str(doc_path))
    assert r["status"] == "ok" and (r["page"], r["pages"], r["total_requirements"]) == (1, 1, 3)
    assert r["document"]["name"] == "plan.md" and r["document"]["clause_count"] == 4
    first = r["requirements"][0]
    assert first["req_id"] == "REQ-SAFE-008-01"
    source = first["law_sources"][0]
    assert source["key"] == "SAFE:8:1::" and source["effective_date"] == "2026-07-01"
    assert "접속기록을 1년 이상 보관" in source["text"]
    clauses = {c["clause_id"]: c for c in r["clauses"]}
    top = first["candidates"][0]
    assert set(top) == {"clause_id", "score", "matched"}  # 본문은 clauses에 한 번만 담는다
    assert clauses[top["clause_id"]]["label"] == "제2조(접속기록)"
    assert all(
        cid in clauses
        for req in r["requirements"]
        for cid in (c["clause_id"] for c in req["candidates"])
    )
    assert first["warnings"] == []  # 검토된 요건
    assert any("미검토" in w for w in r["requirements"][1]["warnings"])
    assert r["semantic_used"] is False
    assert any("save_gap_report" in g for g in r["guidance"])
    assert "법률 자문이 아닙니다" in r["notice"] and "2026-11-05" in r["notice"]


def test_context_does_not_return_the_whole_document(gap, doc_path):
    text = json.dumps(gap.get_gap_context(str(doc_path)), ensure_ascii=False)
    assert "식당 메뉴" not in text  # 요건과 무관한 조항은 내보내지 않는다 (데이터 최소화)
    assert "접속기록은 6개월간 보관한다" in text


def test_context_paging(gap, doc_path):
    r = gap.get_gap_context(str(doc_path), page=2, page_size=2)
    assert (r["page"], r["pages"], len(r["requirements"])) == (2, 2, 1)
    assert r["requirements"][0]["req_id"] == "REQ-PIPA-029-01"
    first = gap.get_gap_context(str(doc_path), page=1, page_size=2)
    assert any("page=2" in g for g in first["guidance"])
    bad = gap.get_gap_context(str(doc_path), page=3, page_size=2)
    assert bad["status"] == "error" and bad["pages"] == 2
    assert gap.get_gap_context(str(doc_path), page_size=999)["page_size"] == 20  # 상한


def test_context_filters_by_law_name_or_alias(gap, doc_path):
    r = gap.get_gap_context(str(doc_path), laws=["안전성 확보조치 기준"])  # 별칭
    assert [x["req_id"] for x in r["requirements"]] == ["REQ-SAFE-008-01", "REQ-SAFE-006-04"]
    r = gap.get_gap_context(str(doc_path), laws=["개보법"])
    assert [x["req_id"] for x in r["requirements"]] == ["REQ-PIPA-029-01"]
    bad = gap.get_gap_context(str(doc_path), laws=["근로기준법"])
    assert bad["status"] == "error" and "개인정보 보호법" in bad["available_laws"]


def test_context_errors(gap, tmp_path, doc_path):
    assert "찾을 수 없습니다" in gap.get_gap_context(str(tmp_path / "none.md"))["message"]
    assert "지원하지 않는 형식" in gap.get_gap_context(str(tmp_path / "a.pdf"))["message"]
    empty = GapService(gap.store, ALIASES, tmp_path / "empty_dir_nope", tmp_path / "r")
    assert empty.get_gap_context(str(doc_path))["status"] == "error"


def test_context_uses_semantic_scores_when_available(loaded_store, req_dir, doc_path, tmp_path):
    class FakeIndex:
        embedder = HashEmbedder()

    service = GapService(
        loaded_store, ALIASES, req_dir, tmp_path / "r", semantic_provider=lambda: FakeIndex()
    )
    r = service.get_gap_context(str(doc_path))
    assert r["semantic_used"] is True
    assert not any("의미 검색이 준비되지 않아" in g for g in r["guidance"])
    assert len(service._vector_cache) == 1  # 같은 문서의 벡터는 한 번만 만든다
    service.get_gap_context(str(doc_path))
    assert len(service._vector_cache) == 1


# ---- save_gap_report ---------------------------------------------------------------


def sheets(path):
    wb = load_workbook(path)
    return wb, {ws.title: ws for ws in wb.worksheets}


def detail_rows(ws):
    header = [c.value for c in ws[1]]
    return {
        row[0].value: dict(zip(header, (c.value for c in row), strict=True))
        for row in ws.iter_rows(min_row=2)
    }


def test_save_report_creates_three_sheets(gap, doc_path, tmp_path):
    r = gap.save_gap_report(str(doc_path), good_judgments(), model="claude-test")
    assert r["status"] == "saved" and r["failures"] == [] and r["missing"] == []
    assert r["counts"]["미충족"] == 2 and r["counts"]["충족"] == 1
    assert r["excel_path"].endswith("gap_plan_20261105.xlsx")
    wb, ws = sheets(r["excel_path"])
    assert wb.sheetnames == ["요약", "상세", "메타"]

    rows = detail_rows(ws["상세"])
    assert list(rows) == ["REQ-SAFE-008-01", "REQ-SAFE-006-04", "REQ-PIPA-029-01"]
    first = rows["REQ-SAFE-008-01"]
    assert first["판정"] == "미충족" and first["검증 결과"] == "확인됨"
    assert f"{SAFE_NAME} 제8조 제1항" in first["법령·조항"]
    assert (
        "제2조(접속기록) [C002]" in first["지침 해당 조항"] and "6개월간" in first["지침 해당 조항"]
    )
    assert first["개선 권고"] == "2년 이상으로 변경" and first["요건 검토 상태"] == "검토 완료"
    assert rows["REQ-SAFE-006-04"]["지침 해당 조항"] in (None, "")  # 지침에 없는 내용
    assert rows["REQ-SAFE-006-04"]["요건 검토 상태"] == "미검토"


def test_save_report_summary_and_meta(gap, doc_path):
    r = gap.save_gap_report(str(doc_path), good_judgments(), model="claude-test")
    _, ws = sheets(r["excel_path"])
    summary = {row[0].value: row[1].value for row in ws["요약"].iter_rows(min_row=6, max_row=12)}
    assert summary["충족"] == 1 and summary["미충족"] == 2 and summary["검증 실패"] == 0
    cells = [[c.value for c in row] for row in ws["요약"].iter_rows()]
    assert any(row[0] == SAFE_NAME and row[1:5] == [0, 0, 2, 2] and row[5] == 0 for row in cells)
    assert any(row[0] == "개인정보 보호법" and row[5] == 1 for row in cells)  # 충족률 100%

    meta = {row[0].value: row[1].value for row in ws["메타"].iter_rows(min_row=2)}
    assert meta["기준일"] == "2026-11-05" and meta["대상 문서"] == "plan.md"
    assert len(meta["문서 SHA-256"]) == 64
    assert "claude-test" in meta["모델명 (클라이언트 보고값, 서버가 검증하지 않음)"]
    assert meta["판정 규칙 버전"] == "gap_review/1"
    assert meta["미검토 요건 (2개)"] == "REQ-SAFE-006-04, REQ-PIPA-029-01"
    assert meta["검증 실패 요건 (0개)"] == "-"
    assert "시행일 2026-07-01" in meta[f"법령: {SAFE_NAME}"]


def test_report_files_are_never_overwritten(gap, doc_path):
    first = gap.save_gap_report(str(doc_path), good_judgments())["excel_path"]
    second = gap.save_gap_report(str(doc_path), good_judgments())["excel_path"]
    assert first != second and second.endswith("gap_plan_20261105_2.xlsx")


def failing(judgment_patch, base=0):
    judgments = good_judgments()
    judgments[base] = {**judgments[base], **judgment_patch}
    return judgments


@pytest.mark.parametrize(
    "patch,expected",
    [
        ({"law_citations": [{**SAFE_8_1, "quote": "접속기록을 9년 보관"}]}, "법 인용 무효"),
        ({"law_citations": [{**SAFE_8_1, "key": "SAFE:99:::"}]}, "존재하지 않는 조문 키"),
        ({"law_citations": [PIPA_29]}, "요건의 근거 조문"),  # 근거 조문이 아닌 법령을 인용
        ({"law_citations": []}, "법 근거 인용"),
        ({"guideline": {"clause_id": "C002", "quote": "접속기록은 3년간 보관한다"}}, "원문에 없음"),
        ({"guideline": {"clause_id": "C999", "quote": "아무 말"}}, "지침에 없는 조항 ID"),
        ({"guideline": {"clause_id": "C002", "quote": ""}}, "quote가 비어"),
        ({"verdict": "대체로 충족"}, "허용되지 않은 판정"),
        ({"reason": "  "}, "사유가 비어"),
    ],
)
def test_invalid_judgments_are_marked_verification_failed(gap, doc_path, patch, expected):
    r = gap.save_gap_report(str(doc_path), failing(patch))
    (failure,) = r["failures"]
    assert failure["req_id"] == "REQ-SAFE-008-01"
    assert any(expected in reason for reason in failure["reasons"]), failure
    assert r["counts"]["검증 실패"] == 1
    _, ws = sheets(r["excel_path"])
    row = detail_rows(ws["상세"])["REQ-SAFE-008-01"]
    assert row["판정"] == "검증 실패" and row["검증 결과"].startswith("실패:")
    assert row["제출한 판정"] == patch.get("verdict", "미충족")  # 원래 판정은 별도 칸에 남는다
    assert detail_rows(ws["상세"])["REQ-SAFE-006-04"]["판정"] == "미충족"  # 다른 판정은 영향 없음
    meta = {row[0].value: row[1].value for row in ws["메타"].iter_rows(min_row=2)}
    assert meta["검증 실패 요건 (1개)"] == "REQ-SAFE-008-01"


def test_met_verdict_requires_a_guideline_quote(gap, doc_path):
    judgments = failing({"verdict": "충족", "guideline": None})
    (failure,) = gap.save_gap_report(str(doc_path), judgments)["failures"]
    assert any("지침 근거(guideline)가 없음" in r for r in failure["reasons"])
    partial = failing({"verdict": "부분충족", "guideline": {}})
    assert gap.save_gap_report(str(doc_path), partial)["counts"]["검증 실패"] == 1
    # 미충족·해당없음은 지침 근거 없이도 허용된다 (지침에 내용이 없을 수 있다)
    no_basis = failing({"guideline": None})
    assert gap.save_gap_report(str(doc_path), no_basis)["failures"] == []


def test_missing_unknown_and_duplicate_judgments(gap, doc_path):
    judgments = good_judgments()[:1] + [good_judgments()[0], {"req_id": "REQ-NOPE-000-01"}]
    r = gap.save_gap_report(str(doc_path), judgments)
    assert r["duplicate_req_ids"] == ["REQ-SAFE-008-01"]
    assert r["unknown_req_ids"] == ["REQ-NOPE-000-01"]
    assert r["missing"] == ["REQ-SAFE-006-04", "REQ-PIPA-029-01"]
    assert r["counts"]["판정 누락"] == 2 and r["counts"]["미충족"] == 1
    _, ws = sheets(r["excel_path"])
    row = detail_rows(ws["상세"])["REQ-PIPA-029-01"]
    assert row["판정"] == "판정 누락" and row["검증 결과"] == "판정이 제출되지 않음"
    meta = {row[0].value: row[1].value for row in ws["메타"].iter_rows(min_row=2)}
    assert "미지정 ID REQ-NOPE-000-01" in meta["검증 실패 요건 (1개)"]


def test_laws_filter_limits_the_expected_judgments(gap, doc_path):
    only_pipa = [good_judgments()[2]]
    r = gap.save_gap_report(str(doc_path), only_pipa, laws=["개보법"])
    assert r["missing"] == [] and r["counts"]["충족"] == 1


def test_save_report_rejects_bad_input(gap, doc_path, tmp_path):
    assert gap.save_gap_report(str(doc_path), "nope")["status"] == "error"
    assert gap.save_gap_report(str(doc_path), ["x"])["status"] == "error"
    assert gap.save_gap_report(str(tmp_path / "none.md"), [])["status"] == "error"
    assert gap.save_gap_report(str(doc_path), [], laws=["근로기준법"])["status"] == "error"


# ---- 판정 분할 제출 ------------------------------------------------------------------


def test_clause_text_is_sent_once_per_page(gap, doc_path):
    r = gap.get_gap_context(str(doc_path))
    ids = [c["clause_id"] for c in r["clauses"]]
    assert len(ids) == len(set(ids))
    text = json.dumps(r, ensure_ascii=False)
    assert text.count("접속기록은 6개월간 보관한다") == 1  # 여러 요건의 후보여도 본문은 한 번만


def test_judgments_can_be_submitted_page_by_page(gap, doc_path):
    j = good_judgments()
    first = gap.save_gap_report(str(doc_path), j[:1], finalize=False)
    assert first["status"] == "pending" and first["accepted"] == 1
    assert first["failures"] == [] and first["remaining"] == ["REQ-SAFE-006-04", "REQ-PIPA-029-01"]
    assert first["judged_total"] == 1

    second = gap.save_gap_report(str(doc_path), j[1:], finalize=False)
    assert second["remaining"] == [] and second["judged_total"] == 3

    done = gap.save_gap_report(
        str(doc_path), [], model="claude-test"
    )  # 마지막: 새 판정 없이 마무리
    assert done["status"] == "saved" and done["missing"] == [] and done["failures"] == []
    assert done["counts"]["미충족"] == 2 and done["counts"]["충족"] == 1
    # 마무리하면 쌓아 둔 판정은 비워진다
    again = gap.save_gap_report(str(doc_path), [], finalize=True)
    assert again["counts"]["판정 누락"] == 3


def test_failed_judgment_can_be_corrected_by_resubmitting(gap, doc_path):
    bad = failing({"law_citations": [{**SAFE_8_1, "quote": "접속기록을 9년 보관"}]})
    pending = gap.save_gap_report(str(doc_path), bad, finalize=False)
    assert [f["req_id"] for f in pending["failures"]] == ["REQ-SAFE-008-01"]

    fixed = gap.save_gap_report(str(doc_path), good_judgments()[:1], finalize=False)
    assert fixed["failures"] == [] and fixed["judged_total"] == 3  # 같은 req_id는 대체된다
    done = gap.save_gap_report(str(doc_path), [], finalize=True)
    assert done["failures"] == [] and done["counts"]["검증 실패"] == 0


def test_pending_judgments_are_kept_per_document_and_law_scope(gap, doc_path, tmp_path):
    other = tmp_path / "other.md"
    other.write_text(DOC + "\n추가", encoding="utf-8")
    gap.save_gap_report(str(doc_path), good_judgments()[:1], finalize=False)
    done = gap.save_gap_report(str(other), [], finalize=True)  # 다른 문서에는 영향이 없다
    assert done["counts"]["판정 누락"] == 3
    only_pipa = gap.save_gap_report(str(doc_path), [], laws=["개보법"], finalize=True)
    assert only_pipa["counts"]["판정 누락"] == 1  # 법령 제한이 다르면 따로 쌓인다
