import httpx
import pytest
import respx

from lexguard.collector.client import BASE_URL, CollectorError, LawApiClient, SearchHit
from lexguard.collector.collect import collect_one, pick_hit
from lexguard.config import LawSpec
from lexguard.store import Store
from tests.conftest import read_fixture

OC = "secret-oc-value"
SEARCH = f"{BASE_URL}/lawSearch.do"
SERVICE = f"{BASE_URL}/lawService.do"

PIPA = LawSpec("개인정보 보호법", "PIPA", "law", 1)
SAFE = LawSpec("개인정보의 안전성 확보조치 기준", "SAFE", "admrul", 1)


@pytest.fixture
def sleeps():
    return []


@pytest.fixture
def client(sleeps):
    c = LawApiClient(OC, sleep=sleeps.append)
    yield c
    c.close()


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


@respx.mock
def test_search_parses_law_hits(client):
    respx.get(SEARCH).respond(text=read_fixture("law_list_pipa.xml"))
    hits = client.search("law", "개인정보 보호법")
    assert [h.name for h in hits] == ["개인정보 보호법", "개인정보 보호법 시행령"]
    assert hits[0].law_id == "011357"
    assert hits[0].version_id == "283839"
    assert hits[0].status == "현행"
    req = respx.calls.last.request
    assert req.url.params["OC"] == OC
    assert req.url.params["target"] == "law"
    assert req.url.params["type"] == "XML"


@respx.mock
def test_search_parses_admrul_hits(client):
    respx.get(SEARCH).respond(text=read_fixture("admrul_list_safe.xml"))
    hits = client.search("admrul", "안전성 확보조치")
    assert hits[0].name == "개인정보의 안전성 확보조치 기준"
    assert hits[0].version_id == "2100000281400"
    assert hits[0].law_id == "73493"


def test_pick_hit_requires_exact_name():
    hits = [
        SearchHit("1", "10", "자율주행자동차 영상정보의 안전성 확보조치 기준", "현행", "20260101"),
        SearchHit("2", "20", SAFE.name, "현행", "20260701"),
    ]
    assert pick_hit(SAFE, hits).version_id == "20"
    with pytest.raises(CollectorError, match="정확 일치"):
        pick_hit(SAFE, hits[:1])


def test_pick_hit_skips_non_current():
    hits = [SearchHit("2", "20", SAFE.name, "연혁", "20200101")]
    with pytest.raises(CollectorError):
        pick_hit(SAFE, hits)


@respx.mock
def test_retries_with_backoff_then_succeeds(client, sleeps):
    respx.get(SEARCH).mock(
        side_effect=[
            httpx.Response(503),
            httpx.ConnectError("boom"),
            httpx.Response(200, text=read_fixture("law_list_pipa.xml")),
        ]
    )
    assert client.search("law", "x")
    assert sleeps == [0.5, 2, 4]


@respx.mock
def test_gives_up_after_three_failures_without_leaking_oc(client):
    respx.get(SEARCH).mock(side_effect=httpx.ConnectError(f"cannot reach ?OC={OC}"))
    with pytest.raises(CollectorError) as exc:
        client.search("law", "x")
    assert OC not in str(exc.value)
    assert len(respx.calls) == 3


@respx.mock
def test_non_xml_response_is_error_without_oc(client):
    respx.get(SERVICE).respond(text=f"<html><body>인증 실패 {OC}</body>")
    with pytest.raises(CollectorError) as exc:
        client.fetch_body("law", "1")
    assert OC not in str(exc.value)


@respx.mock
def test_api_error_code_is_reported(client):
    respx.get(SEARCH).respond(
        text="<LawSearch><resultCode>99</resultCode><resultMsg>fail</resultMsg></LawSearch>"
    )
    with pytest.raises(CollectorError, match="99"):
        client.search("law", "x")


@respx.mock
def test_collect_law_saves_raw_and_db(client, store, tmp_path):
    respx.get(SEARCH).respond(text=read_fixture("law_list_pipa.xml"))
    body = respx.get(SERVICE).respond(text=read_fixture("law_body_excerpt.xml"))

    result = collect_one(PIPA, client, store, tmp_path)

    assert body.calls.last.request.url.params["MST"] == "283839"
    assert result.effective_date == "2026-09-11"
    assert result.article_count == 5
    assert result.raw_path == tmp_path / "개인정보 보호법" / "2026-09-11.xml"
    assert result.raw_path.read_text(encoding="utf-8") == read_fixture("law_body_excerpt.xml")
    row = store.get_article("개인정보 보호법", "29")[0]
    assert row["key"] == "PIPA:29:::"
    assert row["is_current"] == 1
    assert OC not in row["source_url"]
    assert "MST=283839" in row["source_url"]


@respx.mock
def test_collect_admrul_uses_id_param(client, store, tmp_path):
    respx.get(SEARCH).respond(text=read_fixture("admrul_list_safe.xml"))
    body = respx.get(SERVICE).respond(text=read_fixture("admrul_body_excerpt.xml"))

    result = collect_one(SAFE, client, store, tmp_path)

    assert body.calls.last.request.url.params["ID"] == "2100000281400"
    assert body.calls.last.request.url.params["target"] == "admrul"
    assert result.article_count == 4
    assert store.get_article(SAFE.name, "8")[0]["key"] == "SAFE:8:::"


@respx.mock
def test_parse_failure_becomes_a_collector_error(client, store, tmp_path):
    """파서 오류가 수집 명령 전체를 중단시키지 않도록 CollectorError로 바꾼다."""
    respx.get(SEARCH).respond(text=read_fixture("law_list_pipa.xml"))
    respx.get(SERVICE).respond(text="<법령><기본정보/></법령>")  # 조문 태그 없음
    with pytest.raises(CollectorError, match="파싱 실패"):
        collect_one(PIPA, client, store, tmp_path)
