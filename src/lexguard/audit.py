"""감사 로그: 모든 도구 호출과 검증 결과를 logs/audit.jsonl에 남긴다.

조문 키·시행일·검증 결과만 기록하고 quote 원문이나 사내 지침 본문은 남기지 않는다.
"""

import json
import threading
from datetime import datetime
from pathlib import Path

QUERY_LIMIT = 200  # 질의 문자열은 앞부분만 기록


def summarize(tool: str, args: dict, result: dict) -> dict:
    """도구별로 로그에 남길 입력·출력 요약을 만든다."""
    if tool == "search_law":
        results = result.get("results", [])
        return {
            "args": {
                "query": str(args.get("query", ""))[:QUERY_LIMIT],
                "laws": args.get("laws"),
                "as_of": args.get("as_of"),
                "top_k": args.get("top_k"),
            },
            "result": {
                "evidence": result.get("evidence"),
                "unsupported_laws": result.get("unsupported_laws"),
                "semantic_ready": result.get("semantic_ready"),
                "hits": [{"key": r["key"], "effective_date": r["effective_date"]} for r in results],
            },
        }
    if tool == "get_article":
        return {
            "args": {k: args.get(k) for k in ("law_name", "article", "as_of", "paragraph")},
            "result": {
                "status": result.get("status"),
                "effective_date": result.get("effective_date"),
                "keys": [u["key"] for u in result.get("units", [])],
            },
        }
    if tool == "verify_citations":
        cites = args.get("citations") or []
        return {
            "args": {
                "as_of": args.get("as_of"),
                "keys": [c.get("key") for c in cites if isinstance(c, dict)],
            },
            "result": {
                "status": result.get("status"),
                "valid_count": result.get("valid_count"),
                "total": result.get("total"),
                "results": [
                    {"key": r["key"], "valid": r["valid"], "effective_date": r["effective_date"]}
                    for r in result.get("results", [])
                ],
            },
        }
    if tool == "get_gap_context":
        return {
            "args": {
                "document": Path(
                    str(args.get("file_path", ""))
                ).name,  # 경로 전체와 내용은 남기지 않는다
                "laws": args.get("laws"),
                "page": args.get("page"),
            },
            "result": {
                "status": result.get("status"),
                "pages": result.get("pages"),
                "req_ids": [r["req_id"] for r in result.get("requirements", [])],
            },
        }
    if tool == "save_gap_report":
        return {
            "args": {
                "document": Path(str(args.get("document", ""))).name,
                "judgment_count": len(args.get("judgments") or []),
                "model": args.get("model"),
                "finalize": args.get("finalize"),
            },
            "result": {
                "status": result.get("status"),
                "counts": result.get("counts"),
                "accepted": result.get("accepted"),
                "failed": [f["req_id"] for f in result.get("failures", [])],
                "missing": result.get("missing"),
                "excel": Path(str(result.get("excel_path", ""))).name,
            },
        }
    if tool == "get_amendment_history":
        return {
            "args": {k: args.get(k) for k in ("law_name", "article")},
            "result": {
                "status": result.get("status"),
                "versions": [v["effective_date"] for v in result.get("versions", [])],
                "changed_pairs": len(result.get("changes", [])),
            },
        }
    if tool == "watch_amendments":
        return {
            "args": {
                "since": args.get("since"),
                "guideline": Path(str(args.get("guideline") or "")).name,
            },
            "result": {
                "status": result.get("status"),
                "transitions": [
                    {
                        "law": t["law_code"],
                        "to": t["to"],
                        "impacted": [r["req_id"] for r in t["impacted_requirements"]],
                    }
                    for t in result.get("transitions", [])
                ],
                "report": Path(str(result.get("report_path", ""))).name,
            },
        }
    return {"args": {}, "result": {}}


class AuditLog:
    def __init__(self, path: Path | str | None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()

    def record(self, tool: str, args: dict, result: dict) -> None:
        if self.path is None:
            return
        entry = {"ts": datetime.now().isoformat(timespec="seconds"), "tool": tool}
        entry.update(summarize(tool, args, result))
        line = json.dumps(entry, ensure_ascii=False)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
