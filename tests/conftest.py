from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"

ALIASES = {
    "개보법": "개인정보 보호법",
    "개보법 시행령": "개인정보 보호법 시행령",
    "안전성 확보조치 기준": "개인정보의 안전성 확보조치 기준",
}
SAFE_NAME = "개인정보의 안전성 확보조치 기준"


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def law_body() -> str:
    return read_fixture("law_body_excerpt.xml")


@pytest.fixture
def admrul_body() -> str:
    return read_fixture("admrul_body_excerpt.xml")


@pytest.fixture
def loaded_store(law_body, admrul_body):
    """법률(PIPA)과 고시(SAFE) 발췌본이 들어 있는 메모리 DB."""
    from lexguard.parser.admrul import parse_admrul
    from lexguard.parser.law import parse_law
    from lexguard.store import Store

    store = Store(":memory:")
    store.save_version(
        parse_law(law_body), law_code="PIPA", law_kind="law", version_id="1", source_url="u"
    )
    store.save_version(
        parse_admrul(admrul_body),
        law_code="SAFE",
        law_kind="admrul",
        version_id="2",
        source_url="u",
    )
    yield store
    store.close()
