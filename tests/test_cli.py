import json
from pathlib import Path

import pytest
import respx
from typer.testing import CliRunner

from lexguard import __version__
from lexguard.cli import app, parse_article_arg
from lexguard.collector.client import BASE_URL
from lexguard.config import LAWS_CONFIG, LawSpec, load_laws
from lexguard.parser.law import parse_law
from lexguard.store import Store
from tests.conftest import read_fixture

runner = CliRunner()


def test_help():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "LexGuard" in result.output


def test_version():
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_laws_config_phase1():
    laws = load_laws(LAWS_CONFIG)
    assert [s.code for s in laws if s.phase == 1] == ["PIPA", "PIPA-DEC", "SAFE"]
    assert {s.kind for s in laws} <= {"law", "admrul"}
    assert len({s.code for s in laws}) == len(laws)


@pytest.mark.parametrize(
    "raw,expected",
    [("29", "29"), ("제29조", "29"), ("7의2", "7-2"), ("7-2", "7-2"), ("제7조의2", "7-2")],
)
def test_parse_article_arg(raw, expected):
    assert parse_article_arg(raw) == expected


@pytest.fixture
def db(tmp_path: Path, law_body) -> Path:
    path = tmp_path / "t.db"
    store = Store(path)
    store.save_version(
        parse_law(law_body), law_code="PIPA", law_kind="law", version_id="1", source_url="u"
    )
    store.close()
    return path


def test_show_prints_article_with_disclaimer(db):
    result = runner.invoke(app, ["show", "개인정보 보호법", "29", "--db", str(db)])
    assert result.exit_code == 0
    assert "제29조(안전조치의무)" in result.output
    assert "법률 자문이 아닙니다" in result.output
    assert "기준일: 2026-09-11" in result.output


def test_show_accepts_alias_and_branch_article(db):
    result = runner.invoke(app, ["show", "개보법", "7의2", "--db", str(db)])
    assert result.exit_code == 0
    assert "보호위원회의 구성 등" in result.output


def test_show_single_paragraph(db):
    result = runner.invoke(app, ["show", "개보법", "7-2", "-p", "3", "--db", str(db)])
    assert result.exit_code == 0
    assert "③ 위원장과 부위원장은" in result.output
    assert "① 보호위원회는" not in result.output


def test_show_missing_article_says_not_found(db):
    result = runner.invoke(app, ["show", "개인정보 보호법", "999", "--db", str(db)])
    assert result.exit_code == 1
    assert "확인 불가" in result.output


@respx.mock
def test_collect_command(tmp_path, monkeypatch):
    monkeypatch.setattr("lexguard.cli.get_law_oc", lambda: "oc")
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.setattr(
        "lexguard.cli.load_laws", lambda: [LawSpec("개인정보 보호법", "PIPA", "law", 1)]
    )
    respx.get(f"{BASE_URL}/lawSearch.do").respond(text=read_fixture("law_list_pipa.xml"))
    respx.get(f"{BASE_URL}/lawService.do").respond(text=read_fixture("law_body_excerpt.xml"))
    db, raw = tmp_path / "c.db", tmp_path / "raw"

    result = runner.invoke(app, ["collect", "--phase", "1", "--db", str(db), "--raw-dir", str(raw)])

    assert result.exit_code == 0, result.output
    assert "[완료] 개인정보 보호법" in result.output
    assert (raw / "개인정보 보호법" / "2026-09-11.xml").exists()


def test_collect_unknown_phase_fails(tmp_path):
    result = runner.invoke(app, ["collect", "--phase", "99", "--db", str(tmp_path / "x.db")])
    assert result.exit_code == 1


def test_search_command_reference_lookup(db):
    result = runner.invoke(app, ["search", "개보법 제29조", "--no-semantic", "--db", str(db)])
    assert result.exit_code == 0
    assert "PIPA:29:::" in result.output
    assert "법률 자문이 아닙니다" in result.output


def test_search_command_json_and_not_found(db):
    ok = runner.invoke(app, ["search", "개보법 제29조", "--no-semantic", "--json", "--db", str(db)])
    assert json.loads(ok.output)[0]["key"] == "PIPA:29:::"
    miss = runner.invoke(app, ["search", "근로기준법 연차휴가", "--no-semantic", "--db", str(db)])
    assert miss.exit_code == 0
    assert "확인 불가" in miss.output


def _write_citations(tmp_path, citations, wrap=False):
    path = tmp_path / "citations.json"
    path.write_text(
        json.dumps({"citations": citations} if wrap else citations, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


GOOD_CITATION = {
    "key": "PIPA:29:::",
    "law_name": "개인정보 보호법",
    "article": "제29조",
    "effective_date": "2026-09-11",
    "quote": "개인정보처리자는 개인정보가 유출등이 되지 아니하도록",
}


def test_verify_command_all_valid(db, tmp_path):
    path = _write_citations(tmp_path, [GOOD_CITATION], wrap=True)
    result = runner.invoke(app, ["verify", str(path), "--db", str(db)])
    assert result.exit_code == 0
    assert "[OK  ] PIPA:29:::" in result.output


def test_verify_command_fails_on_invalid_citation(db, tmp_path):
    bad = {**GOOD_CITATION, "quote": "존재하지 않는 문장"}
    path = _write_citations(tmp_path, [GOOD_CITATION, bad])
    result = runner.invoke(app, ["verify", str(path), "--json", "--db", str(db)])
    assert result.exit_code == 1
    report = json.loads(result.output)
    assert [r["valid"] for r in report["results"]] == [True, False]


def test_show_nonexistent_paragraph_says_not_found(db):
    result = runner.invoke(app, ["show", "개보법", "7-2", "-p", "9", "--db", str(db)])
    assert result.exit_code == 1
    assert "확인 불가" in result.output


def test_configured_laws_are_consistent():
    """laws.yaml만으로 법령을 늘리므로: 코드·이름 중복이 없고, 모든 약칭이 등록된 법령을 가리킨다."""
    from lexguard.config import load_aliases, load_laws

    laws = load_laws()
    assert len({s.code for s in laws}) == len(laws) and len({s.name for s in laws}) == len(laws)
    assert {s.phase for s in laws} == {1, 2, 3}
    assert all(s.kind in ("law", "admrul") for s in laws)
    names = {s.name for s in laws}
    assert set(load_aliases().values()) <= names
    assert {"전금법", "신정법", "망법", "위치정보법", "전감규"} <= set(load_aliases())
