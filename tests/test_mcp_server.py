import json
import os
import subprocess
import sys

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from lexguard.audit import AuditLog
from lexguard.mcp_server import build_server
from lexguard.parser.admrul import parse_admrul
from lexguard.parser.law import parse_law
from lexguard.service import LexGuardService
from lexguard.store import Store
from tests.conftest import ALIASES

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")


def run(coro_fn):
    return anyio.run(coro_fn)


@pytest.fixture
def audit_path(tmp_path):
    return tmp_path / "audit.jsonl"


@pytest.fixture
def server(loaded_store, audit_path):
    return build_server(LexGuardService(loaded_store, ALIASES), AuditLog(audit_path))


def test_tools_and_prompt_are_registered(server):
    async def main():
        async with create_connected_server_and_client_session(server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            prompts = (await client.list_prompts()).prompts
            return tools, prompts

    tools, prompts = run(main)
    assert set(tools) == {"search_law", "get_article", "verify_citations"}
    assert all(t.annotations.readOnlyHint for t in tools.values())
    assert "반드시 호출" in tools["verify_citations"].description
    assert {p.name for p in prompts} == {"law_qa", "requirement_draft"}


def test_prompt_returns_rules_with_question(server):
    async def main():
        async with create_connected_server_and_client_session(server) as client:
            return await client.get_prompt("law_qa", {"question": "접속기록 보관 기간?"})

    result = run(main)
    text = result.messages[0].content.text
    assert "verify_citations" in text
    assert text.rstrip().endswith("접속기록 보관 기간?")


def test_tool_calls_return_structured_results_and_write_audit_log(server, audit_path):
    async def main():
        async with create_connected_server_and_client_session(server) as client:
            found = await client.call_tool("get_article", {"law_name": "개보법", "article": "29"})
            hits = await client.call_tool("search_law", {"query": "근로기준법 연차 일수"})
            quote = "접속기록을 1년 이상 보관"
            cite = {"key": "SAFE:8:1::", "quote": quote}
            verified = await client.call_tool("verify_citations", {"citations": [cite]})
            return found, hits, verified

    found, hits, verified = run(main)
    assert not found.isError
    assert found.structuredContent["status"] == "found"
    assert hits.structuredContent["unsupported_laws"] == ["근로기준법"]
    assert verified.structuredContent["valid_count"] == 1

    lines = [json.loads(x) for x in audit_path.read_text(encoding="utf-8").splitlines()]
    assert [e["tool"] for e in lines] == ["get_article", "search_law", "verify_citations"]
    assert "접속기록을 1년" not in audit_path.read_text(encoding="utf-8")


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


def _command(db_file):
    code = "from lexguard.cli import app; app()"
    return [sys.executable, "-c", code, "serve", "--db", str(db_file), "--no-semantic"]


def test_stdio_server_speaks_only_protocol_on_stdout(db_file, tmp_path):
    """실제로 서버를 띄워 첫 응답 줄이 JSON-RPC인지, 도구 호출이 되는지 확인한다."""
    env = {**os.environ, "LEXGUARD_AUDIT_LOG": str(tmp_path / "a.jsonl"), "PYTHONUTF8": "1"}
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
    }
    proc = subprocess.Popen(
        _command(db_file),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        text=True,
        encoding="utf-8",
    )
    try:
        proc.stdin.write(json.dumps(init) + "\n")
        proc.stdin.flush()
        first = json.loads(proc.stdout.readline())
        assert first["id"] == 1
        assert first["result"]["serverInfo"]["name"] == "lexguard"
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_stdio_server_end_to_end(db_file, tmp_path):
    audit = tmp_path / "a.jsonl"
    params = StdioServerParameters(
        command=_command(db_file)[0],
        args=_command(db_file)[1:],
        env={**os.environ, "LEXGUARD_AUDIT_LOG": str(audit), "PYTHONUTF8": "1"},
    )

    async def main():
        with anyio.fail_after(60):
            async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool(
                    "get_article", {"law_name": "개인정보 보호법", "article": "29"}
                )

    result = run(main)
    assert result.structuredContent["status"] == "found"
    assert json.loads(audit.read_text(encoding="utf-8").splitlines()[0])["tool"] == "get_article"
