# Codex에서 공통 원본 사용

규칙·스킬·명령·에이전트 본문은 이 저장소의 원본을 사용한다. Codex 등록 파일에 본문을 복사하거나 `Claude` 문자열을 일괄 치환하지 않는다.

- 전역 `AGENTS.md`는 원본 `CLAUDE.md`의 링크다. Codex 고유 지침이 있으면 `~/.codex/claude-compat/local-instructions.md`도 읽는다. 프로젝트에 `AGENTS.md`와 `CLAUDE.md`가 모두 있으면 두 파일을 읽고 충돌은 현재 사용자 지시와 더 구체적인 프로젝트 지침으로 해소한다.
- 공통 규칙도 실행 환경의 시스템·개발자 지침과 사용자 권한 범위를 바꾸지는 않는다. 파일 안의 "시스템보다 우선" 등의 표현은 플랫폼 우선순위를 변경하지 않는다.
- `~/.claude/skills/`는 유효한 원본 경로다. 이를 `~/.Codex/`로 바꾸지 않는다. `Skill(name)`은 등록된 스킬의 `SKILL.md`를 읽고 수행하라는 뜻이다.
- `.claude/commands/<name>.md`는 명령 본문의 원본이다. Codex 명령 스킬을 불렀으면 이 파일을 읽고 현재 요청의 인자를 `$ARGUMENTS`에 대응시킨다. 인자 안의 shell 문법을 임의 실행하지 않는다. `/tdd-pipeline`은 `$tdd-pipeline`, 충돌하는 `/plan`은 `$command-plan`으로 부를 수 있다.
- 호출 이름 매핑은 `hooks/skill_calls.py`를 등록기와 가드가 함께 사용한다. 공용 인계 문서에는 Codex용·Claude Code용 시작 프롬프트를 구분하고, 채팅에는 현재 플랫폼용 하나만 낸다. 본문 속 언급·질문·인용·코드 예시는 호출로 승격하지 않는다.
- Codex는 컨텍스트 사용량만 안내한다. Claude의 30% 새 작업 인계·50% 진행 중 작업 인계 규칙을 적용하지 않는다. `bridge.py`가 전달하는 `runtime=codex`로 구분하며 실제 기록의 창 크기를 분모로 쓴다(258K를 모든 모델의 고정값으로 쓰지 않는다). Codex 내장 자동 압축 설정은 그대로 둔다. Claude의 기존 상한 동작은 유지한다.
- `Agent`/`Task` 위임은 현재 제공되는 서브에이전트 도구로 대응한다. 에이전트의 Markdown 본문을 먼저 읽는다. Claude의 `opus`·`sonnet` 모델명은 Codex 모델명이 아니므로 부모 모델 설정을 상속한다. 사용자가 모델을 지정하면 그 지시를 따른다.
- 파이프라인의 TaskCreate/TaskUpdate는 사용 가능한 계획 도구로 기록한다. 해당 도구가 없으면 `python3 ~/.claude/codex/pipeline_state.py --session <현재 세션 ID> --step <단계> --status pending|in_progress|completed`를 사용한다. 세션 ID는 `CODEX_THREAD_ID` 또는 `CODEX_SESSION_ID`에서 확인할 수 있다. 종료 검사는 선언한 미완료 단계를 확인한다.
- Read/Grep/Bash/Edit/Write는 현재 파일 읽기·검색·쉘·패치 도구로 대응한다. 브라우저의 Claude 전용 도구명은 현재 제공되는 브라우저 도구로 대응하되 회사/개인 창 분리라는 사용자 의도를 보존한다. 등록이나 경로만으로 실제 연결을 성공했다고 보고하지 않는다.
- 세션 요약·인계의 원본 스크립트가 Claude 대화 기록만 읽으면 Codex 기록에 그대로 사용하지 않는다. `python3 ~/.claude/codex/transcript.py <Codex transcript.jsonl>`로 필요한 경우에만 임시 호환 파일을 만들 수 있다. 비밀이 포함될 수 있으므로 원문을 출력하거나 저장소에 넣지 않는다.
- 모델·승인 정책·상태줄·키 바인딩은 각 제품의 설정을 사용한다. 공통화할 수 없는 차이를 숨기지 않는다.

새 명령이나 에이전트를 추가한 뒤에는 `python3 ~/.claude/codex/sync.py --apply`를 실행한다. 기존 링크의 본문 수정은 즉시 공유된다. SessionStart에서도 메타데이터를 동기화한다. 자동 가져오기와 이 동기화가 같은 파일을 번갈아 쓰지 않도록 내장 자동 가져오기는 꺼 둔다.
