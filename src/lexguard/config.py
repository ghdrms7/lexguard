"""설정 로드: 환경변수(.env), 대상 법령(laws.yaml), 약칭(aliases.yaml), 경로."""

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LAWS_CONFIG = PROJECT_ROOT / "config" / "laws.yaml"
ALIASES_CONFIG = PROJECT_ROOT / "config" / "aliases.yaml"
DEFAULT_DB = Path(os.environ.get("LEXGUARD_DB") or PROJECT_ROOT / "data" / "lexguard.db")
DEFAULT_RAW_DIR = PROJECT_ROOT / "data" / "raw"
EVAL_DIR = PROJECT_ROOT / "eval"
DEFAULT_DATASET = EVAL_DIR / "dataset.jsonl"
DEFAULT_REQ_DIR = PROJECT_ROOT / "data" / "requirements"
REPORTS_DIR = PROJECT_ROOT / "reports"
AUDIT_LOG = Path(os.environ.get("LEXGUARD_AUDIT_LOG") or PROJECT_ROOT / "logs" / "audit.jsonl")

DISCLAIMER = "본 결과는 검토 보조 자료이며 법률 자문이 아닙니다."


@dataclass(frozen=True)
class LawSpec:
    """수집 대상 법령 한 건."""

    name: str
    code: str
    kind: str  # law | admrul
    phase: int


def load_laws(path: Path = LAWS_CONFIG) -> list[LawSpec]:
    """대상 법령 목록을 laws.yaml에서 읽는다."""
    with path.open(encoding="utf-8") as f:
        rows = yaml.safe_load(f)["laws"]
    return [LawSpec(r["name"], r["code"], r["kind"], int(r["phase"])) for r in rows]


def load_aliases(path: Path = ALIASES_CONFIG) -> dict[str, str]:
    """법령 약칭 → 정식 명칭 매핑을 읽는다."""
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)["aliases"]


def get_law_oc() -> str:
    """법제처 API 인증값(OC)을 .env 또는 환경변수에서 읽는다."""
    load_dotenv(PROJECT_ROOT / ".env")
    oc = os.environ.get("LAW_OC", "").strip()
    if not oc:
        raise RuntimeError("LAW_OC가 설정되지 않았습니다. .env 파일을 확인하세요.")
    return oc
