"""평가 실행기. `claude -p`(구독 로그인)로 문항을 하나씩 실행하고 응답을 저장한다.

Anthropic API는 호출하지 않는다. 사용량 한도에 닿으면 멈추고, 다시 실행하면
이미 응답이 있는 문항은 건너뛰고 이어서 진행한다.
"""

import json
import os
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from lexguard.config import PROJECT_ROOT
from lexguard.evaluation.dataset import Question
from lexguard.evaluation.runs import RunRecord, parse_stream, run_path, save_record
from lexguard.prompts import LAW_QA_VERSION, load_prompt

TOOLS = ["search_law", "get_article", "verify_citations"]
BASELINE_PROMPT_VERSION = "baseline/1"
BASELINE_PROMPT = """\
질문에 답하고, 답변 끝에 아래 형식의 JSON 코드 블록을 하나 붙여라.

```json
{"answer": "답변 요약", "citations": [{"law_name": "법령명", "article": "제29조 제1항",
  "effective_date": "시행일(YYYY-MM-DD, 모르면 빈 문자열)", "quote": "근거 조문 원문"}],
 "confidence": "high|medium|low", "status": "answered|not_found"}
```

근거를 댈 수 없으면 status를 "not_found"로 하고 citations를 비워라.
"""

Runner = Callable[[list[str], Path, int], subprocess.CompletedProcess]


@dataclass
class BatchResult:
    done: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    rate_limited: bool = False
    remaining: int = 0  # 이번 실행 뒤에도 응답이 없는 문항 수


def prompt_version(mode: str) -> str:
    return LAW_QA_VERSION if mode == "system" else BASELINE_PROMPT_VERSION


def mcp_config(project_root: Path = PROJECT_ROOT) -> dict:
    exe = project_root / ".venv" / "Scripts" / "lexguard.exe"
    return {"mcpServers": {"lexguard": {"command": str(exe), "args": ["serve"]}}}


def build_command(
    question: str, mode: str, mcp_config_path: Path | None, model: str | None
) -> list[str]:
    cmd = ["claude", "-p", question, "--output-format", "stream-json", "--verbose"]
    cmd += ["--no-session-persistence", "--disable-slash-commands", "--max-turns", "12"]
    if model:
        cmd += ["--model", model]
    if mode == "system":
        allowed = [f"mcp__lexguard__{t}" for t in TOOLS]
        cmd += ["--mcp-config", str(mcp_config_path), "--strict-mcp-config"]
        cmd += ["--tools", "", "--allowedTools", *allowed]
        cmd += ["--append-system-prompt", load_prompt("law_qa")]
    else:  # baseline: MCP도 내장 도구도 없다
        cmd += ["--strict-mcp-config", "--tools", ""]
        cmd += ["--append-system-prompt", BASELINE_PROMPT]
    return cmd


def isolated_env() -> dict[str, str]:
    """사용자 전역·프로젝트 CLAUDE.md가 응답에 섞이지 않게 하는 환경변수를 더한다.

    빈 폴더에서 실행하는 것만으로는 ~/.claude/CLAUDE.md를 막지 못한다 (시험 실행에서 확인:
    모델이 지침대로 존재하지 않는 PRD.md를 읽으려다 답변하지 못함).
    """
    return {**os.environ, "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1"}


def default_runner(cmd: list[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        cwd=cwd,
        env=isolated_env(),
    )


def claude_version() -> str:
    try:
        out = subprocess.run(
            ["claude", "--version"], check=False, capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip()


def run_batch(
    questions: list[Question],
    run_dir: Path,
    mode: str,
    *,
    batch: int | None = None,
    delay: float = 5.0,
    timeout: int = 420,
    model: str | None = None,
    runner: Runner = default_runner,
    sleep: Callable[[float], None] = time.sleep,
    version: str = "",
) -> BatchResult:
    """응답이 없는 문항을 batch개까지 실행한다. 사용량 한도 오류가 나오면 즉시 멈춘다."""
    result = BatchResult()
    pending = []
    for q in questions:
        (result.skipped if run_path(run_dir, mode, q.id).exists() else pending).append(q)
    result.skipped = [q.id for q in result.skipped]
    todo = pending[:batch] if batch else pending

    # 프로젝트 CLAUDE.md가 응답에 섞이지 않도록 빈 임시 폴더에서 실행한다
    # Windows에서는 claude가 남긴 하위 프로세스가 폴더를 잡고 있을 수 있어 정리 실패는 무시한다
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        cwd = Path(tmp)
        config_path = None
        if mode == "system":
            config_path = cwd / "mcp.json"
            config_path.write_text(json.dumps(mcp_config()), encoding="utf-8")
        for i, q in enumerate(todo):
            cmd = build_command(q.question, mode, config_path, model)
            try:
                proc = runner(cmd, cwd, timeout)
            except subprocess.TimeoutExpired:
                result.errors.append(f"{q.id}: 시간 초과 ({timeout}초)")
                continue
            parsed = parse_stream(proc.stdout)
            if parsed["rate_limited"]:
                result.rate_limited = True
                result.errors.append(f"{q.id}: 사용량 한도 — {parsed['error'][:120]}")
                break
            if parsed["error"] or not parsed["final_text"]:
                reason = parsed["error"] or (proc.stderr or "빈 응답")[:120]
                result.errors.append(f"{q.id}: {reason[:160]}")
                continue  # 저장하지 않으므로 다음 실행에서 다시 시도한다
            save_record(
                run_dir,
                RunRecord(
                    id=q.id,
                    mode=mode,
                    question=q.question,
                    final_text=parsed["final_text"],
                    tool_calls=parsed["tool_calls"],
                    model=parsed["model"],
                    claude_version=version,
                    prompt_version=prompt_version(mode),
                    duration_ms=parsed["duration_ms"],
                    created=datetime.now().isoformat(timespec="seconds"),
                ),
            )
            result.done.append(q.id)
            if i < len(todo) - 1:
                sleep(delay)
    result.remaining = len(pending) - len(result.done)
    return result
