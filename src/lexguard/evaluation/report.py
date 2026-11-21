"""평가 결과 리포트(eval/results/{날짜}.md) 생성."""

from lexguard.config import DISCLAIMER
from lexguard.evaluation.score import QuestionScore

LABELS = {"system": "LexGuard (MCP 연결)", "baseline": "Baseline (도구 없음)"}
METRICS = [
    ("citation_precision", "Citation Precision (정답 키+허용 키)"),
    ("citation_precision_strict", "└ 정답 키만 기준 (허용 키 보정 전)"),
    ("citation_recall", "Citation Recall"),
    ("answer_accuracy", "Answer Accuracy (정답 문구 전부 포함)"),
    ("answer_coverage", "Answer Coverage (정답 문구 포함률)"),
    ("hallucination_rate", "Hallucination Rate (낮을수록 좋음)"),
    ("fabricated_article_rate", "└ 존재하지 않는 조문 인용 비율"),
    ("stale_date_rate", "시행일 오기 인용 비율 (낮을수록 좋음)"),
    ("not_found_appropriateness", "Not-found 적절성 (범위 밖)"),
    ("false_refusal_rate", "범위 내 과잉 거부율 (낮을수록 좋음)"),
    ("verify_compliance", "verify_citations 호출률"),
]
MAX_FAILURES = 15


def pct(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


def build_report(
    *,
    as_of: str,
    meta: dict,
    metrics: dict[str, dict],
    categories: dict[str, dict[str, dict]],
    scores: dict[str, list[QuestionScore]],
) -> str:
    modes = [m for m in ("system", "baseline") if m in metrics]
    lines = [f"# LexGuard 평가 결과 ({as_of})", "", f"> {DISCLAIMER} 기준일: {as_of}", ""]

    lines += ["## 실행 조건", ""]
    for key, label in (
        ("dataset", "평가셋"),
        ("reviewed_only", "검토 완료 문항만 집계"),
        ("law_db", "법령 DB 버전"),
        ("model", "모델"),
        ("claude_version", "claude CLI"),
        ("prompt_versions", "프롬프트 버전"),
        ("run_dir", "실행 폴더"),
    ):
        if meta.get(key) not in (None, ""):
            lines.append(f"- {label}: {meta[key]}")
    lines.append("")

    lines += ["## 지표 비교", "", "| 지표 | " + " | ".join(LABELS[m] for m in modes) + " |"]
    lines.append("|---|" + "---|" * len(modes))
    for name, label in METRICS:
        if all(metrics[m][name] is None for m in modes):
            continue
        lines.append(f"| {label} | " + " | ".join(pct(metrics[m][name]) for m in modes) + " |")
    for title, getter in (
        ("문항 수 (범위 내/밖)", lambda m: f"{m['counts']['in']}/{m['counts']['out']}"),
        ("응답 없음·실행 실패 문항", lambda m: str(m["failed"])),
        ("답변 JSON 파싱 실패", lambda m: str(m["parse_errors"])),
        (
            "총 인용 수 (검증 가능 / DB 밖 법령)",
            lambda m: (
                f"{m['counts']['citations']} ({m['counts']['checkable']} / {m['counts']['unverifiable']})"
            ),
        ),
    ):
        lines.append(f"| {title} | " + " | ".join(getter(metrics[m]) for m in modes) + " |")
    lines += [
        "",
        (
            "지표 정의: Precision·Recall은 인용 키가 정답 키와 같거나 상하위 관계인 비율(인용 수·정답 수 "
            "기준 합산). Hallucination은 DB로 검증할 수 있는 인용 중 존재하지 않는 조문이거나 quote가 원문과 "
            "다른 비율. 시행일 오기는 따로 센다. DB에 없는 법령(범위 밖)의 인용은 검증 불가로 분모에서 "
            "제외한다. 실행에 실패한 문항은 분모에서 제외하고 따로 센다."
        ),
        "",
    ]

    lines += ["## 카테고리별 (범위 내 문항)", ""]
    cats = sorted({c for m in modes for c, v in categories[m].items() if v["n"]})
    lines.append("| 카테고리 | " + " | ".join(f"{LABELS[m]} 정확도 / 재현율" for m in modes) + " |")
    lines.append("|---|" + "---|" * len(modes))
    for cat in cats:
        cells = []
        for m in modes:
            c = categories[m].get(cat)
            cells.append(
                "-"
                if not c
                else f"{pct(c['answer_accuracy'])} / {pct(c['citation_recall'])} (n={c['n']})"
            )
        lines.append(f"| {cat} | " + " | ".join(cells) + " |")
    lines.append("")

    lines += ["## 오답 사례", ""]
    for m in modes:
        bad = [s for s in scores[m] if s.failed or s.notes]
        lines += [f"### {LABELS[m]} — 문제가 있는 문항 {len(bad)}개", ""]
        for s in bad[:MAX_FAILURES]:
            lines.append(f"- **{s.id}** ({s.category}, {s.scope}): " + "; ".join(s.notes[:4]))
        if len(bad) > MAX_FAILURES:
            lines.append(f"- … 외 {len(bad) - MAX_FAILURES}개 (JSON 점수 파일 참고)")
        if not bad:
            lines.append("- 없음")
        lines.append("")

    lines += [
        "## 해석 시 유의",
        "",
        (
            "- Precision은 정답 키만 기준으로 하므로, 관련은 있지만 정답 목록에 없는 조문을 더 "
            "인용하면 낮아진다."
        ),
        (
            "- Baseline은 수집 범위를 알 수 없다. Not-found 적절성은 근거 없이 답하지 않는지를 "
            "보는 지표이며, Baseline의 답이 법적으로 틀렸다는 뜻이 아니다."
        ),
        (
            "- 구독 환경에서는 temperature 등 생성 파라미터를 제어할 수 없어 같은 문항도 실행마다 "
            "결과가 달라질 수 있다."
        ),
        "- 정답은 사람이 원문과 대조해 확정한 문항만 집계한다. 문항 수가 적으면 비율의 오차가 크다.",
        "",
        DISCLAIMER,
        "",
    ]
    return "\n".join(lines)
