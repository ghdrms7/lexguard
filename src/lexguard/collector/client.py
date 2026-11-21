"""법제처 Open API 클라이언트. 요청 간 지연, 재시도, OC 마스킹을 담당한다."""

import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass

import httpx

BASE_URL = "https://www.law.go.kr/DRF"


class CollectorError(RuntimeError):
    """수집 실패. 메시지에는 OC가 포함되지 않는다."""


@dataclass(frozen=True)
class SearchHit:
    """목록 검색 결과 한 건."""

    law_id: str  # 법령ID / 행정규칙ID
    version_id: str  # 법령일련번호(MST) / 행정규칙일련번호
    name: str
    status: str  # 현행 | 연혁 ...
    effective_date: str  # YYYYMMDD


# target별 목록 응답 태그 이름 (법령과 행정규칙이 서로 다르다)
_LIST_TAGS = {
    "law": ("law", "법령ID", "법령일련번호", "법령명한글", "현행연혁코드"),
    "admrul": ("admrul", "행정규칙ID", "행정규칙일련번호", "행정규칙명", "현행연혁구분"),
}


class LawApiClient:
    def __init__(
        self,
        oc: str,
        *,
        base_url: str = BASE_URL,
        delay: float = 0.5,
        retries: int = 3,
        timeout: float = 20.0,
        sleep: Callable[[float], None] | None = None,
    ):
        self._oc = oc
        self._base_url = base_url
        self._delay = delay
        self._retries = retries
        self._sleep = sleep or time.sleep
        self._http = httpx.Client(timeout=timeout)

    def close(self) -> None:
        self._http.close()

    def _mask(self, text: str) -> str:
        return text.replace(self._oc, "***")

    def _get(self, endpoint: str, params: dict[str, str]) -> str:
        """GET 요청. 네트워크 오류·5xx는 지수 백오프로 재시도한다."""
        url = f"{self._base_url}/{endpoint}"
        query = {"OC": self._oc, "type": "XML", **params}
        last_error = ""
        for attempt in range(self._retries):
            self._sleep(self._delay if attempt == 0 else 2**attempt)
            try:
                resp = self._http.get(url, params=query)
            except httpx.TransportError as e:
                last_error = f"{type(e).__name__}: {self._mask(str(e))}"
                continue
            if resp.status_code >= 500:
                last_error = f"HTTP {resp.status_code}"
                continue
            if resp.status_code != 200:
                raise CollectorError(f"{endpoint} 요청 실패: HTTP {resp.status_code}")
            return resp.text
        raise CollectorError(f"{endpoint} 요청 {self._retries}회 실패: {last_error}")

    def _check_xml(self, endpoint: str, text: str) -> ET.Element:
        """XML 응답인지 확인한다. 인증 실패 등은 HTML/메시지로 오기 때문이다."""
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            snippet = self._mask(text[:200].replace("\n", " "))
            raise CollectorError(f"{endpoint}가 XML이 아닌 응답을 돌려줌: {snippet}") from None
        return root

    def search(self, target: str, query: str) -> list[SearchHit]:
        """목록 조회. target은 law | admrul."""
        item_tag, id_tag, ver_tag, name_tag, status_tag = _LIST_TAGS[target]
        text = self._get("lawSearch.do", {"target": target, "query": query, "display": "100"})
        root = self._check_xml("lawSearch.do", text)
        code = root.findtext("resultCode")
        if code is not None and code != "00":
            raise CollectorError(f"lawSearch.do 오류 응답: {code} {root.findtext('resultMsg')}")
        return [
            SearchHit(
                law_id=(e.findtext(id_tag) or "").strip(),
                version_id=(e.findtext(ver_tag) or "").strip(),
                name=(e.findtext(name_tag) or "").strip(),
                status=(e.findtext(status_tag) or "").strip(),
                effective_date=(e.findtext("시행일자") or "").strip(),
            )
            for e in root.findall(item_tag)
        ]

    def search_versions(self, query: str) -> list[SearchHit]:
        """시행일 법령(eflaw) 목록. 연혁·현행·시행예정 버전이 모두 온다(법령만 해당).

        같은 법령일련번호가 시행일만 달리 여러 번 나올 수 있어 (일련번호, 시행일)이 한 버전이다.
        """
        item_tag, id_tag, ver_tag, name_tag, status_tag = _LIST_TAGS["law"]
        text = self._get(
            "lawSearch.do",
            {"target": "eflaw", "query": query, "display": "100", "nw": "1,2,3"},
        )
        root = self._check_xml("lawSearch.do", text)
        code = root.findtext("resultCode")
        if code is not None and code != "00":
            raise CollectorError(f"lawSearch.do 오류 응답: {code} {root.findtext('resultMsg')}")
        return [
            SearchHit(
                law_id=(e.findtext(id_tag) or "").strip(),
                version_id=(e.findtext(ver_tag) or "").strip(),
                name=(e.findtext(name_tag) or "").strip(),
                status=(e.findtext(status_tag) or "").strip(),
                effective_date=(e.findtext("시행일자") or "").strip(),
            )
            for e in root.findall(item_tag)
        ]

    def fetch_body_at(self, version_id: str, effective_date: str) -> str:
        """특정 시행일 버전의 본문(eflaw). effective_date는 YYYYMMDD. 원본 XML 그대로."""
        text = self._get(
            "lawService.do",
            {"target": "eflaw", "MST": version_id, "efYd": effective_date},
        )
        self._check_xml("lawService.do", text)
        return text

    def fetch_body(self, target: str, version_id: str) -> str:
        """본문 조회. 원본 XML 문자열을 그대로 돌려준다."""
        key = "MST" if target == "law" else "ID"
        text = self._get("lawService.do", {"target": target, key: version_id})
        self._check_xml("lawService.do", text)
        return text
