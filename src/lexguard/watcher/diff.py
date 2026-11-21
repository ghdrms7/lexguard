"""두 시행일 버전의 조문 비교. 단위(조·항·호·목) 키를 기준으로 추가·삭제·수정을 가른다.

개정 때마다 조문 끝의 `<개정 2026.11.10>` 같은 표기가 바뀌므로, 표기를 뺀 본문이 같으면
'표기만 변경'으로 분류해 영향 분석에서 제외한다. 원문은 DB에서만 가져온다.
"""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from lexguard.store import Store

ADDED, REMOVED, MODIFIED, MARK_ONLY = "추가", "삭제", "수정", "표기만 변경"

# 개정 이력 표기: <개정 2014.3.24>, <신설 …>, [본조신설 2020.2.4], [전문개정 …] 등
_MARK = re.compile(
    r"<(?:개정|신설|삭제|전문개정|본조신설|본조삭제)[^>]*>"
    r"|\[(?:본조신설|전문개정|본조삭제|전단개정|후단개정|제목개정|종전[^\]]*)[^\]]*\]"
)
_WS = re.compile(r"\s+")
MAX_OPS = 12  # 수정 한 건에서 보여줄 변경 구간 수
MAX_SNIPPET = 200  # 구간 하나의 최대 글자 수


@dataclass
class Change:
    law_code: str
    key: str
    article_no: str
    article_title: str
    kind: str  # 추가 | 삭제 | 수정 | 표기만 변경
    old_text: str = ""
    new_text: str = ""

    @property
    def substantive(self) -> bool:
        return self.kind != MARK_ONLY


def strip_marks(text: str) -> str:
    """개정 이력 표기를 지우고 공백을 정리한다 (비교 전용)."""
    return _WS.sub(" ", _MARK.sub("", text)).strip()


def text_ops(old: str, new: str, limit: int = MAX_OPS) -> list[dict]:
    """글자 단위 변경 구간. 같은 구간은 빼고 바뀐 부분만 {'tag','old','new'}로 돌려준다."""
    a, b = strip_marks(old), strip_marks(new)
    ops = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        ops.append(
            {
                "tag": {"replace": "변경", "delete": "삭제", "insert": "추가"}[tag],
                "old": a[i1:i2][:MAX_SNIPPET],
                "new": b[j1:j2][:MAX_SNIPPET],
            }
        )
        if len(ops) >= limit:
            break
    return ops


def _units(store: Store, law_code: str, effective_date: str) -> dict[str, dict]:
    rows = store.conn.execute(
        "SELECT key, article_no, article_title, text FROM articles "
        "WHERE law_code = ? AND effective_date = ? ORDER BY id",
        (law_code, effective_date),
    ).fetchall()
    return {r["key"]: dict(r) for r in rows}


def diff_versions(store: Store, law_code: str, old_date: str, new_date: str) -> list[Change]:
    """law_code의 old_date 버전 → new_date 버전 변경 목록 (새 버전의 문서 순서, 삭제는 뒤)."""
    old = _units(store, law_code, old_date)
    new = _units(store, law_code, new_date)
    changes: list[Change] = []
    for key, n in new.items():
        o = old.get(key)
        if o is None:
            changes.append(
                Change(law_code, key, n["article_no"], n["article_title"], ADDED, "", n["text"])
            )
        elif o["text"] != n["text"]:
            kind = MARK_ONLY if strip_marks(o["text"]) == strip_marks(n["text"]) else MODIFIED
            changes.append(
                Change(
                    law_code, key, n["article_no"], n["article_title"], kind, o["text"], n["text"]
                )
            )
    changes += [
        Change(law_code, key, o["article_no"], o["article_title"], REMOVED, o["text"], "")
        for key, o in old.items()
        if key not in new
    ]
    return changes
