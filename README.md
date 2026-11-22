# LexGuard

정보보안·개인정보 법령을 근거로 사내 지침을 검토하는 개인 법률 AI 에이전트 (MCP 서버).
서버는 LLM을 호출하지 않으며, 법령 수집·검색·인용 검증·보고서 생성만 담당한다.

> 본 프로젝트의 결과는 검토 보조 자료이며 법률 자문이 아닙니다.

## 문제 정의

보안·개인정보 담당자는 개인정보 보호법, 정보통신망법, 신용정보법, 전자금융거래법 같은 여러 법령과 그 시행령·고시를 기준으로 사내 지침이 적법한지 반복해서 확인한다. 이때 생기는 문제는 세 가지다.

1. **LLM에게 그냥 물으면 조문을 지어내거나 옛 문구를 인용한다.** 법령은 자주 개정되는데 LLM은 개정 전 문구와 시행일을 섞는다.
2. **지침과 법 요건의 대조가 수작업이다.** 지침 한 건을 읽고 요건마다 충족 여부를 표로 정리하는 데 시간이 든다.
3. **개정 추적이 어렵다.** 법이 바뀌었을 때 어떤 지침 조항을 고쳐야 하는지 알기 어렵다.

LexGuard는 법령 원문과 인용 검증을 **결정적 코드**가 맡고, 요건 충족 여부의 판단과 답변 작성은 MCP 클라이언트(Claude Code/Desktop)가 맡는 구조로 이 문제를 줄인다.

## 설계 원칙

- **법령 텍스트는 법제처 Open API 응답에서만 온다.** LLM이 조문을 생성·추정해 채우지 않는다. 서버는 수집한 원문만 돌려준다.
- **서버는 LLM을 호출하지 않는다.** Anthropic API 키도, Python 코드 안의 LLM 호출도 없다(테스트가 의존성을 검사한다). 판단은 구독 환경의 Claude가 하고, 서버는 그 결과를 검증한다.
- **인용은 검증을 통과해야 한다.** 조문 키 존재, 현행(또는 기준일) 버전, 인용문(quote)이 원문에 한 글자도 다르지 않게 들어 있는지를 코드가 확인한다.
- **사람 검토를 거친다.** 요건 DB와 평가셋은 초안(`reviewed: false`)으로 만들고 사람이 확정해야 정식 집계에 들어간다. 미검토 요건은 리포트에 경고로 표시된다.
- **모든 출력에 "검토 보조 자료, 법률 자문 아님"과 기준일을 표기한다.**

## 아키텍처

```mermaid
flowchart LR
    API["법제처 Open API<br/>(법령·행정규칙·연혁)"] --> COL["수집·파서<br/>collector / parser"]
    COL --> DB[("SQLite + FTS5<br/>+ bge-m3 임베딩<br/>시행일별 버전")]
    REQ["요건 DB (YAML)<br/>사람 검토 플래그"] --> SRV
    DB --> SRV["LexGuard MCP 서버<br/>(LLM 호출 없음)"]
    SRV <-->|"MCP 도구·prompt"| CL["Claude Code / Desktop<br/>(판단·답변 작성)"]
    SRV --> VER["인용 검증기<br/>키·현행·quote 원문 대조"]
    SRV --> OUT["갭 분석 엑셀<br/>개정 영향 리포트"]
    DOC["사내 지침 (.md/.txt)"] --> SRV
```

| 구성 | 역할 |
|---|---|
| `collector`, `parser` | 법제처 API 수집(재시도·OC 마스킹), 법령/행정규칙 본문을 조·항·호·목 단위로 파싱, 시행일별 버전 저장 |
| `store`, `retriever` | SQLite 저장, 키워드(FTS5 trigram) + 의미(bge-m3) 하이브리드 검색(RRF), `as_of` 기준일 조회 |
| `verifier` | `verify_citations`: 키 존재·현행·quote 원문 포함·법령명 검사 |
| `requirements`, `gap` | 요건 DB 검증, 지침 조항 분해·후보 검색, 판정 검증, 엑셀 생성 |
| `watcher` | 시행일 버전 비교(diff), 영향 요건 매핑, 개정 리포트 |
| `evaluation` | 평가셋·`claude -p` 실행·채점(Citation Precision/Recall, Hallucination 등) |
| `mcp_server` | MCP 도구 7개와 prompt 3개(`law_qa`, `requirement_draft`, `gap_review`) |

대상 법령: 개인정보 보호법·시행령, 안전성 확보조치 기준(Phase 1), 전자금융거래법·시행령, 전자금융감독규정, 신용정보법·시행령(Phase 2), 정보통신망법·시행령, 위치정보법·시행령(Phase 3). `config/laws.yaml`로 관리한다.

자세한 요구사항은 [docs/PRD.md](docs/PRD.md), 구현 계획과 마일스톤별 결과는 [docs/PLAN.md](docs/PLAN.md), 데모 시나리오는 [docs/demo.md](docs/demo.md), 샘플 산출물은 [samples/reports/](samples/reports/) 참고.

## 시작하기

```
uv sync                      # 기본 설치 (수집·파싱·키워드 검색·인용 검증)
uv sync --extra semantic     # 의미 검색용 (sentence-transformers, sqlite-vec). 모델 캐시 약 4GB
cp .env.example .env         # LAW_OC 값 입력 (국가법령정보 공동활용 Open API 신청 후 발급)
uv run lexguard --help
uv run pytest
```

데이터를 처음 만들 때는 `collect`(Phase 1~3 각각)와 `index` 순서로 실행한다. 임베딩은 법령 전체에 수십 분이 걸린다.

## 사용법

```
lexguard collect --phase 1            # 법제처 API에서 법령 수집 → data/raw, data/lexguard.db
lexguard show "개보법" 29             # 조문 원문 (약칭·'7의2' 형태 가능, -p 로 항 지정)
lexguard index                        # 의미 검색용 임베딩 생성 (처음엔 bge-m3 다운로드)
lexguard search "접속기록 보관 기간"   # 키워드 + 의미 검색 (RRF). --no-semantic 으로 키워드만
lexguard verify citations.json        # 인용 검증 (key 존재·현행·quote 원문 포함)
lexguard eval check|prepare|run|import|score  # 평가 (eval/README.md)
lexguard req validate|list|sheet|approve      # 요건 DB 검증·검토·확정 (data/requirements/*.yaml)
lexguard gap-context samples/internal_privacy_plan.md   # 지침 ↔ 요건 후보 매핑표 (판정 없음)
lexguard gap-report 지침.md 판정.json                    # 판정 JSON을 검증해 갭 분석 엑셀 생성
lexguard collect --phase 1 --history  # 과거·시행예정 시행일 버전까지 수집 (법령만)
lexguard watch [--since 날짜] [--guideline 지침.md]  # 새 개정 확인 → reports/amendment_{날짜}.md
lexguard serve                        # MCP 서버 (stdio). 직접 실행할 일은 거의 없고 Claude가 띄운다
```

`verify` 입력은 인용 배열 또는 `{"citations": [...]}` 이며, 인용 하나는 다음 형태다.

```json
{"key": "SAFE:8:1::", "law_name": "개인정보의 안전성 확보조치 기준", "article": "제8조 제1항",
 "effective_date": "2026-07-01", "quote": "접속기록을 1년 이상 보관"}
```

키 형식은 `{법령코드}:{조}:{항}:{호}:{목}` 이다 (분기 조문은 `7-2`, 분기 호는 `1-2`). 법령코드는 `PIPA`, `PIPA-DEC`, `SAFE`, `EFTA`, `EFTA-DEC`, `EFSR`, `CREDIT`, `CREDIT-DEC`, `ICNA`, `ICNA-DEC`, `LIPA`, `LIPA-DEC`.

## MCP 서버 등록

서버는 법령 DB를 읽기만 하고(`save_gap_report`와 `watch_amendments`는 `reports/`에 새 파일만 만든다) `LAW_OC`가 필요 없다(설정에 비밀값이 들어가지 않는다). 먼저 `collect`와 `index`로 DB를
만들어 두어야 한다. 아래 `F:\.claude\law`는 이 저장소 경로로 바꾼다. Claude가 `uv`를 PATH에서 찾지 못할 수
있어서 가상환경의 실행 파일을 직접 가리킨다.

### Claude Code

```
claude mcp add lexguard --scope user -- F:\.claude\law\.venv\Scripts\lexguard.exe serve
claude mcp list
```

등록 후 Claude Code에서 `/mcp__lexguard__law_qa` 로 답변 규칙 prompt를 쓸 수 있고, `skills/lexguard-law-qa/`를
`~/.claude/skills/`에 복사하면 법령 질문에 규칙이 자동으로 적용된다.

### Claude Desktop (Windows)

`claude_desktop_config.json`의 `mcpServers`에 추가하고 Desktop을 재시작한다. 설정 파일 위치는 설치 방식에 따라 다르다.

- 일반 설치: `%APPDATA%\Claude\claude_desktop_config.json`
- Microsoft Store 설치: `%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "lexguard": {
      "command": "F:\\.claude\\law\\.venv\\Scripts\\lexguard.exe",
      "args": ["serve"]
    }
  }
}
```

답변 규칙은 Desktop의 "+" 메뉴 → 커넥터/MCP prompt에서 `law_qa`를 선택해 대화에 넣는다.

### 동작 메모

- 서버 시작 직후 의미 검색 모델을 백그라운드로 올린다(약 12~40초). 그 전의 검색은 키워드 결과만 돌려주며
  응답의 `semantic_ready: false`와 `guidance`로 알린다.
- 모든 도구 호출은 `logs/audit.jsonl`에 기록된다(조문 키·시행일·검증 결과만, quote 원문은 남기지 않음).
- 도구: `search_law`, `get_article`, `verify_citations`, `get_gap_context`, `save_gap_report`,
  `get_amendment_history`, `watch_amendments`. prompt: `law_qa`, `requirement_draft`, `gap_review`.

## 갭 분석 (사내 지침 ↔ 법 요건)

서버가 후보를 모으고 판정을 검증하며, 충족 여부의 판단은 Claude가 한다. 지침은 `.md`/`.txt`만 읽는다.

1. `lexguard req validate`로 요건 DB(`data/requirements/*.yaml`)를 점검한다. 요건은 초안(`reviewed: false`)이며,
   `lexguard req sheet`로 만든 검토 시트를 원문과 대조한 뒤 `lexguard req approve REQ-...`로 확정한다.
   미검토 요건은 갭 분석에서 경고로 표시된다.
2. Claude Code 또는 Desktop에서 `gap_review` prompt를 선택하고 지침 파일 경로를 넘긴다
   (Code: `/mcp__lexguard__gap_review`, `skills/lexguard-gap-review/`를 `~/.claude/skills/`에 복사하면 자동 적용).
3. Claude가 `get_gap_context`를 페이지별로 가져와 요건별 판정을 만들고, `save_gap_report`로 제출한다.
   서버가 법 인용과 지침 quote를 원문과 대조해 실패한 판정을 `검증 실패`로 표시하고, 마지막에
   `reports/gap_{문서명}_{날짜}.xlsx`(요약/상세/메타 3시트)를 만든다.
4. Claude 없이 직접 검토하려면 `lexguard gap-context 지침.md --out reports/후보.md`로 후보 매핑표를 만들고,
   판정을 JSON으로 써서 `lexguard gap-report`로 엑셀을 만든다.

`get_gap_context`는 문서 전체가 아니라 요건과 관련된 후보 조항만 돌려준다. 실제 사내 지침을 분석하면 그 조항들이
Claude로 전달되므로 `samples/`의 가상 문서로 먼저 시험하고, `reports/`는 커밋하지 않는다(`.gitignore`).

## 개정 모니터링

`lexguard collect --phase 1 --history`로 법령(법·시행령)의 최근 시행일 버전과 시행예정 버전을 받아 둔다.
행정규칙(안전성 확보조치 기준)은 법제처가 시행일 이력을 주지 않아 현행만 저장되고, 이후 개정부터 쌓인다.
`lexguard watch`는 법제처에서 새 버전이 나왔는지 확인해 수집한 뒤, 변경된 조문을 근거로 하는 요건과
(지침을 주면) 후보 지침 조항을 `reports/amendment_{날짜}.md`로 만든다. 주기 실행은 OS 스케줄러에 맡긴다.
Claude에서는 `get_amendment_history`(신·구 조문)와 `watch_amendments`(저장된 버전 비교, 수집 없음)를 쓴다.
`<개정 …>` 표기만 바뀐 조문은 영향 분석에서 제외한다.

## 평가

LexGuard(MCP 연결)와 Baseline(같은 모델, 도구 없음)을 같은 문항으로 비교한다. 응답은 구독 로그인 상태의 `claude -p`로 모으고(Anthropic API 키 없음), 채점은 이 저장소의 결정적 코드가 한다. 지표 정의와 평가셋 작성·검토 절차는 [eval/README.md](eval/README.md)에 있다.

| 지표 | 정의 |
|---|---|
| Citation Precision / Recall | 인용 중 정답 근거인 비율 / 정답 근거 중 인용된 비율 |
| Hallucination Rate | 존재하지 않는 조문 또는 원문과 다른 quote 인용의 비율 (수집하지 않은 법령 인용은 "검증 불가"로 분리) |
| Answer Accuracy / Coverage | 정답 문구를 모두 포함한 비율 / 포함한 문구 비율 (핵심어 포함 방식) |
| 시행일 오기율 | 현행이 아닌 시행일로 인용한 비율 (환각과 별도) |
| Not-found 적절성 | 범위 밖 질문에 `확인 불가`로 답한 비율, 범위 안 질문에 거절한 비율 |
| `verify_citations` 호출률 | 최종 답변 전에 검증 도구를 호출한 비율 |

**정식 결과** (2026-11-21, 사람이 확정한 30문항: 범위 내 28 · 범위 밖 2, 문항당 1회 실행, 모델 claude-sonnet-5-5, 프롬프트 `law_qa/3`). 전체 표와 오답 사례는 [eval/results/2026-11-21.md](eval/results/2026-11-21.md).

| 지표 | LexGuard (MCP 연결) | Baseline (도구 없음) |
|---|---|---|
| Citation Precision | 78.0% | 60.0% |
| Citation Recall | 94.1% | 66.7% |
| Answer Accuracy (정답 문구 전부 포함) | 89.3% | 64.3% |
| Answer Coverage | 97.9% | 86.5% |
| Hallucination Rate | 0.0% | 93.2% |
| 시행일 오기 | 0.0% | 57.6% |
| 범위 밖 질문 `확인 불가` | 2/2 | 0/2 |
| `verify_citations` 호출률 | 93.3% | - |

읽을 때 유의할 점:
- **정답 문구를 결과를 본 뒤에 조정했다.** 1차 평가에서 오답 13개를 살펴 보니 대부분이 표현 차이(예: "복구 또는 재생" ↔ "복구·재생")였고, 문구 11개를 줄였다. 조정 전후의 문구와 점수는 [eval/README.md](eval/README.md)의 변경 이력과 `eval/results/`의 원본 파일에 그대로 남겼다. 조정 이후에는 문구를 바꾸지 않았다.
- **결과가 실행마다 흔들린다.** 같은 문구로 채점해도 1차 92.9%, 2차(프롬프트 `law_qa/3`) 89.3%였다. 문항당 1회라 이 차이는 노이즈 범위이고, 프롬프트 변경으로 정확도가 올랐다고 말할 수 없다. 뚜렷한 개선은 빈 `quote`가 사라져 환각이 8.1%에서 0.0%가 된 것뿐이다.
- **Baseline 환각 93.2%는 "검증 가능한 인용 중 현행 원문과 다른 비율"이다.** 개정 전 문구와 시행일을 인용한 경우가 대부분이며, Baseline의 답이 법적으로 틀렸다는 뜻이 아니다.
- **Citation Precision 78.0%는 목표 90%에 못 미친다.** 정답 목록에 없지만 관련 있는 조문(상위 조·시행령)도 함께 인용하기 때문이다. Recall(94.1%)은 높다.
- **남은 오답 3개:** Q012·Q019는 뜻이 맞고 표기만 달랐고(예: "법령상 구체적 허용"), Q027(신용정보법 시행령의 예외 기간)은 시행령을 확인하지 않은 실제 누락이다.
- **범위 밖 2문항에서는 `verify_citations`를 호출하지 않았다.** 근거가 없어 `확인 불가`로 답한 문항이라 실질 문제는 아니지만, "반드시 호출한다"는 프롬프트 규칙을 지키지 않은 것이다.
- 정확도는 핵심어 포함 방식이고, 카테고리별 문항은 1~4개라 분류별 수치는 참고용이다. Baseline 답변은 1차 실행의 것을 최종 비교에 썼다.

**반복 평가 (2026-11-22, 3회).** 같은 조건으로 3회 더 실행하고 신규 10문항(Q031~Q040, 결과를 보기 전에 작성)을 추가해 40문항으로 측정했다. 전체 표는 [eval/results/2026-11-22_반복3회.md](eval/results/2026-11-22_반복3회.md).

| 지표 (3회 평균, 최소~최대) | LexGuard | Baseline |
|---|---|---|
| Answer Accuracy (40문항) | 94.6% (3회 모두 같음, 문항 수정 후) · 수정 전 89.2% | 64.9% (56.8~70.3) |
| Citation Recall | 97.3% (96.8~98.4) | 64.0% (61.3~66.1) |
| Hallucination Rate | 0.1% (0.0~0.4) | 87.0% (85.9~87.8) |
| 시행일 오기 | 0.0% | 44.3% (37.6~51.3) |
| Citation Precision, 기존 30문항 (정답 키+허용 키) | 87.0% (86.5~87.9) | 66.8% |
| **Citation Precision, 신규 10문항 (독립)** | **42.5%** (40.4~43.5) | 49.0% |

- **환각·시행일 오기·Recall의 차이는 3회 모두 같은 방향이다.** Accuracy는 LexGuard가 매 회 같고 Baseline은 회차마다 달랐다.
- **Precision은 목표 90%를 달성하지 못했다.** 앞서 초과 인용 42건을 사람이 확인해 27건을 허용 키로 인정하자 1회 실행 값이 92.1%가 됐지만, 그 허용 키는 그 응답을 보고 정한 것이라 과적합이다. 3회 평균은 87.0%이고, 결과를 보기 전에 쓴 신규 10문항에서는 42.5%다. 원인은 틀린 인용이 아니라(환각 0%) 정답 키로 잡은 항 하나 외에 같은 조의 다른 항·시행령·벌칙 조문까지 인용하는 습성이다.
- 신규 10문항에서는 Baseline의 Precision이 더 높았다. Baseline은 인용 수 자체가 적다. Precision만 따로 읽으면 안 된다.
- **문항 수정(결과를 본 뒤, 2026-11-22):** Q033은 질문이 묻지 않은 "질권"(제6조 제3항 제4호)을 정답 문구로 요구해 3회 모두 오답이었다. Q024는 법조문 표기 "유출등의 가능성"을 그대로 요구해 "유출 가능성"이라고 쓴 답변을 오답 처리했다. Q027은 표현이 달라지는 "가명처리 시 정한 기간"을 요구했다. 세 문항의 문구만 고쳐 같은 응답을 다시 채점했다(LLM 호출 없음). Accuracy는 **89.2% → 94.6%**이고 Baseline은 그대로 64.9%다. 응답을 본 뒤 기준을 고친 것이므로 이 상승은 시스템 개선이 아니고, 수정 전 값(`eval/results/2026-11-22-r1~r3.md`)과 수정 후 값(`...-문항수정후.md`)을 모두 남긴다.
- Q027은 시행령 예외 중 "신용평가모형" 항목 등을 답변이 빼서 3회 모두 오답이다. 실제 누락이라 문구를 그대로 두었다.
- 표본이 작다(신규 10문항, 범위 내 9). 이 수치로 "개선됐다"고 말할 수 없고, 개선 방향의 후보는 `law_qa` 프롬프트에 "묻는 내용의 직접 근거만 인용"을 추가하는 것이다. 바꾸면 새 문항으로 다시 재야 한다.

이 5문항에서 두 조건의 차이는 "답이 맞는가"가 아니라 "근거가 현행 원문과 일치하는가"에서 나타났다. 도구 없이 답한 응답이 현행 조문에 없는 "월 1회 이상 점검"을 답한 사례도 확인했다(상세는 [docs/PLAN.md](docs/PLAN.md) M4).

## 갭 분석 결과 예시

가상 회사의 내부 관리계획([samples/internal_privacy_plan.md](samples/internal_privacy_plan.md))에 의도한 미충족 5개를 넣고 Claude로 분석했다(1회 실행, [결과 엑셀](samples/reports/gap_internal_privacy_plan_20261121.xlsx)).

- 요건 56개 중 충족 38 · 부분충족 4 · 미충족 5 · 해당없음 9, 검증 실패·판정 누락 0건. 요건 56개는 모두 사람이 검토해 확정했다.
- 의도한 미충족 5개(접속기록 6개월 보관, 접근권한 내역 1년 보관, 외부 접속 추가 인증 없음, 비밀번호 복호화 가능 암호화, 자동 접속 차단 규정 없음)와 부분충족 2개(교육, 저장장치 폐기), 해당없음 9개가 정답표와 모두 일치했다.
- 의도하지 않았지만 법 원문에 근거가 있는 부분충족 2건(처리방침의 보존근거 누락, 유출 통지의 정보주체 법적 권리 안내 누락)이 나왔고, 사람이 원문과 대조해 정답표에 추가했다.
- **이 수치는 독립 측정이 아니다.** 이번 실행은 정답표를 이미 알고 있는 상태에서 수행했다. 1차 실행(2026-11-05)에서는 의도한 미충족 5개를 모두 탐지하고 정답표 밖의 부분충족 2건을 냈다. 탐지율을 주장하려면 정답표를 모르는 상태의 반복 실행이 필요하다.
- 1회 실행이라 반복 시 일관성은 측정하지 않았다.

## 한계

- **갭 분석 시 지침 내용이 Claude(Anthropic)로 전송된다.** 서버 코드는 외부로 아무것도 보내지 않지만, 분석하려면 지침 발췌가 Claude의 대화에 올라간다. 실제 회사 기밀 문서에는 조직의 보안 정책과 Anthropic 약관에 따라 사용 여부를 먼저 판단해야 한다. 식별 정보 마스킹은 아직 구현하지 않았다.
- **법령 개정 수집은 수동이다.** `uv run lexguard watch --refresh`를 직접 실행해야 최신 법령이 반영된다.

- **요건 DB는 Phase 1 법령만 다룬다.** 요건 56개는 LLM이 원문을 보고 초안을 만들고 사람이 확정했다(2026-11-21). 새 법령(Phase 2·3)의 요건은 만들지 않았다. 개정 법령의 새 조항(예: 개인정보 보호법 제34조 제2항 유출 가능성 통지)은 요건에 없어 갭 분석이 점검하지 못한다.
- **별표·서식은 파싱하지 않는다.** 고시의 별표에 핵심 요건이 있는 경우를 놓칠 수 있다. 전자금융감독규정 등이 영향을 받는다.
- **행정규칙은 시행일 이력 API가 없다.** 안전성 확보조치 기준·전자금융감독규정은 수집 이후의 개정부터 쌓인다. 법·시행령은 `--history`로 구버전을 받는다.
- **위임 관계 데이터가 비어 있다.** 법률 → 시행령 → 고시의 연결은 아직 구축하지 않았고 도구가 "구축되지 않음"이라고 안내한다.
- **정보통신망법 이관 조항의 대응 관계를 제공하지 않는다.** 수집 데이터에 대응 정보가 없어 삭제된 조문에는 삭제일과 안내 메모만 붙는다.
- **채점은 핵심어 포함 방식이다.** 조건과 결과의 연결이 틀린 답(예: "5만명 미만이면 2년")은 구분하지 못한다. 환각률은 인용 검증 기반이라 이 한계와 무관하다.
- **판정의 일관성은 보증되지 않는다.** 구독 환경에서는 생성 파라미터를 제어할 수 없어 실행마다 판정이 달라질 수 있다. 갭 분석은 1회 실행만 확인했다.
- **갭 분석은 `.md`/`.txt` 지침만 읽는다.** `.docx`/`.pdf`는 지원하지 않는다. 후보 조항 검색은 키워드 방식이라 표현이 많이 다른 조항은 놓칠 수 있다.
- **Claude Desktop에서의 도구 호출은 검증하지 않았다.** 커넥터 목록에 나타나는 것까지만 확인했고, 실제 도구 호출은 Claude Code(`claude -p`)에서만 확인했다.
- **시행일이 미래인 개정**은 수집하지만 검색·인용 검증의 기본 기준은 현행 버전이다(`as_of`로 지정).

## 향후 계획

- 평가셋 50문항 이상 확장과 법령별 지표 분리, 시행일(`as_of`) 문항 추가
- 새 법령의 요건 DB, 별표 파싱, 위임 관계 데이터(법령 체계도 API 활용 검토)
- `.docx`/`.pdf` 지침 입력, 판정의 반복 실행 일관성 측정

## 성공 지표 (PRD) 현황

| 지표 | 목표 | 현황 |
|---|---|---|
| Citation Precision | 90% 이상 | **미달.** 기존 30문항 87.0%(허용 키 보정 후, 3회 평균), 결과를 보기 전에 만든 신규 10문항 42.5%. 같은 조의 다른 항·시행령까지 인용하는 영향이며 Recall은 97.3% |
| Hallucination Rate (검증 후) | 0% | 0.1% (40문항 3회 평균, 0.0~0.4%). 최대 0.4%는 r2의 quote 1건 불일치. 이전 실행은 8.1%였고 빈 quote가 원인이었다 |
| Baseline 대비 Answer Accuracy 개선폭 | 수치로 제시 | 94.6% vs 64.9% (+29.7%p, 40문항 3회 평균, 핵심어 방식, 문항 수정 후. 수정 전 89.2%, +24.3%p). Baseline은 56.8~70.3%로 흔들림 |
| 의도한 미충족 탐지율 | 100% | 5/5 + 부분충족 2/2, 해당없음 9/9 (정답표를 알고 한 실행이라 독립 측정 아님, 1차 실행도 5/5) |
| 지침 1건 검토 시간 단축 | README에 기재 | 수작업 시간 미측정 (도구 실행은 지침 1건에 Claude 한 번의 대화로 완료) |
