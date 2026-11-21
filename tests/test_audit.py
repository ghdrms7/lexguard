import json

from lexguard.audit import QUERY_LIMIT, AuditLog, summarize

SECRET_QUOTE = "접속기록을 1년 이상 보관"


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_search_entry_keeps_keys_not_text(tmp_path):
    log = AuditLog(tmp_path / "logs" / "audit.jsonl")  # 디렉터리는 자동 생성
    result = {
        "evidence": "ok",
        "unsupported_laws": [],
        "semantic_ready": True,
        "results": [{"key": "SAFE:8:1::", "effective_date": "2026-07-01", "text": SECRET_QUOTE}],
    }
    log.record("search_law", {"query": "가" * 500, "top_k": 8}, result)
    (entry,) = read_lines(tmp_path / "logs" / "audit.jsonl")
    assert entry["tool"] == "search_law"
    assert "ts" in entry
    assert len(entry["args"]["query"]) == QUERY_LIMIT
    assert entry["result"]["hits"] == [{"key": "SAFE:8:1::", "effective_date": "2026-07-01"}]
    assert SECRET_QUOTE not in json.dumps(entry, ensure_ascii=False)


def test_verify_entry_excludes_quote_text(tmp_path):
    citations = [{"key": "SAFE:8:1::", "quote": SECRET_QUOTE}]
    result = {
        "status": "answered",
        "valid_count": 1,
        "total": 1,
        "results": [
            {"key": "SAFE:8:1::", "valid": True, "effective_date": "2026-07-01", "reason": "확인됨"}
        ],
    }
    log = AuditLog(tmp_path / "audit.jsonl")
    log.record("verify_citations", {"citations": citations, "as_of": None}, result)
    (entry,) = read_lines(tmp_path / "audit.jsonl")
    assert entry["args"]["keys"] == ["SAFE:8:1::"]
    assert entry["result"]["results"] == [
        {"key": "SAFE:8:1::", "valid": True, "effective_date": "2026-07-01"}
    ]
    assert SECRET_QUOTE not in json.dumps(entry, ensure_ascii=False)


def test_get_article_entry_lists_keys_only():
    s = summarize(
        "get_article",
        {"law_name": "개보법", "article": "29"},
        {
            "status": "found",
            "effective_date": "2026-09-11",
            "units": [{"key": "PIPA:29:::", "text": "x"}],
        },
    )
    assert s["result"]["keys"] == ["PIPA:29:::"]
    assert "x" not in json.dumps(s["result"])


def test_entries_are_appended(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    for _ in range(3):
        log.record("get_article", {}, {"status": "found", "units": []})
    assert len(read_lines(tmp_path / "audit.jsonl")) == 3


def test_disabled_log_is_noop():
    AuditLog(None).record("search_law", {}, {})
