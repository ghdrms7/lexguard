import json

from typer.testing import CliRunner

from lexguard.cli import app
from lexguard.evaluation.dataset import Question
from lexguard.evaluation.sheet import approve, build_sheet, key_label
from tests.conftest import ALIASES, SAFE_NAME

cli = CliRunner()


def q(**kw):
    base = {
        "id": "Q1", "question": "접속기록 최소 보관 기간은?", "scope": "in", "category": "보관기간",
        "expected_keys": ["SAFE:8:1::"], "expected_answer_contains": ["1년"],
    }  # fmt: skip
    return Question(**{**base, **kw})


def test_key_label():
    assert key_label("SAFE:8:1::", SAFE_NAME) == f"{SAFE_NAME} 제8조 제1항"
    assert key_label("PIPA:7-2:::", "개인정보 보호법") == "개인정보 보호법 제7조의2"
    assert key_label("SAFE:8:1:2:", SAFE_NAME) == f"{SAFE_NAME} 제8조 제1항 제2호"
    assert key_label("X:6:1:1-2:가", "법") == "법 제6조 제1항 제1호의2 가목"


def test_sheet_shows_original_text_and_phrase_check(loaded_store):
    sheet = build_sheet([q()], loaded_store, ALIASES, "2026-11-05")
    assert "법률 자문이 아닙니다" in sheet and "기준일: 2026-11-05" in sheet
    assert f"{SAFE_NAME} 제8조 제1항 (시행일 2026-07-01)" in sheet
    assert "접속기록을 1년 이상 보관" in sheet  # DB 원문
    assert "5만명 이상" in sheet  # 하위 호까지 함께 보여준다
    assert "✔ 원문에 있음: 「1년」" in sheet
    assert "- [ ] 질문이 위 원문만으로 답할 수 있는 질문이다" in sheet


def test_sheet_flags_problems(loaded_store):
    bad = q(id="Q2", expected_keys=["SAFE:99:::"], expected_answer_contains=["99년"])
    sheet = build_sheet([bad], loaded_store, ALIASES, "2026-11-05")
    assert "현행 DB에 없는 키" in sheet
    assert "⚠ 원문에 없음: 「99년」" in sheet


def test_sheet_out_of_scope_question(loaded_store):
    out = q(id="Q3", scope="out", question="근로기준법 연차 일수는?", expected_keys=[],
            expected_answer_contains=[], category="범위 밖")  # fmt: skip
    sheet = build_sheet([out], loaded_store, ALIASES, "2026-11-05")
    assert "미수집 법령: 근로기준법" in sheet
    assert "개인정보 보호법" in sheet  # 수집한 법령 목록
    assert "확인 불가" in sheet


def test_sheet_summary_table_and_review_state(loaded_store):
    sheet = build_sheet([q(reviewed=True), q(id="Q2")], loaded_store, ALIASES, "2026-11-05")
    assert "검토 완료 1 / 2" in sheet
    assert "| Q1 | 보관기간 | 내 | `SAFE:8:1::` | ✅ |" in sheet
    assert "| Q2 | 보관기간 | 내 | `SAFE:8:1::` | ⬜ |" in sheet


def _write(path, rows):
    lines = ["# 주석 줄은 보존된다", ""] + [json.dumps(r, ensure_ascii=False) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_approve_flips_only_requested_rows_and_keeps_comments(tmp_path):
    path = tmp_path / "d.jsonl"
    rows = [q(id="Q1").to_dict(), q(id="Q2").to_dict(), q(id="Q3").to_dict()]
    _write(path, rows)
    changed, missing = approve(path, {"Q1", "Q3", "Q9"})
    assert changed == ["Q1", "Q3"] and missing == ["Q9"]
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# 주석 줄은 보존된다\n\n")
    parsed = [json.loads(x) for x in text.splitlines() if x.startswith("{")]
    assert [r["reviewed"] for r in parsed] == [True, False, True]
    assert parsed[0]["question"] == rows[0]["question"]  # 한글이 이스케이프되지 않는다


def test_sheet_and_approve_commands(tmp_path, loaded_store, law_body, admrul_body):
    from lexguard.parser.admrul import parse_admrul
    from lexguard.parser.law import parse_law
    from lexguard.store import Store

    db = tmp_path / "t.db"
    store = Store(db)
    store.save_version(
        parse_law(law_body), law_code="PIPA", law_kind="law", version_id="1", source_url="u"
    )
    store.save_version(
        parse_admrul(admrul_body),
        law_code="SAFE",
        law_kind="admrul",
        version_id="2",
        source_url="u",
    )
    store.close()
    dataset = tmp_path / "d.jsonl"
    _write(dataset, [q().to_dict()])

    out = tmp_path / "sheet.md"
    result = cli.invoke(
        app, ["eval", "sheet", "--dataset", str(dataset), "--db", str(db), "--out", str(out)]
    )
    assert result.exit_code == 0, result.output
    assert "접속기록을 1년 이상 보관" in out.read_text(encoding="utf-8")

    result = cli.invoke(app, ["eval", "approve", "Q1", "--dataset", str(dataset)])
    assert result.exit_code == 0 and "1개" in result.output
    result = cli.invoke(app, ["eval", "approve", "Q404", "--dataset", str(dataset)])
    assert result.exit_code == 1 and "Q404" in result.output
