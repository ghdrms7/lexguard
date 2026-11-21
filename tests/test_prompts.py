from pathlib import Path

from lexguard.prompts import (
    LAW_QA_VERSION,
    REQUIREMENT_DRAFT_VERSION,
    load_prompt,
    render_law_qa,
)

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "lexguard-law-qa" / "SKILL.md"


def test_prompt_declares_its_version():
    assert LAW_QA_VERSION in load_prompt("law_qa").splitlines()[0]


def test_prompt_contains_mandatory_rules():
    text = load_prompt("law_qa")
    for required in (
        "verify_citations",
        "반드시",
        "not_found",
        "확인 불가",
        "unsupported_laws",
        "evidence",
        "법률 자문이 아니다",
        "한 글자도 바꾸지 않고",
    ):
        assert required in text, required
    # 인용 스키마의 모든 필드가 설명되어 있어야 한다
    for field in ("key", "law_name", "article", "effective_date", "quote", "confidence", "status"):
        assert f'"{field}"' in text, field


def test_prompt_names_every_tool_it_requires():
    text = load_prompt("law_qa")
    for tool in ("search_law", "get_article", "verify_citations"):
        assert f"`{tool}" in text


def test_render_appends_question():
    assert render_law_qa("접속기록 보관 기간은?").endswith("접속기록 보관 기간은?\n")
    assert render_law_qa("  ") == load_prompt("law_qa")


def test_skill_body_matches_prompt():
    """skills/의 SKILL.md가 MCP prompt와 어긋나지 않도록 본문을 같게 유지한다."""
    content = SKILL.read_text(encoding="utf-8")
    assert content.startswith("---\nname: lexguard-law-qa\n")
    front, body = content[4:].split("\n---\n\n", 1)
    assert "description:" in front
    assert body == load_prompt("law_qa")


def test_requirement_draft_prompt_enforces_grounding_rules():
    text = load_prompt("requirement_draft")
    assert REQUIREMENT_DRAFT_VERSION in text.splitlines()[0]
    for required in ("get_article", "reviewed", "false", "원문에 있는 값", "lexguard req validate"):
        assert required in text, required
    for field in (
        "source_keys",
        "source_effective_date",
        "requirement_text",
        "check_point",
        "applies_to",
    ):
        assert field in text, field
