import json

import pytest
from typer.testing import CliRunner

from lexguard.cli import app
from lexguard.evaluation import runner
from lexguard.evaluation.runs import RunRecord
from lexguard.parser.admrul import parse_admrul
from lexguard.parser.law import parse_law
from lexguard.store import Store
from tests.conftest import SAFE_NAME

cli = CliRunner()
QUOTE = "접속기록을 1년 이상 보관"


@pytest.fixture
def db_file(tmp_path, law_body, admrul_body):
    path = tmp_path / "t.db"
    store = Store(path)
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
    return path


@pytest.fixture
def dataset(tmp_path):
    rows = [
        {"id": "Q001", "question": "접속기록 최소 보관 기간은?", "scope": "in", "category": "보관기간",
         "expected_keys": ["SAFE:8:1::"], "expected_answer_contains": ["1년"], "reviewed": True},
        {"id": "Q002", "question": "근로기준법 연차 일수는?", "scope": "out", "category": "범위 밖",
         "reviewed": True},
        {"id": "Q003", "question": "검토 전 문항", "scope": "out", "category": "범위 밖"},
    ]  # fmt: skip
    path = tmp_path / "dataset.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    return path


def invoke(*args):
    result = cli.invoke(app, [str(a) for a in args])
    return result, result.output


def test_check_command(dataset, db_file):
    result, out = invoke("eval", "check", "--dataset", dataset, "--db", db_file)
    assert result.exit_code == 0, out
    assert "문항 3개" in out and "검토 완료 2개" in out and "[통과]" in out


def test_check_command_fails_on_bad_key(tmp_path, db_file):
    bad = tmp_path / "bad.jsonl"
    bad.write_text(
        json.dumps({"id": "Q1", "question": "x", "scope": "in", "category": "c",
                    "expected_keys": ["SAFE:99:::"], "expected_answer_contains": ["a"]}),
        encoding="utf-8",
    )  # fmt: skip
    result, out = invoke("eval", "check", "--dataset", bad, "--db", db_file)
    assert result.exit_code == 1 and "현행 DB에 없습니다" in out


def test_prepare_uses_reviewed_questions_only(tmp_path, dataset):
    run_dir = tmp_path / "run"
    result, out = invoke("eval", "prepare", "--dataset", dataset, "--run-dir", run_dir)
    assert result.exit_code == 0, out
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["ids"] == ["Q001", "Q002"] and manifest["reviewed_only"] is True
    assert (run_dir / "questions" / "Q001.txt").read_text("utf-8").strip().startswith("접속기록")

    invoke("eval", "prepare", "--dataset", dataset, "--run-dir", run_dir, "--include-unreviewed")
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["ids"] == ["Q001", "Q002", "Q003"]


def test_prepare_fails_without_reviewed_questions(tmp_path):
    path = tmp_path / "d.jsonl"
    path.write_text('{"id": "Q1", "question": "x", "scope": "out", "category": "c"}', "utf-8")
    result, out = invoke("eval", "prepare", "--dataset", path, "--run-dir", tmp_path / "r")
    assert result.exit_code == 1 and "reviewed" in out


def test_run_requires_prepare(tmp_path):
    result, out = invoke("eval", "run", "--mode", "system", "--run-dir", tmp_path / "none")
    assert result.exit_code == 1 and "prepare" in out


def test_run_reports_rate_limit_with_exit_code_2(tmp_path, dataset, monkeypatch):
    run_dir = tmp_path / "run"
    invoke("eval", "prepare", "--dataset", dataset, "--run-dir", run_dir)
    monkeypatch.setattr(runner, "claude_version", lambda: "test")
    monkeypatch.setattr(
        runner, "run_batch",
        lambda *a, **k: runner.BatchResult(rate_limited=True, remaining=2, errors=["Q001: 한도"]),
    )  # fmt: skip
    result, out = invoke("eval", "run", "--mode", "system", "--run-dir", run_dir)
    assert result.exit_code == 2 and "이어서" in out


def test_manual_import_and_score_end_to_end(tmp_path, dataset, db_file):
    run_dir = tmp_path / "run"
    invoke("eval", "prepare", "--dataset", dataset, "--run-dir", run_dir)

    good = {"answer": "1년 이상 보관", "status": "answered", "confidence": "high",
            "citations": [{"key": "SAFE:8:1::", "law_name": SAFE_NAME, "quote": QUOTE}]}  # fmt: skip
    nf = {"answer": "확인 불가", "citations": [], "status": "not_found"}
    wrong = {"answer": "연차는 15일", "citations": [], "status": "answered"}
    for qid, mode, body in (("Q001", "system", good), ("Q002", "system", nf),
                            ("Q001", "baseline", good), ("Q002", "baseline", wrong)):  # fmt: skip
        f = tmp_path / f"{qid}-{mode}.json"
        f.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        result, out = invoke(
            "eval", "import", qid, "--mode", mode, "--file", f, "--run-dir", run_dir
        )
        assert result.exit_code == 0, out

    report_path = tmp_path / "result.md"
    result, out = invoke("eval", "score", run_dir, "--db", db_file, "--out", report_path)
    assert result.exit_code == 0, out
    report = report_path.read_text(encoding="utf-8")
    assert "LexGuard (MCP 연결)" in report and "Baseline (도구 없음)" in report
    assert "법률 자문이 아닙니다" in report
    assert "범위 밖 질문인데 답변함" in report  # baseline의 오답 사례
    assert "verify_citations 호출률" not in report  # 수동 응답에는 도구 호출 기록이 없다
    assert (
        "| 범위 밖 |" not in report.split("## 오답 사례")[0].split("## 카테고리별")[1]
    )  # 빈 행 제외
    data = json.loads(report_path.with_suffix(".json").read_text(encoding="utf-8"))
    assert data["metrics"]["system"]["not_found_appropriateness"] == 1.0
    assert data["metrics"]["baseline"]["not_found_appropriateness"] == 0.0
    assert data["metrics"]["system"]["answer_accuracy"] == 1.0


def test_import_rejects_unknown_question_and_empty_text(tmp_path, dataset):
    run_dir = tmp_path / "run"
    invoke("eval", "prepare", "--dataset", dataset, "--run-dir", run_dir)
    empty = tmp_path / "e.txt"
    empty.write_text("  ", encoding="utf-8")
    result, _ = invoke("eval", "import", "Q999", "--mode", "system", "--file", empty,
                       "--run-dir", run_dir)  # fmt: skip
    assert result.exit_code == 1
    result, out = invoke("eval", "import", "Q001", "--mode", "system", "--file", empty,
                         "--run-dir", run_dir)  # fmt: skip
    assert result.exit_code == 1 and "비어" in out


def test_score_without_responses_fails(tmp_path, dataset, db_file):
    run_dir = tmp_path / "run"
    invoke("eval", "prepare", "--dataset", dataset, "--run-dir", run_dir)
    result, out = invoke("eval", "score", run_dir, "--db", db_file)
    assert result.exit_code == 1 and "채점할 응답이 없습니다" in out


def test_record_import_in_manual_mode_marks_source(tmp_path):
    rec = RunRecord(id="Q1", mode="system", question="q", source="manual")
    assert rec.source == "manual"


def test_check_validates_acceptable_keys(tmp_path, db_file):
    def line(**kw):
        row = {"id": "Q1", "question": "x", "scope": "in", "category": "c",
               "expected_keys": ["SAFE:8:1::"], "expected_answer_contains": ["1년"]}  # fmt: skip
        return json.dumps({**row, **kw}, ensure_ascii=False)

    bad = tmp_path / "bad.jsonl"
    bad.write_text(line(acceptable_keys=["SAFE:99:::"]), encoding="utf-8")
    result, out = invoke("eval", "check", "--dataset", bad, "--db", db_file)
    assert result.exit_code == 1 and "허용 키 SAFE:99:::가 현행 DB에 없습니다" in out

    out_scope = tmp_path / "out.jsonl"
    out_scope.write_text(
        line(scope="out", expected_keys=[], expected_answer_contains=[],
             acceptable_keys=["SAFE:8:1::"]),
        encoding="utf-8",
    )  # fmt: skip
    result, out = invoke("eval", "check", "--dataset", out_scope, "--db", db_file)
    assert result.exit_code == 1 and "허용 키" in out
