"""파서 공통 데이터 모델."""

from dataclasses import dataclass, field


class ParseError(ValueError):
    """응답 구조가 기대와 다를 때 발생한다."""


@dataclass(frozen=True)
class Unit:
    """조·항·호·목 중 한 단위. 비어 있는 번호는 해당 계층이 없음을 뜻한다."""

    article_no: str  # 예: "29", "7-2"
    article_title: str
    paragraph_no: str  # 예: "1"
    item_no: str  # 예: "2", "1-2"
    subitem_no: str  # 예: "가"
    text: str  # API 원문 그대로 (항·호 표기 포함)
    article_effective_date: str = ""  # 조문별 시행일 (YYYY-MM-DD), 없으면 빈 문자열

    @property
    def level(self) -> str:
        if self.subitem_no:
            return "subitem"
        if self.item_no:
            return "item"
        if self.paragraph_no:
            return "paragraph"
        return "article"

    def key(self, law_code: str) -> str:
        """고유 키: {법령코드}:{조}:{항}:{호}:{목}"""
        return f"{law_code}:{self.article_no}:{self.paragraph_no}:{self.item_no}:{self.subitem_no}"


@dataclass
class ParsedDoc:
    """본문 파싱 결과."""

    law_id: str
    law_name: str
    promulgation_date: str  # YYYY-MM-DD
    effective_date: str  # YYYY-MM-DD
    units: list[Unit] = field(default_factory=list)

    @property
    def article_count(self) -> int:
        return len({u.article_no for u in self.units})
