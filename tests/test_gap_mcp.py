import json
from datetime import date
from pathlib import Path

import anyio
import pytest
import yaml
from mcp.shared.memory import create_connected_server_and_client_session
from typer.testing import CliRunner

from lexguard.audit import AuditLog
from lexguard.cli import app
from lexguard.gap.service import GapService
from lexguard.mcp_server import build_server
from lexguard.prompts import GAP_REVIEW_VERSION, load_prompt, render_gap_review
from lexguard.service import LexGuardService
from tests.conftest import ALIASES
from tests.test_gap_service import DOC, REQUIREMENTS, SAFE_8_1, good_judgments

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")
ROOT = Path(__file__).resolve().parent.parent
cli = CliRunner()


@pytest.fixture
def paths(tmp_path):
    req_dir = tmp_path / "req"
    req_dir.mkdir()
    (req_dir / "a.yaml").write_text(
        yaml.safe_dump({"requirements": REQUIREMENTS}, allow_unicode=True), encoding="utf-8"
    )
    doc = tmp_path / "plan.md"
    doc.write_text(DOC, encoding="utf-8")
    return req_dir, doc


@pytest.fixture
def audit_path(tmp_path):
    return tmp_path / "audit.jsonl"


@pytest.fixture
def server(loaded_store, paths, tmp_path, audit_path):
    service = LexGuardService(loaded_store, ALIASES)
    gap = GapService(
        loaded_store, ALIASES, paths[0], tmp_path / "reports", lock=service.lock,
        today=lambda: date(2026, 11, 5),
    )  # fmt: skip
    return build_server(service, AuditLog(audit_path), gap)


def run(coro_fn):
    return anyio.run(coro_fn)


def test_gap_tools_and_prompt_are_registered(server):
    async def main():
        async with create_connected_server_and_client_session(server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            prompts = {p.name for p in (await client.list_prompts()).prompts}
            return tools, prompts

    tools, prompts = run(main)
    assert set(tools) == {
        "search_law", "get_article", "verify_citations", "get_gap_context", "save_gap_report",
    }  # fmt: skip
    assert tools["get_gap_context"].annotations.readOnlyHint is True
    save = tools["save_gap_report"].annotations
    assert save.readOnlyHint is False and save.destructiveHint is False  # 새 파일만 만든다
    assert prompts == {"law_qa", "requirement_draft", "gap_review"}


def test_gap_tools_work_through_mcp_and_audit_log_keeps_no_guideline_text(
    server, paths, audit_path
):
    doc = str(paths[1])

    async def main():
        async with create_connected_server_and_client_session(server) as client:
            context = await client.call_tool("get_gap_context", {"file_path": doc, "page_size": 2})
            saved = await client.call_tool(
                "save_gap_report",
                {"document": doc, "judgments": good_judgments(), "model": "claude-test"},
            )
            return context, saved

    context, saved = run(main)
    assert not context.isError and context.structuredContent["pages"] == 2
    assert saved.structuredContent["status"] == "saved"
    assert Path(saved.structuredContent["excel_path"]).exists()

    log = audit_path.read_text(encoding="utf-8")
    entries = [json.loads(line) for line in log.splitlines()]
    assert [e["tool"] for e in entries] == ["get_gap_context", "save_gap_report"]
    assert entries[0]["args"]["document"] == "plan.md"  # 경로 전체가 아니라 파일 이름만
    assert entries[0]["result"]["req_ids"] == ["REQ-SAFE-008-01", "REQ-SAFE-006-04"]
    assert entries[1]["result"]["counts"]["미충족"] == 2
    assert "6개월간 보관한다" not in log  # 지침 본문은 남기지 않는다
    assert "접속기록을 1년 이상" not in log and str(paths[1].parent) not in log


def test_server_without_gap_service_exposes_only_law_tools(loaded_store, audit_path):
    bare = build_server(LexGuardService(loaded_store, ALIASES), AuditLog(audit_path))

    async def main():
        async with create_connected_server_and_client_session(bare) as client:
            return {t.name for t in (await client.list_tools()).tools}

    assert run(main) == {"search_law", "get_article", "verify_citations"}


# ---- prompt / skill ----------------------------------------------------------------


def test_gap_review_prompt_contains_the_judging_rules():
    text = load_prompt("gap_review")
    assert GAP_REVIEW_VERSION in text.splitlines()[0]
    for required in (
        "get_gap_context", "save_gap_report", "충족", "부분충족", "미충족", "해당없음", "판정 누락",
        "검증 실패", "한 글자도 바꾸지 않고", "기억이나 일반 상식으로", "법률 자문이 아닙니다",
        "finalize=false", "finalize=true", "clauses",
    ):  # fmt: skip
        assert required in text, required
    for field in ("req_id", "verdict", "reason", "guideline", "clause_id", "law_citations", "quote",
                  "recommendation"):  # fmt: skip
        assert f'"{field}"' in text, field


def test_gap_review_render_appends_document_path():
    assert render_gap_review("  ") == load_prompt("gap_review")
    assert render_gap_review("samples/plan.md").endswith("## 분석할 지침 문서\n\nsamples/plan.md\n")


def test_gap_skill_body_matches_prompt():
    content = (ROOT / "skills" / "lexguard-gap-review" / "SKILL.md").read_text(encoding="utf-8")
    assert content.startswith("---\nname: lexguard-gap-review\n")
    front, body = content[4:].split("\n---\n\n", 1)
    assert "description:" in front
    assert body == load_prompt("gap_review")


# ---- CLI ---------------------------------------------------------------------------


@pytest.fixture
def db_file(tmp_path, law_body, admrul_body):
    from lexguard.parser.admrul import parse_admrul
    from lexguard.parser.law import parse_law
    from lexguard.store import Store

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


def test_gap_context_command_writes_candidate_table(paths, db_file, tmp_path):
    out = tmp_path / "ctx.md"
    result = cli.invoke(
        app,
        [
            "gap-context",
            str(paths[1]),
            "--db",
            str(db_file),
            "--req-dir",
            str(paths[0]),
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    text = out.read_text(encoding="utf-8")
    assert "판정은 포함하지 않는다" in text and "법률 자문이 아닙니다" in text
    assert "## REQ-SAFE-008-01" in text and "후보 C002" in text
    assert "(미검토 요건)" in text
    assert "식당 메뉴" not in text


def test_gap_context_command_fails_on_bad_document(db_file, paths, tmp_path):
    result = cli.invoke(
        app,
        ["gap-context", str(tmp_path / "x.pdf"), "--db", str(db_file), "--req-dir", str(paths[0])],
    )
    assert result.exit_code == 1


def test_gap_report_command_builds_excel_from_judgment_file(paths, db_file, tmp_path):
    judgments = tmp_path / "j.json"
    judgments.write_text(json.dumps({"judgments": good_judgments()}, ensure_ascii=False), "utf-8")
    result = cli.invoke(
        app,
        ["gap-report", str(paths[1]), str(judgments), "--db", str(db_file),
         "--req-dir", str(paths[0]), "--out-dir", str(tmp_path / "out"), "--model", "수동"],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert "미충족 2" in result.output and "충족 1" in result.output
    assert list((tmp_path / "out").glob("gap_plan_*.xlsx"))

    bad = tmp_path / "bad.json"
    bad.write_text(
        json.dumps([{**good_judgments()[0], "law_citations": [{**SAFE_8_1, "quote": "없는 말"}]}]),
        "utf-8",
    )
    result = cli.invoke(
        app,
        ["gap-report", str(paths[1]), str(bad), "--db", str(db_file),
         "--req-dir", str(paths[0]), "--out-dir", str(tmp_path / "out")],
    )  # fmt: skip
    assert "[검증 실패] REQ-SAFE-008-01" in result.output and "[판정 누락]" in result.output
