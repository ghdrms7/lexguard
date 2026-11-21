"""MCP prompt 본문 로더. 프롬프트는 버전을 붙여 파일로 관리한다."""

from pathlib import Path

PROMPT_DIR = Path(__file__).parent
LAW_QA_VERSION = "law_qa/3"
REQUIREMENT_DRAFT_VERSION = "requirement_draft/1"
GAP_REVIEW_VERSION = "gap_review/1"


def load_prompt(name: str) -> str:
    """prompts/{name}.md 본문을 읽는다."""
    return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8")


def render_law_qa(question: str = "") -> str:
    """law_qa 규칙 뒤에 질문을 붙인다."""
    text = load_prompt("law_qa")
    question = question.strip()
    return f"{text}\n\n## 질문\n\n{question}\n" if question else text


def render_gap_review(file_path: str = "") -> str:
    """gap_review 규칙 뒤에 분석할 문서 경로를 붙인다."""
    text = load_prompt("gap_review")
    file_path = file_path.strip()
    if not file_path:
        return text
    return f"{text}\n\n## 분석할 지침 문서\n\n{file_path}\n"
