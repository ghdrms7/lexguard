# LexGuard 프로젝트 규칙

작업 전 `docs/PRD.md`, `docs/PLAN.md`를 읽는다.

- 한 번에 하나의 마일스톤만 구현한다. 시작 전 구현 계획을 제시하고 승인을 받는다.
- 모든 기능에 `pytest` 테스트를 함께 작성한다. 외부 API 호출은 mock 처리한다.
- 법령 원문을 LLM이 생성·추정해서 채우지 않는다. 법령 텍스트는 법제처 API 응답에서만 온다.
- Anthropic API 키를 쓰지 않는다. Python 코드에서 LLM API(anthropic, openai 등)를 호출하지 않는다.
- `LAW_OC`는 `.env`로만 관리하고 커밋하지 않는다. `.env.example`만 커밋한다.
- 실제 회사 내부 규정은 저장소에 넣지 않는다. `samples/`에는 가상 회사 문서만 둔다.
- 주석과 docstring은 한국어, 식별자는 영어로 작성한다.
- API 응답 구조가 PRD와 다르면 추측하지 말고 응답 샘플을 `tests/fixtures/`에 저장한 뒤 파서를 맞추고 차이를 보고한다.
- 모든 출력물에 "검토 보조 자료, 법률 자문 아님"과 기준일을 표기한다.
