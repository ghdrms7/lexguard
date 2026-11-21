"""개정 모니터링 서버 로직 (F7). 도구 두 개를 결정적 코드로 구현한다.

- get_amendment_history: 저장된 시행일 버전 사이의 신·구 조문 (DB에서만, 네트워크 없음)
- watch_amendments: 기준일 이후의 변경 → 영향받는 요건 → (선택) 지침 후보 조항 → 리포트(md)

새 버전 수집은 CLI(`lexguard watch`)가 한다. MCP 서버는 LAW_OC 없이 읽기만 한다.
"""

import threading
from contextlib import AbstractContextManager
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path

from lexguard.config import DEFAULT_REQ_DIR, DISCLAIMER, REPORTS_DIR
from lexguard.evaluation.score import keys_related
from lexguard.evaluation.sheet import key_label
from lexguard.gap.candidates import find_candidates
from lexguard.gap.document import DocumentError, load_document
from lexguard.requirements.models import Requirement, RequirementError, load_requirements
from lexguard.retriever.query import parse_article_no
from lexguard.store import Store
from lexguard.watcher.diff import Change, diff_versions, text_ops

DEFAULT_SINCE_DAYS = 30
MAX_SHOWN_CHANGES = 40  # 응답·리포트에 싣는 변경 수 (넘으면 건수만)
MAX_UNMAPPED = 15
GUIDELINE_TOP_K = 3


def _err(message: str, **extra) -> dict:
    return {"status": "error", "message": message, **extra}


class AmendmentService:
    def __init__(
        self,
        store: Store,
        aliases: dict[str, str],
        requirements_dir: Path | str = DEFAULT_REQ_DIR,
        reports_dir: Path | str = REPORTS_DIR,
        lock: AbstractContextManager | None = None,
        today: date | None = None,
    ):
        self.store = store
        self.aliases = aliases
        self.requirements_dir = Path(requirements_dir)
        self.reports_dir = Path(reports_dir)
        self._lock = lock if lock is not None else threading.RLock()
        self._today = today

    def today(self) -> date:
        return self._today or date.today()

    # ---- 버전 ---------------------------------------------------------------------------

    def _resolve_law(self, law_name: str) -> tuple[str, str] | None:
        name = self.aliases.get(law_name.strip(), law_name.strip())
        for code, stored in self.store.law_names().items():
            if stored.replace(" ", "") == name.replace(" ", ""):
                return code, stored
        return None

    def versions(self, law_code: str) -> list[dict]:
        """시행일 오름차순 버전 목록. 상태: 현행(is_current) | 연혁(그 이전) | 시행예정(그 이후)."""
        rows = self.store.conn.execute(
            "SELECT effective_date, MAX(promulgation_date) AS promulgation_date, "
            "MAX(is_current) AS is_current, COUNT(*) AS units FROM articles "
            "WHERE law_code = ? GROUP BY effective_date ORDER BY effective_date",
            (law_code,),
        ).fetchall()
        current = next((r["effective_date"] for r in rows if r["is_current"]), None)
        out = []
        for r in rows:
            if r["is_current"]:
                status = "현행"
            elif current and r["effective_date"] > current:
                status = "시행예정"
            else:
                status = "연혁"
            out.append(
                {
                    "effective_date": r["effective_date"],
                    "promulgation_date": r["promulgation_date"],
                    "status": status,
                    "units": r["units"],
                }
            )
        return out

    def _transitions(self, law_code: str) -> list[tuple[str, str]]:
        dates = [v["effective_date"] for v in self.versions(law_code)]
        return list(pairwise(dates))

    # ---- get_amendment_history ----------------------------------------------------------

    def get_amendment_history(self, law_name: str, article: str | None = None) -> dict:
        with self._lock:
            found = self._resolve_law(law_name)
            if found is None:
                return _err(
                    f"확인 불가: '{law_name}' 법령이 저장소에 없습니다", status_hint="not_found"
                )
            code, name = found
            versions = self.versions(code)
            article_no = None
            if article:
                article_no = parse_article_no(article)
                if article_no is None:
                    return _err(f"조 번호를 해석할 수 없습니다: {article!r}")
            result: dict = {
                "status": "ok",
                "law_name": name,
                "law_code": code,
                "article": article_no,
                "versions": versions,
                "disclaimer": DISCLAIMER,
                "as_of": self.today().isoformat(),
                "changes": [],
            }
            if len(versions) < 2:
                result["note"] = (
                    "저장된 버전이 하나뿐이라 비교할 개정 이력이 없습니다. "
                    "행정규칙은 법제처가 시행일 이력을 제공하지 않아 수집 이후의 개정부터 쌓입니다."
                )
                return result
            for old_date, new_date in self._transitions(code):
                changes = [
                    c
                    for c in diff_versions(self.store, code, old_date, new_date)
                    if c.substantive and (article_no is None or c.article_no == article_no)
                ]
                if not changes:
                    continue
                entry: dict = {"from": old_date, "to": new_date, "change_count": len(changes)}
                if article_no is None:
                    entry["articles"] = sorted({c.article_no for c in changes}, key=_article_sort)
                else:
                    entry["units"] = [self._change_dict(c, name, full=True) for c in changes]
                result["changes"].append(entry)
            if article_no is not None and not result["changes"]:
                result["note"] = f"제{article_no}조는 저장된 버전 사이에 본문 변경이 없습니다."
            return result

    def _change_dict(self, c: Change, law_name: str, *, full: bool = False) -> dict:
        d = {"key": c.key, "label": key_label(c.key, law_name), "kind": c.kind}
        if full:
            d.update(old_text=c.old_text, new_text=c.new_text)
        d["diff"] = text_ops(c.old_text, c.new_text) if c.kind == "수정" else []
        return d

    # ---- watch_amendments ---------------------------------------------------------------

    def _requirements(self) -> tuple[list[Requirement], str]:
        try:
            return load_requirements(self.requirements_dir), ""
        except (RequirementError, OSError) as e:
            return [], f"요건 DB를 읽지 못했습니다: {e}"

    def watch_amendments(
        self,
        since: str | None = None,
        guideline: str | None = None,
        save: bool = True,
    ) -> dict:
        """기준일(since) 이후 시행되는 버전으로의 변경과 영향 요건. since 기본값은 30일 전."""
        with self._lock:
            try:
                since_date = date.fromisoformat(since) if since else None
            except ValueError:
                return _err(f"since는 YYYY-MM-DD 형식이어야 합니다: {since!r}")
            since_iso = (
                since_date or self.today() - timedelta(days=DEFAULT_SINCE_DAYS)
            ).isoformat()
            requirements, req_warning = self._requirements()
            doc = None
            if guideline:
                try:
                    doc = load_document(guideline)
                except DocumentError as e:
                    return _err(str(e))

            names = self.store.law_names()
            transitions = []
            for code in sorted(names):
                for old_date, new_date in self._transitions(code):
                    if new_date <= since_iso:
                        continue
                    transitions.append(
                        self._transition(code, names[code], old_date, new_date, requirements, doc)
                    )
            result = {
                "status": "ok",
                "as_of": self.today().isoformat(),
                "since": since_iso,
                "transitions": transitions,
                "disclaimer": DISCLAIMER,
                "warnings": [req_warning] if req_warning else [],
                "unreviewed_requirements": sum(not r.reviewed for r in requirements),
            }
            if not transitions:
                result["message"] = f"{since_iso} 이후 시행되는 개정이 저장된 버전에 없습니다."
            if save:
                path = self._save_report(result)
                result["report_path"] = str(path)
            return result

    def _transition(self, code, law_name, old_date, new_date, requirements, doc) -> dict:
        changes = diff_versions(self.store, code, old_date, new_date)
        real = [c for c in changes if c.substantive]
        impacted = []
        mapped_keys: set[str] = set()
        for r in requirements:
            hit = sorted(
                {c.key for c in real if any(keys_related(c.key, k) for k in r.source_keys)}
            )
            if not hit:
                continue
            mapped_keys.update(hit)
            item = {
                "req_id": r.req_id,
                "title": r.title,
                "changed_keys": hit,
                "reviewed": r.reviewed,
                "source_effective_date": r.source_effective_date,
                "needs_recheck": bool(
                    r.source_effective_date and r.source_effective_date < new_date
                ),
            }
            if doc is not None:
                item["guideline_candidates"] = [
                    {"clause_id": c.clause.id, "label": c.clause.label}
                    for c in find_candidates(r, doc.clauses, top_k=GUIDELINE_TOP_K)
                ]
            impacted.append(item)
        unmapped = [c for c in real if c.key not in mapped_keys]
        return {
            "law_name": law_name,
            "law_code": code,
            "from": old_date,
            "to": new_date,
            "upcoming": new_date > self.today().isoformat(),
            "counts": {
                "추가": sum(c.kind == "추가" for c in changes),
                "삭제": sum(c.kind == "삭제" for c in changes),
                "수정": sum(c.kind == "수정" for c in changes),
                "표기만 변경": sum(not c.substantive for c in changes),
            },
            "changes": [self._change_dict(c, law_name) for c in real[:MAX_SHOWN_CHANGES]],
            "changes_omitted": max(len(real) - MAX_SHOWN_CHANGES, 0),
            "impacted_requirements": impacted,
            "unmapped_changes": [
                {"key": c.key, "label": key_label(c.key, law_name), "kind": c.kind}
                for c in unmapped[:MAX_UNMAPPED]
            ],
            "unmapped_total": len(unmapped),
        }

    # ---- 리포트 -------------------------------------------------------------------------

    def _save_report(self, result: dict) -> Path:
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        day = result["as_of"].replace("-", "")
        path, n = self.reports_dir / f"amendment_{day}.md", 2
        while path.exists():  # 덮어쓰지 않는다
            path = self.reports_dir / f"amendment_{day}_{n}.md"
            n += 1
        path.write_text(render_report(result), encoding="utf-8", newline="\n")
        return path


def _article_sort(no: str) -> tuple[int, int]:
    head, _, tail = no.partition("-")
    return int(head) if head.isdigit() else 0, int(tail) if tail.isdigit() else 0


def render_report(result: dict) -> str:
    """watch_amendments 결과를 마크다운 리포트로 만든다."""
    lines = [
        "# 법령 개정 영향 리포트",
        "",
        f"> {DISCLAIMER} 기준일: {result['as_of']} (변경 기준: {result['since']} 이후 시행)",
        "",
    ]
    for w in result["warnings"]:
        lines += [f"> 경고: {w}", ""]
    if result["unreviewed_requirements"]:
        lines += [
            f"> 요건 {result['unreviewed_requirements']}개가 사람이 확정하지 않은 초안입니다.",
            "",
        ]
    if not result["transitions"]:
        return "\n".join([*lines, result.get("message", "변경 없음"), ""])
    lines += [
        "## 요약",
        "",
        "| 법령 | 변경 전 → 후 시행일 | 추가 | 삭제 | 수정 | 영향 요건 |",
        "|---|---|---|---|---|---|",
    ]
    for t in result["transitions"]:
        c = t["counts"]
        mark = " (시행예정)" if t["upcoming"] else ""
        lines.append(
            f"| {t['law_name']} | {t['from']} → {t['to']}{mark} | {c['추가']} | {c['삭제']} | "
            f"{c['수정']} | {len(t['impacted_requirements'])} |"
        )
    for t in result["transitions"]:
        mark = " (시행예정)" if t["upcoming"] else ""
        lines += ["", f"## {t['law_name']}  {t['from']} → {t['to']}{mark}", ""]
        c = t["counts"]
        lines.append(
            f"추가 {c['추가']} · 삭제 {c['삭제']} · 수정 {c['수정']} · 개정 표기만 변경 {c['표기만 변경']}"
        )
        if t["impacted_requirements"]:
            lines += ["", "### 영향받는 요건", ""]
            for r in t["impacted_requirements"]:
                flags = []
                if r["needs_recheck"]:
                    flags.append(f"요건 작성 기준 {r['source_effective_date']} → 재확인 필요")
                if not r["reviewed"]:
                    flags.append("미검토")
                tail = f" ({'; '.join(flags)})" if flags else ""
                lines.append(f"- **{r['req_id']}** {r['title']}{tail}")
                keys = r["changed_keys"]
                more = f" 외 {len(keys) - 5}개" if len(keys) > 5 else ""
                lines.append(f"  - 변경된 근거 조문: {', '.join(keys[:5])}{more}")
                for g in r.get("guideline_candidates", []):
                    lines.append(f"  - 지침 후보: {g['clause_id']} {g['label']}")
        else:
            lines += ["", "영향받는 요건이 없습니다(변경된 조문을 근거로 하는 요건 없음)."]
        if t["changes"]:
            lines += ["", "### 변경 조문", ""]
            for ch in t["changes"]:
                lines.append(f"- {ch['label']} — {ch['kind']}")
                for op in ch["diff"][:4]:
                    lines.append(f"  - {op['tag']}: 「{op['old']}」 → 「{op['new']}」")
            if t["changes_omitted"]:
                lines.append(f"- … 외 {t['changes_omitted']}건 (lexguard watch로 전체 확인)")
        if t["unmapped_total"]:
            shown = ", ".join(u["label"] for u in t["unmapped_changes"])
            more = (
                f" 외 {t['unmapped_total'] - len(t['unmapped_changes'])}건"
                if (t["unmapped_total"] > len(t["unmapped_changes"]))
                else ""
            )
            lines += ["", f"요건에 연결되지 않은 변경 {t['unmapped_total']}건: {shown}{more}"]
    lines += ["", f"{DISCLAIMER} 기준일: {result['as_of']}", ""]
    return "\n".join(lines)
