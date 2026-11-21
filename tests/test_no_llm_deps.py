"""PRD M2 완료 기준: 코드베이스에 LLM API 호출 코드·의존성이 없어야 한다."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN = {
    "anthropic",
    "openai",
    "litellm",
    "langchain",
    "langchain-core",
    "langchain-openai",
    "langchain-anthropic",
    "google-generativeai",
    "google-genai",
    "cohere",
    "mistralai",
    "ollama",
    "claude-agent-sdk",
}


def _names(requirements: list[str]) -> set[str]:
    return {re.split(r"[<>=!~\[ ;]", r, maxsplit=1)[0].lower() for r in requirements}


def test_pyproject_declares_no_llm_client():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = _names(data["project"]["dependencies"])
    for extra in data["project"].get("optional-dependencies", {}).values():
        declared |= _names(extra)
    for group in data.get("dependency-groups", {}).values():
        declared |= _names([g for g in group if isinstance(g, str)])
    assert not declared & FORBIDDEN


def test_lockfile_contains_no_llm_client_even_transitively():
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = {p["name"].lower() for p in lock["package"]}
    assert not locked & FORBIDDEN


def test_source_imports_no_llm_client():
    pattern = re.compile(
        r"^\s*(?:import|from)\s+("
        + "|".join(re.escape(n.replace("-", "_")) for n in FORBIDDEN)
        + r")\b",
        re.MULTILINE,
    )
    offenders = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "src").rglob("*.py")
        if pattern.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []
