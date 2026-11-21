# LexGuard 데모 시나리오

> 본 프로젝트의 결과는 검토 보조 자료이며 법률 자문이 아닙니다. 아래 명령 출력은 실제 실행 결과이고, Claude의 응답 본문은 실행마다 달라질 수 있어 "무엇을 확인하는가"만 적는다.

준비: `uv sync --extra semantic`, `.env`에 `LAW_OC`, `lexguard collect --phase 1` (필요하면 `--phase 2`, `--phase 3`), `lexguard index`, MCP 등록(README "MCP 서버 등록"). 샘플 지침은 가상 회사 문서다(`samples/internal_privacy_plan.md`).

## 시나리오 1. 법령 질의와 인용 검증 (약 5분)

목적: 조문을 지어내지 않고, 현행 원문으로 답하며, 인용이 검증을 통과하는지 확인한다.

1. 먼저 도구 없이 원문을 직접 본다 (정답 기준).
   ```
   $ lexguard show "안전성 확보조치 기준" 8 -p 1
   개인정보의 안전성 확보조치 기준 (시행일 2026-07-01, 키 접두어 SAFE)
   제8조(접속기록의 보관 및 점검)
     ① 개인정보처리자는 개인정보처리시스템에 접속한 자(다만, 정보주체는 제외한다)의 접속기록을 1년 이상 보관ㆍ관리하여야 한다. 다만, 다음 각 호의 어느 하나에 해당하는 경우에는 2년 이상 보관ㆍ관리하여야 한다.
       1. 5만명 이상의 정보주체에 관한 개인정보를 처리하는 개인정보처리시스템에 해당하는 경우
       …
   ```
2. Claude Code에서 `/mcp__lexguard__law_qa`를 선택하고 질문한다.
   - "개인정보처리시스템 접속기록은 최소 몇 년 보관해야 해? 2년 이상 보관해야 하는 경우도 알려줘."
   - 확인할 것: 답변 근거가 `SAFE:8:1::`이고, 마지막에 `verify_citations`를 호출했으며, 인용 quote가 위 원문과 같은가.
3. 검증기를 직접 확인한다. 아래 세 인용 중 하나만 통과해야 한다.
   ```
   $ lexguard verify citations.json
   [OK  ] SAFE:8:1:: — 확인됨
   [FAIL] SAFE:8:1:: — quote가 해당 조문 원문에 없음      (원문과 다른 "6개월 이상 보관")
   [FAIL] SAFE:99:1:: — 존재하지 않는 조문 키
   유효 1/3건, 권고 status: answered
   ```
4. 범위 밖 질문: "근로기준법상 연차 유급휴가 일수는?"
   - 확인할 것: `unsupported_laws`에 근로기준법이 표시되고, Claude가 근거를 만들지 않고 "확인 불가"로 답하는가.
5. (선택) 삭제된 조문: "정보통신망법 제22조 알려줘" → 삭제일(2020-02-04)이 안내되고 대응 조항을 추정하지 않는가.

## 시나리오 2. 가상 지침 갭 분석 (약 10분, Claude 사용량 큼)

목적: 사내 지침을 법 요건과 대조해 3시트 엑셀을 만들고, 의도한 미충족 5개를 탐지하는지 확인한다.

1. 후보 매핑표만 먼저 본다 (Claude 없음, 판정 없음).
   ```
   $ lexguard gap-context samples/internal_privacy_plan.md --out reports/후보.md
   ```
2. Claude Code에서 `/mcp__lexguard__gap_review`를 선택하고 지침 경로를 넘긴다 (`samples/internal_privacy_plan.md`).
   - Claude가 `get_gap_context`를 페이지별로 가져와 판정을 `save_gap_report(finalize=false)`로 제출하고, 마지막에 `finalize=true`로 엑셀을 만든다.
3. 결과 확인: `reports/gap_internal_privacy_plan_{날짜}.xlsx` (예시: `samples/reports/gap_internal_privacy_plan_20261121.xlsx`).
   - 요약 시트: 충족 38 · 부분충족 4 · 미충족 5 · 해당없음 9 · 검증 실패 0 · 판정 누락 0 (2026-11-05 실행).
   - 상세 시트에서 미충족 5개를 찾는다: 접속기록 6개월(`REQ-SAFE-008-01`), 접근권한 내역 1년(`REQ-SAFE-005-03`), 외부 접속 추가 인증 없음(`REQ-SAFE-006-02`), 자동 접속 차단 없음(`REQ-SAFE-006-04`), 비밀번호 복호화 가능 암호화(`REQ-SAFE-007-01`).
   - 메타 시트: 기준일, 모델명, 판정 규칙 버전(`gap_review/1`), 문서 SHA-256, 법령별 시행일, 미검토 요건 목록.
4. 검증 강제 확인: 판정 JSON의 인용 quote를 일부러 바꿔 `lexguard gap-report`에 넣으면 그 요건이 `검증 실패`로 표시되고 제출한 판정은 별도 칸에 남는다 (자동 테스트가 이 동작을 확인한다).

## 시나리오 3. 개정 모니터링 (약 5분)

목적: 법 개정을 감지하고 영향받는 요건과 지침 조항을 연결한다.

1. 새 버전 확인과 리포트 생성 (LAW_OC 필요).
   ```
   $ lexguard watch --since 2026-01-01 --guideline samples/internal_privacy_plan.md
   [변동 없음] …
   [개정 리포트] 변경 5건 → reports/amendment_20261113.md
   ```
   예시: `samples/reports/amendment_20261113.md`.
2. 리포트에서 확인할 것.
   - 개인정보 보호법 2025-10-02 → 2026-09-11: 수정 47 · 추가 33 · 삭제 16, 영향 요건 5개. "분실ㆍ도난ㆍ유출"이 "유출등"으로 바뀐 조문(제29조 등)이 잡힌다.
   - 시행예정 버전(2027-03-09, 2027-07-01)이 "(시행예정)"으로 구분된다.
   - 영향 요건마다 "요건 작성 기준 시행일 → 재확인 필요", "미검토" 표시와 지침 후보 조항이 붙는다.
3. 특정 조문의 신·구 원문: Claude에게 "개인정보 보호법 제29조의 개정 이력을 보여줘"라고 하면 `get_amendment_history`로 신·구 텍스트와 바뀐 구간을 가져온다.

## 데모 후 정리

- 감사 로그: `logs/audit.jsonl`에 도구 호출이 기록된다(조문 키·시행일·검증 결과만, quote 원문과 지침 본문은 남기지 않는다).
- `reports/`는 `.gitignore` 대상이다. 가상 샘플로 만든 결과만 `samples/reports/`에 복사해 공유한다.
