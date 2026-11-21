# 사람 검토 체크리스트 (마지막에 한꺼번에)

> 본 프로젝트의 결과는 검토 보조 자료이며 법률 자문이 아닙니다.

명령은 모두 저장소 루트(`F:\.claude\law`)에서 실행한다. 이 검토가 끝나야 정식 평가와 최종 README 수치를 확정할 수 있다.

## 0. 먼저 Claude가 할 일 (검토 전)
- [x] 평가셋 Q027(신용정보법 보관 기간), Q028(정보통신망법 침해사고 신고), Q029(전자금융감독규정 망분리)를 새 법령의 범위 안 문항으로 교체했다(2026-11-13). `eval check` 통과. 이로써 범위 밖 문항은 Q026, Q030 2개뿐이다.
- [ ] (보류) 새 문항 20개 추가와 범위 밖 문항 보강은 사람 검토 뒤 필요하면 한다.

## 1. 평가셋 검토
- [x] `uv run lexguard eval sheet` → `eval/review_sheet.md` 열기
- [x] 문항마다: 질문이 정답 조문으로 답할 수 있는가 / `expected_keys`가 근거로 충분한가 / `expected_answer_contains`가 질문의 항목 전체를 덮는가 (원문에 있는 표현인가)
- [x] 틀린 문항은 번호와 내용을 알려 주면 Claude가 고치고 시트를 다시 만든다
- [x] 확인한 문항 확정: `uv run lexguard eval approve Q001 Q002 …`
- [x] `uv run lexguard eval check`
- 2026-11-21 평가셋 30문항 전부 확정(`eval approve`, `eval check` 통과). 위임 시행령 자동 연결로 Q012·Q013·Q014·Q015·Q019·Q020·Q024·Q027·Q028에 시행령 근거를 추가했다.

## 2. 요건 DB 검토
- [x] `uv run lexguard req sheet` → `reports/requirement_review.md` 열기
- [x] 요건 문장·수치가 법 원문과 맞는가. 특히 `REQ-SAFE-008-01`(1년·2년·5만명), `REQ-SAFE-005-03`(3년), `006-02`, `006-04`, `007-01`, `004-07`, `013-01`
- [x] 해당없음 후보 9개(`006B-01`, `011-01`, `015-01`~`018-02`)의 `applies_to` 조건이 맞는가
- [x] 시행령 개정(2026-11-10)로 `req validate`가 경고한 요건 5개(`REQ-DEC-016-01`, `REQ-DEC-039-01`, `REQ-DEC-040-01`, `REQ-PIPA-026-01`, `REQ-PIPA-026-02`)가 새 원문과 여전히 맞는가
- [x] 확정: `uv run lexguard req approve REQ-… …`
- [x] `uv run lexguard req validate` (미검토 경고가 줄었는지)

## 3. 샘플 정답표 검토
- [x] `samples/internal_privacy_plan.expected.yaml`: 의도한 미충족 5개와 부분충족 후보(교육 `004-07`, 파기 `013-01`)의 `accept` 목록 확정
- [x] 이전 실행에서 정답표 밖으로 나온 부분충족 2건(`REQ-PIPA-030-01`, `REQ-PIPA-034-01`)이 맞는 판정인지 판단

## 4. 검토 후 Claude가 할 일
- [ ] 정식 평가: `eval prepare` → `eval run`(10문항 배치, 배치마다 사용량 확인) → `eval score` → `eval/results/{날짜}.md`
- [x] 갭 분석 재실행(확정된 요건 기준) 후 최종 샘플 엑셀을 `samples/reports/`로 교체
- [ ] README의 "측정 대기"를 실제 수치로 교체, `docs/PLAN.md` 마무리
- [ ] 한 번에 커밋 (사용자가 요청할 때)

(2026-11-21 요건 56개 확정, 샘플 정답표 확정(B4·B5 추가), 갭 분석 재실행 완료. 남은 일: README 평가 수치 교체, PLAN 마무리, 커밋.)
