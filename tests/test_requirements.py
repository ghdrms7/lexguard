from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from lexguard.cli import app
from lexguard.requirements.models import Requirement, RequirementError, load_requirements
from lexguard.requirements.sheet import approve, build_sheet
from lexguard.requirements.validate import numeric_claims, validate

cli = CliRunner()
REPO_REQ_DIR = Path(__file__).resolve().parent.parent / "data" / "requirements"

GOOD = {
    "req_id": "REQ-SAFE-008-01",
    "source_keys": ["SAFE:8:1::"],
    "source_effective_date": "2026-07-01",
    "title": "접속기록의 최소 보관 기간",
    "requirement_text": "접속기록을 1년 이상 보관ㆍ관리하여야 한다.",
    "check_point": "지침의 접속기록 보관 기간이 1년 이상인가",
    "category": "접속기록",
    "applies_to": "모든 개인정보처리자",
    "reviewed": False,
}


def req(**kw) -> Requirement:
    from lexguard.requirements.models import parse_requirement

    return parse_requirement({**GOOD, **kw}, "t.yaml")


def write_yaml(directory, items, name="t.yaml", comment="# 주석은 보존된다\n"):
    lines = [comment + "requirements:"]
    for item in items:
        lines += [
            f"  - req_id: {item['req_id']}",
            f'    title: "{item["title"]}"',
            f"    reviewed: {'true' if item.get('reviewed') else 'false'}",
        ]
    (directory / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_numeric_claims_only_counts_numbers_with_units():
    text = "제8조 제1항에 따라 5만 명 이상, 1년 이상, 연 1회, 100만명, 72시간 이내"
    assert numeric_claims(text) == ["100만명", "1년", "1회", "5만명", "72시간"]
    assert numeric_claims("제30조의2제4항") == []


def test_validate_accepts_grounded_requirement(loaded_store):
    report = validate([req()], loaded_store)
    assert report.errors == [] and report.ok
    assert report.unreviewed == ["REQ-SAFE-008-01"]
    assert any("미검토 요건 1개" in w for w in report.warnings)


def test_validate_rejects_numbers_not_in_source(loaded_store):
    bad = req(requirement_text="접속기록을 5년 이상 보관하여야 한다.")
    report = validate([bad], loaded_store)
    assert not report.ok
    assert any("수치 '5년'" in e for e in report.errors)
    # 점검 포인트의 수치도 같은 규칙을 따른다
    report = validate([req(check_point="보관 기간이 10년 이상인가")], loaded_store)
    assert any("check_point" in e and "10년" in e for e in report.errors)


def test_validate_structural_errors(loaded_store):
    items = [
        req(),
        req(),  # req_id 중복
        req(req_id="BAD-1"),
        req(req_id="REQ-SAFE-009-01", source_keys=["SAFE:99:::"]),
        req(req_id="REQ-SAFE-009-02", source_keys=[]),
        req(req_id="REQ-SAFE-009-03", title="", source_effective_date=""),
    ]
    text = "\n".join(validate(items, loaded_store).errors)
    assert "REQ-SAFE-008-01: req_id가 중복됩니다" in text
    assert "BAD-1: req_id 형식이" in text
    assert "근거 키 SAFE:99:::가 현행 DB에 없습니다" in text
    assert "source_keys가 비어 있습니다" in text
    assert "'title'이(가) 비어 있습니다" in text
    assert "source_effective_date가 비어 있습니다" in text


def test_validate_warns_when_source_was_amended(loaded_store):
    report = validate([req(source_effective_date="2025-01-01")], loaded_store)
    assert report.ok
    # 기준일 버전이 DB에 없으면 비교하지 못했다고 알린다.
    assert any("2025-01-01" in w and "2026-07-01" in w and "비교하지 못했습니다" in w
               for w in report.warnings)  # fmt: skip


def _two_version_store(tmp_path, new_text):
    from lexguard.parser.models import ParsedDoc, Unit
    from lexguard.store import Store

    st = Store(tmp_path / "v.db")
    for date, text in (("2026-01-01", "① 문서로 하여야 한다."), ("2026-06-01", new_text)):
        doc = ParsedDoc("L", "가상법", "2025-12-01", date, [Unit("5", "", "1", "", "", text)])
        st.save_version(doc, law_code="X", law_kind="law", version_id=date, source_url="u",
                        is_current=date == "2026-06-01")  # fmt: skip
    return st


def test_amended_law_version_with_unchanged_article_is_not_warned(tmp_path):
    # 법령 시행일은 바뀌었지만 근거 조문 본문은 같다 → 요건은 그대로이므로 경고하지 않는다.
    st = _two_version_store(tmp_path, "① 문서로 하여야 한다.")
    r = req(source_keys=["X:5:1::"], source_effective_date="2026-01-01", reviewed=True,
            requirement_text="문서로 한다", check_point="문서가 있는가")  # fmt: skip
    report = validate([r], st)
    assert report.errors == [] and report.warnings == []


def test_warns_when_cited_article_text_changed(tmp_path):
    st = _two_version_store(tmp_path, "① 문서로 하여야 하며 3년 보관한다.")
    r = req(source_keys=["X:5:1::"], source_effective_date="2026-01-01", reviewed=True,
            requirement_text="문서로 한다", check_point="문서가 있는가")  # fmt: skip
    report = validate([r], st)
    assert any("바뀌었습니다: X:5:1::" in w for w in report.warnings)


def test_reviewed_requirements_are_not_warned(loaded_store):
    report = validate([req(reviewed=True)], loaded_store)
    assert report.unreviewed == [] and report.warnings == []


def test_load_requirements_reads_yaml_and_reports_format_errors(tmp_path):
    (tmp_path / "a.yaml").write_text(
        yaml.safe_dump({"requirements": [GOOD]}, allow_unicode=True), "utf-8"
    )
    (loaded,) = load_requirements(tmp_path)
    assert loaded.req_id == "REQ-SAFE-008-01" and loaded.origin == "a.yaml"
    assert "origin" not in loaded.to_dict()

    (tmp_path / "b.yaml").write_text("not_requirements: []\n", encoding="utf-8")
    with pytest.raises(RequirementError, match="b.yaml"):
        load_requirements(tmp_path)
    (tmp_path / "b.yaml").write_text("requirements: [", encoding="utf-8")
    with pytest.raises(RequirementError, match="YAML 오류"):
        load_requirements(tmp_path)


def test_sheet_shows_source_text_and_number_check(loaded_store):
    sheet = build_sheet([req(), req(req_id="REQ-SAFE-008-02", check_point="3개월마다 점검하는가")],
                        loaded_store, "2026-11-05")  # fmt: skip
    assert "법률 자문이 아닙니다" in sheet and "검토 완료 0 / 2" in sheet
    assert "접속기록을 1년 이상 보관" in sheet  # DB 원문
    assert "✔ 원문에 있음: 1년" in sheet
    assert "⚠ 원문에 없음: 3개월" in sheet
    assert "lexguard req approve" in sheet


def test_approve_flips_only_requested_and_keeps_comments(tmp_path):
    write_yaml(tmp_path, [
        {"req_id": "REQ-A-001-01", "title": "가"},
        {"req_id": "REQ-A-001-02", "title": "나"},
        {"req_id": "REQ-A-001-03", "title": "다", "reviewed": True},
    ])  # fmt: skip
    changed, missing = approve(tmp_path, {"REQ-A-001-02", "REQ-A-001-03", "REQ-X-999-01"})
    assert changed == ["REQ-A-001-02", "REQ-A-001-03"] and missing == ["REQ-X-999-01"]
    text = (tmp_path / "t.yaml").read_text(encoding="utf-8")
    assert text.startswith("# 주석은 보존된다\n")
    flags = [line.strip() for line in text.splitlines() if "reviewed:" in line]
    assert flags == ["reviewed: false", "reviewed: true", "reviewed: true"]


def test_committed_requirement_files_are_well_formed():
    """저장소에 커밋된 요건 YAML이 읽히고, ID가 겹치지 않으며, 근거 키 형식이 맞는지 본다."""
    requirements = load_requirements(REPO_REQ_DIR)
    assert len(requirements) >= 40
    ids = [r.req_id for r in requirements]
    assert len(ids) == len(set(ids))
    for r in requirements:
        assert r.source_keys and all(len(k.split(":")) == 5 for k in r.source_keys), r.req_id
        assert r.source_effective_date, r.req_id
        assert r.requirement_text and r.check_point and r.applies_to, r.req_id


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


def test_req_commands(tmp_path, db_file):
    directory = tmp_path / "req"
    directory.mkdir()
    (directory / "a.yaml").write_text(
        yaml.safe_dump({"requirements": [GOOD]}, allow_unicode=True), "utf-8"
    )

    result = cli.invoke(app, ["req", "validate", "--dir", str(directory), "--db", str(db_file)])
    assert result.exit_code == 0, result.output
    assert "[통과]" in result.output and "미검토 요건 1개" in result.output

    result = cli.invoke(app, ["req", "list", "--dir", str(directory)])
    assert "⬜ REQ-SAFE-008-01" in result.output

    sheet = tmp_path / "sheet.md"
    result = cli.invoke(
        app, ["req", "sheet", "--dir", str(directory), "--db", str(db_file), "--out", str(sheet)]
    )
    assert result.exit_code == 0 and "접속기록을 1년 이상 보관" in sheet.read_text(encoding="utf-8")

    result = cli.invoke(app, ["req", "approve", "REQ-SAFE-008-01", "--dir", str(directory)])
    assert result.exit_code == 0 and "1개" in result.output
    result = cli.invoke(app, ["req", "list", "--dir", str(directory), "--unreviewed"])
    assert result.output.strip() == ""
    result = cli.invoke(app, ["req", "approve", "REQ-NOPE-000-01", "--dir", str(directory)])
    assert result.exit_code == 1


def test_req_validate_fails_with_exit_code_1_on_errors(tmp_path, db_file):
    directory = tmp_path / "req"
    directory.mkdir()
    bad = {**GOOD, "requirement_text": "접속기록을 7년 보관하여야 한다."}
    (directory / "a.yaml").write_text(
        yaml.safe_dump({"requirements": [bad]}, allow_unicode=True), "utf-8"
    )
    result = cli.invoke(app, ["req", "validate", "--dir", str(directory), "--db", str(db_file)])
    assert result.exit_code == 1 and "[오류]" in result.output and "7년" in result.output


def test_approve_handles_any_key_order_and_missing_reviewed_line(tmp_path):
    content = """# 헤더
requirements:
  - applies_to: 전체
    req_id: REQ-A-001-01
    reviewed: false
    title: 가
  - title: 나
    req_id: REQ-A-001-02

  - req_id: REQ-A-001-03
    title: 다
    reviewed: false
"""
    (tmp_path / "x.yaml").write_text(content, encoding="utf-8")
    changed, missing = approve(tmp_path, {"REQ-A-001-01", "REQ-A-001-02"})
    assert changed == ["REQ-A-001-01", "REQ-A-001-02"] and missing == []
    data = yaml.safe_load((tmp_path / "x.yaml").read_text(encoding="utf-8"))
    flags = {r["req_id"]: r["reviewed"] for r in data["requirements"]}
    assert flags == {"REQ-A-001-01": True, "REQ-A-001-02": True, "REQ-A-001-03": False}
