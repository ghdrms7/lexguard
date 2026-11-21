"""개정 모니터링(M6): 구버전 수집, 버전 비교, 영향 요건, MCP 도구, CLI."""

from datetime import date
from pathlib import Path

import anyio
import httpx
import pytest
import respx
import yaml
from mcp.shared.memory import create_connected_server_and_client_session
from typer.testing import CliRunner

from lexguard.audit import AuditLog
from lexguard.cli import app
from lexguard.collector.client import BASE_URL, LawApiClient, SearchHit
from lexguard.collector.history import collect_history, pick_versions, refresh_law
from lexguard.config import LawSpec
from lexguard.mcp_server import build_server
from lexguard.parser.models import ParsedDoc, Unit
from lexguard.service import LexGuardService
from lexguard.store import Store
from lexguard.watcher.diff import (
    ADDED,
    MARK_ONLY,
    MODIFIED,
    REMOVED,
    diff_versions,
    strip_marks,
    text_ops,
)
from lexguard.watcher.service import AmendmentService
from tests.conftest import ALIASES, read_fixture

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")
cli = CliRunner()
SEARCH = f"{BASE_URL}/lawSearch.do"
SERVICE = f"{BASE_URL}/lawService.do"
PIPA = LawSpec("개인정보 보호법", "PIPA", "law", 1)
SAFE = LawSpec("개인정보의 안전성 확보조치 기준", "SAFE", "admrul", 1)


def unit(article, text, para="", item="", title="접속기록"):
    return Unit(article, title, para, item, "", text)


def save(store, effective, units, *, current, code="PIPA", name="개인정보 보호법"):
    doc = ParsedDoc("1", name, "2025-01-01", effective, units)
    store.save_version(
        doc, law_code=code, law_kind="law", version_id=effective, source_url="u", is_current=current
    )


# 가상 법령: 2025-01-01(연혁) → 2026-01-01(현행) → 2027-01-01(시행예정)
V1 = [
    unit("8", "제8조(보관)", title="보관"),
    unit("8", "① 접속기록을 6개월 이상 보관하여야 한다. <개정 2024.1.1>", para="1", title="보관"),
    unit("9", "① 폐기한다.", para="1", title="폐기"),
]
V2 = [
    unit("8", "제8조(보관)", title="보관"),
    unit("8", "① 접속기록을 1년 이상 보관하여야 한다. <개정 2025.12.1>", para="1", title="보관"),
    unit("10", "① 신설 조문이다.", para="1", title="신설"),
]
V3 = [
    unit("8", "제8조(보관)", title="보관"),
    unit("8", "① 접속기록을 1년 이상 보관하여야 한다. <개정 2026.12.1>", para="1", title="보관"),
    unit("10", "① 신설 조문이다. 다만 예외가 있다.", para="1", title="신설"),
]


@pytest.fixture
def store():
    s = Store(":memory:")
    save(s, "2025-01-01", V1, current=False)
    save(s, "2026-01-01", V2, current=True)
    save(s, "2027-01-01", V3, current=False)
    yield s
    s.close()


REQS = [
    {
        "req_id": "REQ-PIPA-008-01",
        "source_keys": ["PIPA:8:1::"],
        "source_effective_date": "2025-01-01",
        "title": "접속기록 보관",
        "requirement_text": "접속기록을 1년 이상 보관",
        "check_point": "접속기록 보관 기간이 1년 이상인가",
        "category": "접속기록",
        "applies_to": "모든 개인정보처리자",
        "reviewed": True,
    },
    {
        "req_id": "REQ-PIPA-010-01",
        "source_keys": ["PIPA:10:1::"],
        "source_effective_date": "2027-01-01",
        "title": "신설 조문",
        "requirement_text": "신설 조문을 따른다",
        "check_point": "신설 조문이 있는가",
        "category": "기타",
        "applies_to": "모든 개인정보처리자",
    },
    {
        "req_id": "REQ-PIPA-099-01",
        "source_keys": ["PIPA:99:1::"],
        "title": "관계없는 요건",
        "requirement_text": "관계없음",
        "check_point": "관계없음",
        "category": "기타",
        "applies_to": "모든 개인정보처리자",
    },
]


@pytest.fixture
def req_dir(tmp_path):
    d = tmp_path / "req"
    d.mkdir()
    (d / "a.yaml").write_text(
        yaml.safe_dump({"requirements": REQS}, allow_unicode=True), encoding="utf-8"
    )
    return d


@pytest.fixture
def watcher(store, req_dir, tmp_path):
    return AmendmentService(store, ALIASES, req_dir, tmp_path / "reports", today=date(2026, 6, 1))


# ---- diff -----------------------------------------------------------------------------


def test_strip_marks_removes_amendment_notes_only():
    assert strip_marks("① 보관한다. <개정 2024.1.1>  [본조신설 2020.2.4]") == "① 보관한다."
    assert strip_marks("<개정 2024.1.1>의 내용") == "의 내용"  # 본문은 남긴다


def test_text_ops_report_only_changed_spans():
    ops = text_ops("접속기록을 6개월 이상 보관", "접속기록을 1년 이상 보관")
    assert ops == [{"tag": "변경", "old": "6개월", "new": "1년"}]
    assert text_ops("같다 <개정 2024.1.1>", "같다 <개정 2025.1.1>") == []  # 표기 차이는 무시


def test_diff_versions_classifies_added_removed_modified(store):
    by_key = {c.key: c for c in diff_versions(store, "PIPA", "2025-01-01", "2026-01-01")}
    assert by_key["PIPA:8:1::"].kind == MODIFIED
    assert by_key["PIPA:10:1::"].kind == ADDED and by_key["PIPA:10:1::"].old_text == ""
    assert by_key["PIPA:9:1::"].kind == REMOVED and by_key["PIPA:9:1::"].new_text == ""
    assert "PIPA:8:::" not in by_key  # 변하지 않은 조 제목은 변경이 아니다


def test_diff_marks_notation_only_change_as_not_substantive(store):
    changes = diff_versions(store, "PIPA", "2026-01-01", "2027-01-01")
    by_key = {c.key: c for c in changes}
    assert by_key["PIPA:8:1::"].kind == MARK_ONLY and not by_key["PIPA:8:1::"].substantive
    assert by_key["PIPA:10:1::"].kind == MODIFIED


# ---- 서비스: 이력 ---------------------------------------------------------------------


def test_versions_have_status_relative_to_current(watcher):
    statuses = {v["effective_date"]: v["status"] for v in watcher.versions("PIPA")}
    assert statuses == {"2025-01-01": "연혁", "2026-01-01": "현행", "2027-01-01": "시행예정"}


def test_history_for_article_returns_old_and_new_text(watcher):
    r = watcher.get_amendment_history("개보법", "8")
    assert r["status"] == "ok" and r["law_name"] == "개인정보 보호법"
    assert [(c["from"], c["to"]) for c in r["changes"]] == [("2025-01-01", "2026-01-01")]
    u = r["changes"][0]["units"][0]
    assert "6개월" in u["old_text"] and "1년" in u["new_text"]
    assert u["diff"] == [{"tag": "변경", "old": "6개월", "new": "1년"}]
    assert "검토 보조 자료" in r["disclaimer"]


def test_history_without_article_lists_changed_article_numbers(watcher):
    r = watcher.get_amendment_history("개인정보 보호법")
    first = r["changes"][0]
    assert first["articles"] == ["8", "9", "10"] and "units" not in first


def test_history_notes_when_only_one_version_or_unknown_law(store, req_dir, tmp_path):
    save(store, "2026-07-01", [unit("1", "제1조")], current=True, code="SAFE", name="고시")
    w = AmendmentService(store, {}, req_dir, tmp_path)
    r = w.get_amendment_history("고시")
    assert r["changes"] == [] and "하나뿐" in r["note"]
    assert w.get_amendment_history("없는 법")["status"] == "error"
    assert w.get_amendment_history("개인정보 보호법", "가나다")["status"] == "error"


# ---- 서비스: watch --------------------------------------------------------------------


def test_watch_maps_changes_to_requirements(watcher):
    r = watcher.watch_amendments(since="2025-06-01", save=False)
    first, second = r["transitions"]
    assert (first["from"], first["to"], first["upcoming"]) == ("2025-01-01", "2026-01-01", False)
    assert second["upcoming"] is True
    ids = {x["req_id"] for x in first["impacted_requirements"]}
    assert ids == {"REQ-PIPA-008-01", "REQ-PIPA-010-01"}  # 99조 요건은 영향 없음
    by_id = {x["req_id"]: x for x in first["impacted_requirements"]}
    assert by_id["REQ-PIPA-008-01"]["needs_recheck"] is True  # 작성 기준 2025-01-01 < 2026-01-01
    assert by_id["REQ-PIPA-008-01"]["reviewed"] is True
    assert by_id["REQ-PIPA-010-01"]["reviewed"] is False
    # 표기만 바뀐 8조 1항은 2027 전환에서 영향 요건이 아니다
    assert [x["req_id"] for x in second["impacted_requirements"]] == ["REQ-PIPA-010-01"]
    assert by_id["REQ-PIPA-010-01"]["needs_recheck"] is False  # 기준일이 새 버전과 같거나 늦다
    assert second["counts"]["표기만 변경"] == 1


def test_watch_lists_changes_without_any_requirement(watcher):
    first = watcher.watch_amendments(since="2025-06-01", save=False)["transitions"][0]
    assert first["unmapped_total"] == 1  # 삭제된 9조 1항
    assert first["unmapped_changes"][0]["key"] == "PIPA:9:1::"


def test_watch_since_filters_by_new_version_date(watcher):
    r = watcher.watch_amendments(since="2026-06-01", save=False)
    assert [t["to"] for t in r["transitions"]] == ["2027-01-01"]  # 시행예정은 항상 대상
    none = watcher.watch_amendments(since="2027-06-01", save=False)
    assert none["transitions"] == [] and "없" in none["message"]


def test_watch_default_since_is_thirty_days_before_today(watcher):
    assert watcher.watch_amendments(save=False)["since"] == "2026-05-02"


def test_watch_with_guideline_adds_candidate_clauses_but_no_text(watcher, tmp_path):
    doc = tmp_path / "plan.md"
    doc.write_text("## 제1조(보관)\n접속기록을 보관한다.\n\n## 제2조(식당)\n식당 안내.\n", "utf-8")
    r = watcher.watch_amendments(since="2025-06-01", guideline=str(doc), save=False)
    item = next(
        x for x in r["transitions"][0]["impacted_requirements"] if x["req_id"] == "REQ-PIPA-008-01"
    )
    assert item["guideline_candidates"][0]["label"] == "제1조(보관)"
    assert "식당 안내" not in str(r)  # 후보 조항의 본문은 싣지 않는다


def test_watch_rejects_bad_inputs(watcher, tmp_path):
    assert watcher.watch_amendments(since="어제")["status"] == "error"
    assert watcher.watch_amendments(guideline=str(tmp_path / "x.docx"))["status"] == "error"


def test_report_has_disclaimer_date_and_is_never_overwritten(watcher, tmp_path):
    first = watcher.watch_amendments(since="2025-06-01")
    second = watcher.watch_amendments(since="2025-06-01")
    p1, p2 = first["report_path"], second["report_path"]
    assert p1 != p2 and p1.endswith("amendment_20260601.md") and p2.endswith("_2.md")
    text = Path(p1).read_text(encoding="utf-8")
    assert "법률 자문이 아닙니다" in text and "기준일: 2026-06-01" in text
    assert "REQ-PIPA-008-01" in text and "재확인 필요" in text and "미검토" in text
    assert "(시행예정)" in text and "6개월" in text


def test_report_for_no_changes_still_has_disclaimer(watcher):
    r = watcher.watch_amendments(since="2030-01-01")
    assert "법률 자문이 아닙니다" in Path(r["report_path"]).read_text(encoding="utf-8")


# ---- 수집 -----------------------------------------------------------------------------


@pytest.fixture
def api_client():
    c = LawApiClient("secret-oc", sleep=lambda _s: None)
    yield c
    c.close()


def hit(status, date_, name="개인정보 보호법", mst="1"):
    return SearchHit("1", mst, name, status, date_)


def test_pick_versions_takes_current_recent_past_and_all_upcoming():
    hits = [
        hit("연혁", "20240315"), hit("연혁", "20250313"), hit("연혁", "20251002"),
        hit("현행", "20260911"), hit("시행예정", "20270309"), hit("시행예정", "20270701"),
        hit("연혁", "20210115", name="개인정보 보호법 시행규칙"),
        hit("연혁", "20251002"),  # 같은 시행일 중복
    ]  # fmt: skip
    got = pick_versions(PIPA, hits, keep=3)
    assert [h.effective_date for h in got] == [
        "20250313", "20251002", "20260911", "20270309", "20270701",
    ]  # fmt: skip
    assert [h.effective_date for h in pick_versions(PIPA, hits, keep=1)] == [
        "20260911", "20270309", "20270701",
    ]  # fmt: skip


def test_pick_versions_requires_a_current_version():
    from lexguard.collector.client import CollectorError

    with pytest.raises(CollectorError, match="현행"):
        pick_versions(PIPA, [hit("연혁", "20250313")])


@respx.mock
def test_search_versions_and_fetch_body_at_send_eflaw_parameters(api_client, law_body):
    respx.get(SEARCH).respond(text=read_fixture("eflaw_list_pipa.xml"))
    hits = api_client.search_versions("개인정보 보호법")
    assert {h.status for h in hits} == {"현행", "연혁", "시행예정"}
    req = respx.calls.last.request
    assert req.url.params["target"] == "eflaw" and req.url.params["nw"] == "1,2,3"
    respx.get(SERVICE).respond(text=law_body)
    api_client.fetch_body_at("283839", "20260911")
    p = respx.calls.last.request.url.params
    assert (p["target"], p["MST"], p["efYd"]) == ("eflaw", "283839", "20260911")


def body_for(law_body: str, yyyymmdd: str) -> str:
    """발췌 본문의 시행일만 바꿔 다른 시행일 버전처럼 쓴다."""
    return law_body.replace("<시행일자>20260911</시행일자>", f"<시행일자>{yyyymmdd}</시행일자>", 1)


def serve_versions(law_body):
    """eflaw 목록과, 요청한 efYd에 맞는 본문을 돌려주는 가짜 API."""
    respx.get(SEARCH).respond(text=read_fixture("eflaw_list_pipa.xml"))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body_for(law_body, request.url.params["efYd"]))

    respx.get(SERVICE).mock(side_effect=handler)


@respx.mock
def test_collect_history_saves_versions_and_marks_only_current(
    api_client, store, tmp_path, law_body
):
    serve_versions(law_body)
    fresh = Store(":memory:")
    r = collect_history(PIPA, api_client, fresh, tmp_path, keep=3)
    assert r.saved == ["2025-03-13", "2025-10-02", "2026-09-11", "2027-03-09", "2027-07-01"]
    assert r.upcoming == ["2027-03-09", "2027-07-01"]
    rows = fresh.conn.execute(
        "SELECT DISTINCT effective_date, is_current FROM articles ORDER BY effective_date"
    ).fetchall()
    assert [(x[0], x[1]) for x in rows if x[1]] == [("2026-09-11", 1)]
    assert fresh.active_versions() == {"PIPA": "2026-09-11"}
    assert fresh.active_versions(as_of="2025-12-31") == {"PIPA": "2025-10-02"}  # 실제 구버전 as_of
    assert (tmp_path / "개인정보 보호법" / "2025-10-02.xml").exists()
    fresh.close()


@respx.mock
def test_collect_history_rejects_body_with_different_effective_date(api_client, law_body, tmp_path):
    from lexguard.collector.client import CollectorError

    respx.get(SEARCH).respond(text=read_fixture("eflaw_list_pipa.xml"))
    respx.get(SERVICE).respond(text=law_body)  # 항상 2026-09-11 본문
    with pytest.raises(CollectorError, match="다릅니다"):
        collect_history(PIPA, api_client, Store(":memory:"), tmp_path)


def test_collect_history_skips_admrul(api_client, tmp_path):
    r = collect_history(SAFE, api_client, Store(":memory:"), tmp_path)
    assert r.saved == [] and "이력" in r.skipped_reason


@respx.mock
def test_refresh_law_collects_only_when_something_changed(api_client, tmp_path, law_body):
    serve_versions(law_body)
    fresh = Store(":memory:")
    first = refresh_law(PIPA, api_client, fresh, tmp_path)
    assert first.changed and "2027-07-01" in first.new_dates
    calls = len(respx.calls)
    again = refresh_law(PIPA, api_client, fresh, tmp_path)
    assert not again.changed and len(respx.calls) == calls + 1  # 목록 조회 한 번뿐
    # 시행예정 버전이 현행이 되는 날: 저장된 날짜는 같아도 현행 표시가 바뀌어야 한다
    fresh.conn.execute("UPDATE articles SET is_current = 0 WHERE effective_date <> '2025-03-13'")
    fresh.conn.execute("UPDATE articles SET is_current = 1 WHERE effective_date = '2025-03-13'")
    fixed = refresh_law(PIPA, api_client, fresh, tmp_path)
    assert fixed.changed and fresh.active_versions() == {"PIPA": "2026-09-11"}
    fresh.close()


# ---- MCP · CLI ------------------------------------------------------------------------


def test_watcher_tools_work_through_mcp_and_audit_log_is_minimal(store, req_dir, tmp_path):
    service = LexGuardService(store, ALIASES)
    watcher = AmendmentService(store, ALIASES, req_dir, tmp_path / "r", lock=service.lock,
                               today=date(2026, 6, 1))  # fmt: skip
    audit_path = tmp_path / "audit.jsonl"
    server = build_server(service, AuditLog(audit_path), watcher=watcher)

    async def main():
        async with create_connected_server_and_client_session(server) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            hist = await client.call_tool(
                "get_amendment_history", {"law_name": "개보법", "article": "8"}
            )
            watch = await client.call_tool("watch_amendments", {"since": "2025-06-01"})
            return tools, hist, watch

    tools, hist, watch = anyio.run(main)
    assert set(tools) == {
        "search_law", "get_article", "verify_citations", "get_amendment_history",
        "watch_amendments",
    }  # fmt: skip
    assert tools["get_amendment_history"].annotations.readOnlyHint is True
    assert tools["watch_amendments"].annotations.readOnlyHint is False
    assert hist.structuredContent["status"] == "ok"
    assert watch.structuredContent["transitions"]
    log = audit_path.read_text(encoding="utf-8")
    assert "get_amendment_history" in log and "watch_amendments" in log
    assert "접속기록을 1년" not in log  # 조문 원문은 로그에 남기지 않는다


def test_cli_watch_without_refresh_writes_report(tmp_path, store, req_dir, monkeypatch):
    db = tmp_path / "w.db"
    disk = Store(db)
    save(disk, "2025-01-01", V1, current=False)
    save(disk, "2026-01-01", V2, current=True)
    disk.close()
    out = cli.invoke(
        app,
        ["watch", "--no-refresh", "--since", "2025-06-01", "--db", str(db),
         "--req-dir", str(req_dir), "--out-dir", str(tmp_path / "rep")],
    )  # fmt: skip
    assert out.exit_code == 0, out.output
    assert "amendment_" in out.output and list((tmp_path / "rep").glob("amendment_*.md"))
    bad = cli.invoke(app, ["watch", "--no-refresh", "--since", "어제", "--db", str(db)])
    assert bad.exit_code == 1
