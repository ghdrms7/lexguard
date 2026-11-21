# PRD: 보안 법령 컴플라이언스 에이전트 (가칭 `LexGuard`)

> 이 문서는 Claude Code가 단계별로 구현할 수 있도록 작성된 제품 요구사항 문서다.
> Claude Code는 **마일스톤 단위로 작업**하고, 각 마일스톤의 **완료 기준(Acceptance Criteria)**을 모두 통과한 뒤 다음 단계로 넘어간다.

---

## 0. Claude Code 작업 지침

- 한 번에 하나의 마일스톤만 구현한다. 마일스톤 시작 전 구현 계획을 먼저 제시하고 승인을 받는다.
- 모든 기능에는 테스트(`pytest`)를 함께 작성한다. 외부 API 호출은 테스트에서 mock 처리한다.
- 법령 원문을 **LLM이 생성하거나 추정해서 채워 넣지 않는다.** 법령 텍스트는 반드시 법제처 API 응답에서만 온다.
- **이 프로젝트는 Anthropic API 키를 사용하지 않는다.** Python 코드에서 LLM API(Anthropic 포함)를 호출하는 코드를 작성하지 않는다. 추론은 Pro 구독으로 로그인한 MCP 클라이언트(Claude Desktop / Claude Code)가 담당하고, 서버는 데이터·검색·검증·보고서 생성만 한다 (5.0 설계 원칙 참고).
- 법령 API 키(`LAW_OC`)는 `.env`로만 관리하고 절대 커밋하지 않는다. `.env.example`만 커밋한다.
- 실제 회사의 내부 규정은 저장소에 넣지 않는다. 샘플은 `samples/` 아래 **가상 회사** 문서만 사용한다.
- 코드 주석과 docstring은 한국어, 식별자(변수·함수명)는 영어로 작성한다.
- API 응답 구조가 이 문서와 다르면 추측해서 진행하지 말고, 실제 응답 샘플을 `tests/fixtures/`에 저장한 뒤 그에 맞춰 파서를 작성하고 차이를 보고한다.

---

## 1. 배경 및 문제 정의

### 1.1 배경
정보보안 담당자는 개인정보보호법, 정보통신망법, 신용정보법, 위치정보법, 전자금융거래법 등 다수 법령과 하위 법령(시행령·시행규칙·고시)을 기준으로 사내 정책·지침이 적법한지 반복적으로 확인해야 한다.

### 1.2 현재의 문제
| 문제 | 설명 |
|---|---|
| 반복 수작업 | 지침 검토 때마다 국가법령정보센터를 직접 찾거나 범용 AI/웹 검색을 반복 |
| AI 오답(할루시네이션) | 범용 AI는 조문 번호·보관 기간·시행일을 틀리거나 구법 기준으로 답하는 경우가 있음 |
| 하위 법령 누락 | 실무 요건은 시행령·고시(예: 안전성 확보조치 기준)에 있는데 법률만 보고 판단 |
| 개정 추적 어려움 | 법 개정 시 어떤 내부 지침 조항을 고쳐야 하는지 파악하기 어려움 |

### 1.3 해결 방향
법제처 공식 Open API의 **원문만을 근거**로 답하고, **조·항·호 단위 인용을 강제**하며, 사내 지침과 법 요건을 **매핑해 갭 분석 결과를 산출**하는 개인 AI 에이전트를 MCP 서버 형태로 구축한다.

### 1.4 기존 유사 프로젝트와의 차별점
법제처 API를 감싼 범용 법령 검색 MCP는 이미 공개되어 있다. 본 프로젝트는 **검색**이 아니라 다음에 초점을 둔다.
1. 정보보안·개인정보 분야 법령으로 범위를 한정한 **요건(Requirement) DB**
2. 사내 지침 ↔ 법 요건 **갭 분석**과 보고서 산출
3. **정확도 평가셋**으로 범용 AI 대비 성능을 수치로 검증
4. **개정 영향 분석** (법 개정 → 영향받는 내부 지침 조항)

---

## 2. 목표 및 비목표

### 2.1 목표
- G1. 대상 법령의 현행 조문을 조·항·호·목 단위로 수집·저장하고 시행일 기준으로 버전 관리한다.
- G2. 자연어 질문에 대해 근거 조문을 인용한 답변을 제공한다. 근거가 없으면 "확인 불가"로 응답한다.
- G3. 사내 지침 문서를 입력하면 법 요건별 충족 여부를 판정한 갭 분석표(엑셀)를 생성한다.
- G4. 법령 개정을 감지하고 영향받는 요건·지침 조항을 보고한다.
- G5. 평가셋으로 정확도를 측정하고 결과를 리포트로 남긴다.

### 2.2 비목표 (이번 범위에서 하지 않음)
- 법률 자문 또는 법적 효력이 있는 판단 제공 (모든 결과는 "검토 보조"로 명시)
- 판례·유권해석 전체 분석 (향후 확장 후보)
- 웹 UI (MCP 클라이언트 + CLI로 충분, 데모용 최소 화면은 선택 사항)
- 다중 사용자, 인증, 클라우드 배포

---

## 3. 사용자 및 사용 시나리오

**주 사용자**: 사내 정보보안/개인정보보호 담당자 (본인)

| ID | 시나리오 | 예시 |
|---|---|---|
| S1 | 조문 질의 | "개인정보처리시스템 접속기록은 최소 몇 년 보관해야 해?" → 기간 + 근거 고시 조항 |
| S2 | 조문 원문 조회 | "개인정보보호법 제29조 원문과 시행일 보여줘" |
| S3 | 지침 갭 분석 | 가상 회사 「개인정보 내부관리계획」 업로드 → 요건별 충족/미충족 엑셀 |
| S4 | 개정 영향 분석 | "지난달 이후 개정된 조문 중 우리 지침에 영향 있는 것?" |
| S5 | 체계 조회 | "이 법률 조항을 위임받은 시행령·고시 조항은?" |

---

## 4. 대상 법령 범위

### Phase 1 (MVP)
- 개인정보 보호법 / 시행령
- 개인정보의 안전성 확보조치 기준 (개인정보보호위원회 고시, 행정규칙)

### Phase 2 (금융 확장)
- 전자금융거래법 / 시행령
- 전자금융감독규정 (금융위원회 고시)
- 신용정보의 이용 및 보호에 관한 법률 / 시행령

### Phase 3
- 정보통신망 이용촉진 및 정보보호 등에 관한 법률 / 시행령
- 위치정보의 보호 및 이용 등에 관한 법률 / 시행령

대상 목록은 코드에 하드코딩하지 않고 `config/laws.yaml`로 관리한다.

```yaml
laws:
  - name: 개인정보 보호법
    kind: law          # law | admrul
    phase: 1
  - name: 개인정보 보호법 시행령
    kind: law
    phase: 1
  - name: 개인정보의 안전성 확보조치 기준
    kind: admrul
    phase: 1
```

### 도메인 주의사항 (구현 시 반영)
- 정보통신망법의 개인정보 관련 조항은 2020년 개정으로 개인정보보호법으로 이관되었고, 2023년 개정으로 정보통신서비스 제공자 특례가 일원화되었다. 정보통신망법 질의 시 이관된 조항이면 그 사실과 현행 근거 조항을 안내한다.
- 법률 → 시행령 → 시행규칙 → 고시의 위임 관계를 데이터로 연결한다.

---

## 5. 기능 요구사항

### 5.0 설계 원칙: LLM-free 서버 (구독 전용 운영)

비용 통제를 위해 **API 키 없이 Claude Pro 구독만으로 동작**하도록 역할을 나눈다.

| 구성요소 | 담당 | 비용 |
|---|---|---|
| MCP 서버 (Python) | 법령 수집, 조문 저장, 검색, **인용 검증**, 엑셀/리포트 생성 | 무료 (로컬) |
| MCP 클라이언트 (Claude Desktop / Claude Code, Pro 로그인) | 질문 이해, 답변 작성, 요건 분해, 충족 판정 | Pro 구독 사용량 한도 내 |
| 법제처 Open API | 법령 원문 | 무료 |
| 임베딩 모델 | 의미 검색 | 무료 (로컬 실행) |

흐름 예시 (조문 질의):
```
사용자 질문 → Claude(Pro)가 search_law / get_article 호출 → 조문 원문 수신
→ Claude가 인용 포함 답변 초안 작성 → verify_citations 호출 → 검증 통과한 인용만으로 최종 답변
```

- 서버에는 LLM 호출 코드를 두지 않는다. Claude의 행동 규칙(근거 인용 강제, 검증 도구 호출 필수, not_found 처리)은 **MCP prompts**와 `skills/` 폴더의 지침 파일로 제공한다.
- 구독 계정의 로그인 토큰을 추출해 Python 코드에서 직접 호출하는 방식은 사용하지 않는다.

### F1. 법령 수집기 (Collector)
- 법제처 국가법령정보 공동활용 Open API 사용
  - 목록 조회: `https://www.law.go.kr/DRF/lawSearch.do`
  - 본문 조회: `https://www.law.go.kr/DRF/lawService.do`
  - 공통 파라미터: `OC`(발급 ID), `target`(`law`=현행법령, `eflaw`=시행일 법령, `admrul`=행정규칙), `type`(XML 또는 JSON)
- `config/laws.yaml`의 법령을 검색 → 법령 ID/MST 확정 → 본문 수집
- 원본 응답(XML/JSON)은 `data/raw/{법령명}/{시행일}.xml`로 보존 (재현성·감사 추적)
- 요청 간 지연(기본 0.5초), 재시도(지수 백오프, 최대 3회), 타임아웃 설정
- CLI: `lexguard collect --phase 1`

### F2. 조문 파서 및 저장소 (Parser / Store)
- 조문을 **조 > 항 > 호 > 목** 계층으로 분해
- 각 단위에 고유 키 부여: `{법령ID}:{조}:{항}:{호}:{목}` (예: `PIPA:29:1:2:`)
- 저장 필드: `law_id, law_name, law_kind, article_no, article_title, paragraph_no, item_no, subitem_no, text, effective_date, promulgation_date, source_url, collected_at`
- 동일 조문의 시행일별 버전을 모두 보관하고 `is_current` 플래그로 현행 여부 표시
- 위임 관계 테이블: `delegation(from_key, to_key)` (예: 법 제29조 → 시행령 제30조 → 고시 제5조)
- 저장소: SQLite (조문 테이블 + FTS5 전문검색 인덱스)

### F3. 하이브리드 검색 (Retriever)
- 키워드 검색: SQLite FTS5 (한국어 대응을 위해 `trigram` 토크나이저 사용)
- 의미 검색: 다국어 임베딩 모델(로컬 실행 가능한 모델 우선, 예: `BAAI/bge-m3`) + `sqlite-vec` 또는 Chroma
- 두 결과를 RRF(Reciprocal Rank Fusion)로 결합, 상위 k개(기본 8) 반환
- 법령명 약칭 매핑 지원 (예: "개보법" → 개인정보 보호법, "망법" → 정보통신망법, "신정법" → 신용정보법)
- 기본은 현행 조문만 검색, 옵션으로 기준일(`as_of`) 지정 가능

### F4. 근거 인용 답변 + 인용 검증 (Answer Protocol / Verifier)
- 답변 생성은 MCP 클라이언트의 Claude(Pro)가 한다. 서버는 다음 두 가지를 제공한다.
  1. **MCP prompt `law_qa`**: "검색 도구로 받은 조문 원문만 근거로 답하고, 아래 스키마로 인용을 작성한 뒤 반드시 `verify_citations`를 호출하라"는 답변 규칙
  2. **도구 `verify_citations`**: 인용 목록을 받아 검증 결과 반환
- 인용 스키마:
```json
{
  "answer": "답변 본문",
  "citations": [
    {"key": "PIPA:29:1:", "law_name": "개인정보 보호법", "article": "제29조 제1항", "effective_date": "YYYY-MM-DD", "quote": "근거 문장 원문"}
  ],
  "confidence": "high | medium | low",
  "status": "answered | not_found"
}
```
- **`verify_citations` 검증 로직(서버, 결정적 코드)**: 각 citation의 `key`가 DB에 존재하는지, 현행(또는 `as_of` 기준) 조문인지, `quote`가 해당 조문 원문에 실제 포함되는지(공백 정규화 후 부분 문자열 일치) 확인. 반환값은 인용별 `valid / invalid + 사유`, 유효 인용이 0개이면 `status: not_found` 권고
- 검증은 LLM이 아니라 코드가 하므로, 클라이언트 모델이 바뀌어도 할루시네이션 차단 기능은 동일하게 유지된다 (면접 어필 포인트)
- 모든 응답 하단에 고정 문구: "본 결과는 검토 보조 자료이며 법률 자문이 아닙니다. 기준일: {date}"

### F5. 요건 DB (Requirement Builder)
- 조문을 **점검 가능한 요건 단위**로 분해한 데이터
- 스키마: `req_id, source_keys[], title, requirement_text, check_point, category, applies_to`
  - 예: `REQ-SAFE-005-01` / 근거: 안전성 확보조치 기준 제5조 / "접근권한 부여·변경·말소 내역을 기록하고 최소 3년 보관" / 점검 포인트: "지침에 보관 기간이 3년 이상으로 명시되어 있는가"
  - (위 기간 등 예시 수치는 반드시 수집된 원문으로 재확인 후 확정한다)
- 생성 방식: Claude Code(Pro) 세션에서 `get_article`로 조문을 읽고 요건 초안을 `data/requirements/*.yaml`로 작성 → `lexguard req validate`가 스키마와 `source_keys` 존재 여부를 검증 → **사람이 검토 후 `reviewed: true`로 확정**. 미검토 요건은 갭 분석에서 경고 표시
- 선택: ISMS-P 인증기준 항목 번호를 `category`에 매핑

### F6. 지침 갭 분석 (Gap Analyzer)
- 입력: 사내 지침 문서 (`.md`, `.docx`, `.pdf`)
- 처리 (서버 ↔ Claude 분업):
  1. [서버] `get_gap_context(file_path, laws?)`: 지침을 조항 단위로 분해하고, 요건별로 관련 지침 조항 후보를 검색(F3 재사용)해 `요건 + 법 원문 + 지침 후보 조항` 묶음을 반환. 요건 수가 많으면 페이지 단위(`page`)로 나눠 반환해 한 번의 대화에서 처리 가능한 분량으로 제한
  2. [Claude] 요건별 판정: `충족 / 부분충족 / 미충족 / 해당없음` + 판정 사유 + 지침 근거 + 법 근거 + 개선 권고
  3. [서버] `save_gap_report(document, judgments)`: 법 인용과 지침 인용을 모두 원문 포함 여부로 검증, 실패 항목은 `검증 실패`로 표시한 뒤 엑셀 생성
- 판정 규칙은 MCP prompt `gap_review`로 제공
- 출력: `reports/gap_{문서명}_{날짜}.xlsx`
  - 시트1 요약: 판정별 건수, 법령별 충족률
  - 시트2 상세: 요건ID | 법령·조항 | 요건 | 지침 해당 조항 | 판정 | 사유 | 개선 권고
  - 시트3 메타: 기준일, 법령 수집일, 모델명, 미검토 요건 목록
- CLI(판정 없이 컨텍스트만): `lexguard gap-context samples/internal_privacy_plan.md` → 사람이 직접 검토할 때 쓰는 후보 매핑표 생성

### F7. 개정 모니터링 (Amendment Watcher)
- 대상 법령의 최신 시행일/공포일을 조회해 저장된 버전과 비교
- 변경 감지 시: 신·구 조문 diff 생성 → 영향받는 요건(F5) → 해당 요건과 매핑된 지침 조항 식별
- 출력: `reports/amendment_{날짜}.md`
- CLI: `lexguard watch` (스케줄링은 OS cron 등 외부에서)

### F8. MCP 서버
Python MCP SDK(FastMCP)로 아래 도구 제공. Claude Desktop / Claude Code에 등록해 사용.

| Tool | 입력 | 출력 |
|---|---|---|
| `search_law` | `query`, `laws?`, `as_of?`, `top_k?` | 관련 조문 목록 (키, 원문, 시행일) |
| `get_article` | `law_name`, `article`, `as_of?` | 조문 원문 + 하위 항·호 + 위임 관계 |
| `verify_citations` | `citations[]`, `as_of?` | 인용별 검증 결과 |
| `get_amendment_history` | `law_name`, `article?` | 개정 이력, 신·구 조문 |
| `get_gap_context` | `file_path`, `laws?`, `page?` | 요건 + 법 원문 + 지침 후보 조항 |
| `save_gap_report` | `document`, `judgments[]` | 검증 결과 + 엑셀 경로 |
| `watch_amendments` | `since?` | 개정 영향 리포트 |

MCP prompts: `law_qa`(조문 질의 규칙), `gap_review`(갭 판정 규칙), `requirement_draft`(요건 분해 규칙)

- 모든 도구는 LLM을 호출하지 않는 결정적(deterministic) 코드로 구현한다.
- Claude Desktop의 로컬 MCP 서버 등록과 Claude Code 모두 Pro 로그인 상태에서 사용한다.

### F9. 평가 (Evaluation)
- 평가셋: `eval/dataset.jsonl`, 최소 50문항 (MVP는 30문항부터)
```json
{"id": "Q001", "question": "개인정보처리시스템 접속기록 최소 보관 기간은?", "expected_keys": ["SAFE:8:1:"], "expected_answer_contains": ["1년"], "category": "보관기간"}
```
  - 문항과 정답은 **사람이 법령 원문을 보고 작성**한다 (LLM이 정답을 만들지 않음)
- 지표
  - Citation Precision / Recall: 인용 키가 정답 키와 일치하는 비율
  - Answer Accuracy: `expected_answer_contains` 포함 여부
  - Hallucination Rate: 존재하지 않는 조문 인용 또는 원문 불일치 인용 비율 (검증 전 기준)
  - Not-found 적절성: 범위 밖 질문에 `not_found`로 응답한 비율
- 비교 대상(Baseline): 동일 모델에 MCP 도구 없이 질문한 결과
- 실행 방식 (API 키 없이):
  1. `lexguard eval prepare` → 문항별 질문 파일 생성
  2. Claude Code 비대화형 모드(`claude -p`, Pro 로그인)로 문항을 하나씩 실행해 응답을 `eval/runs/{날짜}/{id}.json`에 저장. 실행 스크립트는 `scripts/run_eval.sh`로 제공하고 문항 간 지연을 둔다. Baseline은 MCP 서버를 연결하지 않은 설정으로 실행
  3. `lexguard eval score eval/runs/{날짜}` → 응답 파싱, 인용 검증, 지표 계산 → `eval/results/{날짜}.md` (표 + 오답 사례)
- Pro 사용량 한도를 고려해 문항을 배치(예: 10문항 단위)로 나눠 실행할 수 있게 하고, 중단된 지점부터 이어서 실행(이미 응답이 있는 문항은 건너뜀)
- `claude -p`를 쓸 수 없는 상황을 대비해, Claude Desktop에서 수동으로 질문하고 응답 JSON을 붙여 넣는 수동 모드도 지원

---

## 6. 비기능 요구사항

| 구분 | 요구사항 |
|---|---|
| 보안 | API 키는 환경변수로만 관리. 로그에 키·지침 원문 전문을 남기지 않음 |
| 비용 | Anthropic API 키 미사용, 유료 외부 API 미사용. 추론은 Pro 구독 범위 내 |
| 데이터 최소화 | `get_gap_context`는 요건과 관련된 지침 조항만 반환(문서 전체 반환 금지)해 Claude에 전달되는 사내 정보를 최소화 |
| 감사 추적 | 모든 도구 호출과 검증 결과(조문 키, 시행일, 실행 시각)를 `logs/audit.jsonl`에 기록 |
| 재현성 | 원본 API 응답 보존, 모델명·프롬프트 버전 기록 |
| 성능 | `search_law` 응답 2초 이내(로컬 DB 기준), 30문항 평가 10분 이내 |
| 고지 | 모든 출력물에 "검토 보조 자료, 법률 자문 아님" 및 기준일 표기 |

---

## 7. 기술 스택

- Python 3.11+, 패키지 관리 `uv`
- MCP: 공식 Python MCP SDK (FastMCP)
- 저장소: SQLite + FTS5, 벡터는 `sqlite-vec` (대안 Chroma)
- 임베딩: 로컬 다국어 모델 (sentence-transformers)
- LLM: 서버 내 없음. MCP 클라이언트(Claude Desktop / Claude Code, Pro 구독)가 추론 담당
- 문서 파싱: `python-docx`, `pypdf`
- 리포트: `openpyxl`
- CLI: `typer`
- 테스트: `pytest`, `respx` 또는 `responses`(HTTP mock)
- 품질: `ruff`, `mypy`(선택)

---

## 8. 디렉터리 구조

```
lexguard/
├── CLAUDE.md                 # Claude Code용 프로젝트 규칙 (0장 내용 요약)
├── PRD.md
├── README.md
├── .env.example              # LAW_OC= (Anthropic API 키 없음)
├── pyproject.toml
├── config/
│   ├── laws.yaml
│   └── aliases.yaml          # 법령 약칭
├── src/lexguard/
│   ├── collector/            # F1
│   ├── parser/               # F2
│   ├── store/                # F2 DB 스키마, 마이그레이션
│   ├── retriever/            # F3
│   ├── verifier/             # F4 인용 검증
│   ├── requirements/         # F5
│   ├── gap/                  # F6 컨텍스트 생성 + 리포트 저장
│   ├── watcher/              # F7
│   ├── prompts/              # MCP prompts (law_qa, gap_review, requirement_draft)
│   ├── mcp_server.py         # F8
│   └── cli.py
├── skills/                   # Claude Code/Desktop용 사용 지침 (답변 규칙)
├── scripts/
│   └── run_eval.sh           # claude -p 기반 평가 실행
├── data/
│   ├── raw/                  # API 원본 (gitignore)
│   ├── lexguard.db           # (gitignore)
│   └── requirements/         # 요건 YAML (커밋)
├── samples/                  # 가상 회사 지침
├── eval/
│   ├── dataset.jsonl
│   └── results/
├── reports/                  # (gitignore)
└── tests/
    └── fixtures/             # API 응답 샘플
```

---

## 9. 마일스톤 및 완료 기준

### M0. 프로젝트 초기화
- [ ] 디렉터리 구조, `pyproject.toml`, `CLAUDE.md`, `.env.example`, `.gitignore` 생성
- [ ] `lexguard --help` 실행 가능
- [ ] `pytest` 통과 (빈 테스트 포함)

### M1. 수집기 + 파서 (Phase 1 법령)
- [ ] `lexguard collect --phase 1` 실행 시 3개 법령 원본이 `data/raw/`에 저장
- [ ] 파서가 조·항·호·목을 분해해 DB 저장, 개인정보 보호법 전체 조문 수가 원문과 일치
- [ ] 행정규칙(안전성 확보조치 기준) 수집 및 파싱 정상 동작
- [ ] 파서 단위 테스트: fixture 기반, 항·호가 있는 조문/없는 조문/삭제 조문 케이스 포함
- [ ] `lexguard show "개인정보 보호법" 29` 로 조문 원문 출력

### M2. 검색 + 인용 검증
- [ ] 하이브리드 검색 구현, 약칭 검색 동작 (`lexguard search "질문"`)
- [ ] `lexguard verify citations.json` 으로 인용 검증 실행
- [ ] 인용 검증 테스트: 존재하지 않는 키, 원문에 없는 quote, 구법 조문 인용이 `invalid`로 판정되는지 확인
- [ ] 코드베이스에 LLM API 호출 코드가 없음을 확인 (`anthropic`, `openai` 패키지 미의존)

### M3. MCP 서버 + 답변 규칙
- [ ] `search_law`, `get_article`, `verify_citations` 도구와 `law_qa` prompt 제공
- [ ] README에 Claude Desktop / Claude Code 등록 방법 기재 (Pro 로그인 기준)
- [ ] Claude에서 S1, S2 시나리오 수동 확인: 답변에 인용이 있고 `verify_citations`가 호출되는지
- [ ] 범위 밖 질문(예: "근로기준법 연차 일수")에 확인 불가로 응답하는지 확인

### M4. 평가 체계
- [ ] 30문항 평가셋 템플릿 + 작성 가이드 (`eval/README.md`)
- [ ] `lexguard eval prepare`, `scripts/run_eval.sh`(배치·재개 지원), `lexguard eval score` 구현
- [ ] 본 시스템 vs Baseline 지표 비교표 생성, 오답 사례 포함
- [ ] 수동 모드(응답 JSON 붙여넣기) 동작

### M5. 요건 DB + 갭 분석
- [ ] Phase 1 법령 요건 초안 YAML 생성, 검토 플래그 동작
- [ ] 가상 회사 「개인정보 내부관리계획」 샘플 작성 (의도적으로 미충족 항목 3~5개 포함)
- [ ] `get_gap_context`, `save_gap_report` 도구와 `gap_review` prompt 추가
- [ ] Claude(Pro)로 갭 분석 실행 시 3개 시트 엑셀 생성, 의도한 미충족 항목을 탐지
- [ ] 판정에 포함된 잘못된 인용이 `검증 실패`로 표시되는지 테스트

### M6. 개정 모니터링
- [ ] 저장 버전과 최신 버전 비교, diff 생성
- [ ] 영향받는 요건·지침 조항 리포트 생성
- [ ] 테스트: 구버전 fixture를 넣어 변경 감지 확인
- [ ] `get_amendment_history`, `watch_amendments` MCP 도구 추가

### M7. 금융·기타 법령 확장 (Phase 2, 3)
- [ ] `laws.yaml`에 추가만으로 수집·검색 동작 (코드 수정 최소화)
- [ ] 정보통신망법 이관 조항 안내 로직
- [ ] 평가셋 50문항 이상으로 확장, 법령별 지표 분리

### M8. 포트폴리오 마감
- [ ] README: 문제 정의 → 아키텍처 다이어그램 → 사용법 → 평가 결과 → 한계 및 향후 계획
- [ ] 샘플 갭 분석 보고서, 평가 결과 리포트 커밋
- [ ] 데모 시나리오 스크립트 (`docs/demo.md`)

---

## 10. 리스크 및 대응

| 리스크 | 대응 |
|---|---|
| API 응답 구조가 법령·행정규칙별로 다름 | fixture 우선 확보, 파서를 타입별로 분리 |
| 별표·서식에 핵심 요건이 있는 경우 (예: 고시 별표) | M1에서는 존재 여부만 표시, 별도 마일스톤으로 별표 파싱 검토 |
| LLM이 요건을 잘못 분해 | 사람 검토 플래그 필수, 미검토 요건 경고 |
| 판정의 일관성 부족 | 판정 기준을 MCP prompt로 고정·버전 관리, 평가셋으로 회귀 확인 (구독 환경에서는 temperature 등 생성 파라미터를 직접 제어할 수 없음) |
| Pro 사용량 한도 도달 | 갭 분석은 페이지 단위로 분할, 평가는 배치·재개 방식으로 실행 |
| 클라이언트가 검증 도구를 건너뜀 | `save_gap_report`는 서버에서 검증을 강제 실행, 질의 응답은 prompt 규칙 + 평가 지표로 준수율 측정 |
| 하위 법령 위임 관계 누락 | 법령 체계도 API 활용 검토, 수동 매핑 YAML 병행 |
| API 일일 트래픽 제한 | 로컬 DB 캐싱, 증분 수집 |

---

## 11. 성공 지표

- Citation Precision 90% 이상, Hallucination Rate(검증 후) 0%
- Baseline 대비 Answer Accuracy 개선폭을 수치로 제시
- 가상 지침의 의도적 미충족 항목 탐지율 100%
- 지침 1건 검토 시간: 수작업 대비 단축 효과를 README에 기재

---

## 12. 사전 준비 (사람이 할 일)

1. 국가법령정보 공동활용(open.law.go.kr) 회원가입 및 Open API 활용 신청 → `OC` 값 확보
2. Claude Desktop 설치 및 Pro 계정 로그인, Claude Code Pro 계정 로그인 (Anthropic API 키는 발급하지 않음)
3. 평가셋 문항과 정답 작성 (원문 직접 확인)
4. 요건 DB 초안 검토
