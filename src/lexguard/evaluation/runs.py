"""평가 실행 결과(eval/runs/{날짜}/{모드}/{id}.json)의 저장·읽기와 응답 파싱."""

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

MODES = ("system", "baseline")
MCP_PREFIX = "mcp__lexguard__"
_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_LIMIT = re.compile(r"usage limit|rate limit|limit reached|quota|한도", re.IGNORECASE)


@dataclass
class RunRecord:
    id: str
    mode: str
    question: str
    final_text: str = ""
    tool_calls: list[str] = field(default_factory=list)
    model: str = ""
    claude_version: str = ""
    prompt_version: str = ""
    duration_ms: int = 0
    error: str = ""  # 비어 있으면 정상 응답
    source: str = "claude-p"  # claude-p | manual
    created: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def parse_stream(stdout: str) -> dict:
    """`claude -p --output-format stream-json` 출력에서 필요한 값만 뽑는다.

    반환: final_text, tool_calls, model, duration_ms, error, rate_limited
    """
    out = {
        "final_text": "",
        "tool_calls": [],
        "model": "",
        "duration_ms": 0,
        "error": "",
        "rate_limited": False,
    }
    got_result = False
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            out["model"] = ev.get("model", "")
        elif kind == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    out["tool_calls"].append(str(block.get("name", "")).removeprefix(MCP_PREFIX))
        elif kind == "result":
            got_result = True
            out["final_text"] = ev.get("result") or ""
            out["duration_ms"] = int(ev.get("duration_ms") or 0)
            if ev.get("is_error"):
                out["error"] = out["final_text"] or str(ev.get("subtype", "error"))
                out["rate_limited"] = bool(_LIMIT.search(out["error"]))
    if not got_result:
        out["error"] = "result 이벤트가 없음 (실행이 중간에 끊김)"
    return out


def extract_answer(final_text: str) -> dict | None:
    """응답 본문 끝쪽의 답변 JSON(`answer`/`citations`/`status`)을 찾는다. 없으면 None."""
    candidates = [m.group(1) for m in _FENCE.finditer(final_text)]
    if not candidates:  # 코드 펜스 없이 JSON만 붙은 경우
        start = final_text.rfind('{"answer"')
        if start >= 0:
            candidates = [final_text[start:]]
    for raw in reversed(candidates):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if isinstance(data, dict) and ("citations" in data or "answer" in data):
            return data
    return None


def run_path(run_dir: Path, mode: str, qid: str) -> Path:
    return run_dir / mode / f"{qid}.json"


def save_record(run_dir: Path, record: RunRecord) -> Path:
    path = run_path(run_dir, record.mode, record.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_record(path: Path) -> RunRecord:
    return RunRecord(**json.loads(path.read_text(encoding="utf-8")))


def load_records(run_dir: Path, mode: str) -> dict[str, RunRecord]:
    folder = run_dir / mode
    if not folder.is_dir():
        return {}
    return {p.stem: load_record(p) for p in sorted(folder.glob("*.json"))}


def record_from_manual(qid: str, mode: str, question: str, text: str, now: str) -> RunRecord:
    """Desktop 등에서 복사한 응답을 기록으로 만든다. 답변 JSON만 붙여도 된다."""
    stripped = text.strip()
    try:
        data = json.loads(stripped)
    except ValueError:
        data = None
    if isinstance(data, dict):  # 순수 JSON → 코드 펜스로 감싸 같은 경로로 파싱
        stripped = "```json\n" + json.dumps(data, ensure_ascii=False) + "\n```"
    return RunRecord(
        id=qid, mode=mode, question=question, final_text=stripped, source="manual", created=now
    )
