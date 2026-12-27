# holeman-harness

Claude Code 전역 설정(스킬·에이전트·커맨드·전역 지침·훅)을 여러 맥 사이에 동기화하기 위한 저장소.
실체 파일은 이 저장소에 있고, `~/.claude/` 에는 symlink만 놓인다.

## 포함 항목

| 항목 | 내용 |
|---|---|
| `skills/` | 전역 스킬 |
| `agents/` | 전역 서브에이전트 정의 |
| `commands/` | 슬래시 커맨드 |
| `CLAUDE.md` | 전역 지침 |
| `settings.json` | 훅·statusline·모델 등 전역 설정 — **코어 몫만**. `link.sh` 가 층의 `settings.fragment.json` 과 합쳐 `~/.claude/settings.json` 을 생성한다(아래 「층 구조」) |
| `keybindings.json` | 키바인딩 |
| `cmux-status.sh` / `guard-destructive-install.sh` / `statusline-command.sh` | settings.json 훅이 참조하는 스크립트 |
| `hooks/` | settings.json 이 부르는 가드 훅(파이썬) + `hooks/test/` 검증 스크립트 |
| `git-hooks/` | 이 레포의 git 훅 — `pre-commit` 이 master 직접 커밋·CLAUDE.md 한도·짝 테스트·식별자를 검사한다 (`link.sh` 가 `core.hooksPath` 로 연결) |
| `docs/ADR.md` | 규칙별 결정 기록(결정/이유/재발/트레이드오프) — CLAUDE.md 배경 주석의 이관처 |
| `archive/` | 비활성 규칙 보관 (컨텍스트에 로드되지 않는다) |
| `cb-functions.sh` | 셸 보조 함수 |

**포함하지 않는 것 (머신별 상태)**: `sessions/`, `projects/`, `history.jsonl`, `file-history/`, `~/.claude.json`(MCP 인증·플러그인 설치 상태), 각종 캐시.
메모리·에이전트 메모리·`settings.local.json` 은 코어가 아니라 **개인 층**(`holeman-harness-private/personal/`)에 있고 `link.sh` 가 연결한다:

| 개인 층 | 연결 자리 | 비고 |
|---|---|---|
| `memory/<이름>/` + `memory/map.tsv` | `~/.claude/projects/<인코딩>/memory` | Claude Code 는 프로젝트 **절대경로**를 디렉토리 이름에 넣는다(영숫자 외 → `-`). `map.tsv` 에 `$HOME` 기준 상대경로를 적어 두면 계정명이 다른 맥에서도 그 맥의 이름으로 계산해 건다 |
| `agent-memory/` | `~/.claude/agent-memory` | |
| `settings.local.json` | `~/.claude/settings.local.json` | **전역 권한이 아니다** — `$HOME` 에서 연 세션에만 적용된다(2026-09-24 실측). 모든 프로젝트용 권한은 코어 `settings.json` 에 |

링크 자리에 이미 실디렉토리가 있으면 **내용이 층과 같을 때만** 백업하고 연결한다. 다르면 덮지 않고 멈춘다 — 그 머신에만 있는 메모리를 층으로 먼저 합친다.

## 층 구조 — 공용 코어 + 비공개 오버레이

이 저장소는 **누구에게 줘도 되는 공용 코어**만 담는다. 회사 고유 자산과 개인 환경은 별도 비공개 저장소 `holeman-harness-private` 의 층으로 뺐다.

| 층 | 저장소 | 내용 |
|---|---|---|
| 코어 | `holeman-harness` (이 저장소) | 전역 CLAUDE.md · 공용 스킬·에이전트·커맨드·가드 훅 · `docs/ADR.md` |
| 회사 | `holeman-harness-private/s2w/` | 사내 워크플로 에이전트·자격증명 가드·회사 규칙 — 회사가 바뀌면 이 디렉토리만 뺀다 |
| 개인 | `holeman-harness-private/personal/` | 개인 스킬·개인 규칙(창 배치·문서 위치)·메모리 |

- `link.sh` 는 코어를 `~/.claude/` 에 걸고, 옆에 `holeman-harness-private` 이 있으면(경로는 `HOLEMAN_HARNESS_PRIVATE`) 층의 `skills/`·`agents/`·`commands/`·`hooks/` 항목을 **코어 디렉토리 안에 symlink 로 끼운다.** 끼운 경로는 `.git/info/exclude` 에 적혀 코어 커밋에 섞이지 않는다. 층의 `rules/*.md` 는 `~/.claude/rules/` 에 걸려 CLAUDE.md 와 함께 실린다.
- **`settings.json` 은 링크가 아니라 생성본이다.** `link.sh` 가 코어 `settings.json` + 층마다 `settings.fragment.json`(있으면, `HOLEMAN_HARNESS_LAYERS` 순서)을 `jq` 로 합쳐 `~/.claude/settings.json` 을 쓴다 — 객체는 깊은 병합, 배열은 합집합(순서 유지), 스칼라는 뒤 층이 이긴다. 회사 권한 규칙·사내 마켓플레이스·회사 플러그인은 회사 층 조각에 둔다. 마지막 생성본을 `~/.claude/.settings.generated.json` 에 두고, 생성본이 그와 다르면(`/config`·플러그인 토글이 직접 썼다) **덮지 않고 멈춘다** — 그 차이를 코어나 조각으로 옮긴 뒤 다시 돌린다. 코어나 조각을 고친 뒤에도 `./link.sh` 를 다시 돌려야 반영된다.
- 코어 `settings.json` 에 층 훅을 배선할 때는 **파일이 없으면 통과**하게 적는다 — 코어만 받은 머신에서 `python3 <없는 파일>` 은 exit 2 라 PreToolUse 에선 모든 도구가 막힌다.
- **식별자 가드** — `git-hooks/pre-commit` 이 `identifier-check.py` 로 **추가된 줄**의 개인 절대경로·티켓 키 모양·MR 번호 모양·사설 IP(10/8·172.16/12·192.168/16)를 막고, 오버레이의 `*/forbidden-words.txt`(회사 프로젝트명 등 — 목록 자체가 식별자라 코어엔 두지 않는다)도 막는다. 의도적 예시는 그 줄에 `identifier-ok`. 검증: `bash hooks/test/identifier-check-test.sh`
- **원 작업 트리 브랜치 가드** — `~/.claude` 는 원 작업 트리가 체크아웃한 브랜치를 그대로 쓴다. `git-hooks/pre-commit` 이 master/main 직접 커밋을 막고(`ALLOW_MASTER_COMMIT=1` 로 우회), `hooks/config-update-notice.sh`(SessionStart)가 원 작업 트리가 기본 브랜치가 아니면(이미 머지된 브랜치면 그렇다고) 한 줄 경고한다. 검증: `bash hooks/test/pre-commit-test.sh` · `bash hooks/test/config-update-notice-test.sh`
- **회사가 바뀌면**: `holeman-harness-private/s2w/` 를 빼고 `./link.sh` 를 다시 돌린다. 회사 설정은 그 층의 `settings.fragment.json` 에 있으므로 같이 빠진다.
- 층이 없으면 코어만 깔린다. `./link.sh --dry-run` 으로 무엇을 걸지 먼저 볼 수 있다.

## 새 맥 셋업

```bash
git clone git@github.com:holeman79/holeman-harness-framework.git ~/IdeaProjects/holeman-harness-framework
cd ~/IdeaProjects/holeman-harness
./link.sh            # 팀원: 여기까지 (공용 코어만)

# 본인: 비공개 오버레이를 옆에 clone 한 뒤 다시 실행
git clone git@github.com:holeman79/holeman-harness-private.git ~/IdeaProjects/holeman-harness-private
./link.sh
```

기존 `~/.claude/` 에 같은 이름의 실파일이 있으면 `~/.claude/pre-link-backup-<timestamp>/` 로 대피시킨 뒤 symlink를 건다.

## Windows 셋업 (지침·스킬만)

```powershell
git clone -c core.autocrlf=false -c core.eol=lf https://github.com/holeman79/holeman-harness-framework.git
cd holeman-harness-framework
powershell -ExecutionPolicy Bypass -File link.ps1 -DryRun   # 미리보기
powershell -ExecutionPolicy Bypass -File link.ps1           # 설치 (해제는 -Unlink)
```

- 스킬·에이전트·커맨드는 정션으로 연결하고, `~/.claude/CLAUDE.md` 는 저장소 원본을 `@import` 하는 파일로 생성한다. 관리자 권한과 개발자 모드는 필요 없다.
- **훅·`settings.json`·statusline·Codex 연동·비공개 오버레이는 연결하지 않는다.** macOS 전제라 아직 Windows 에서 검증하지 않았다.
- 스킬을 새로 추가하거나 지운 뒤에는 `link.ps1` 을 다시 돌린다. 기존 파일의 수정은 바로 반영된다.
- 검증: `powershell -ExecutionPolicy Bypass -File hooks\test\link-windows-test.ps1`

## 일상 사용

- **업데이트 알림** — 세션 시작 때 `hooks/config-update-notice.sh` 가 코어·오버레이가 원격보다 뒤처졌으면 한 줄 알린다(fetch 는 6시간에 한 번, 3초 제한). **자동 pull 은 하지 않는다** — 다른 세션이 지금 이 저장소를 고치고 있을 수 있다(ADR-016).

- **주 작업 맥에서 스킬/에이전트 추가·수정** → 파일은 symlink를 통해 이 저장소에 바로 반영됨 → `git add -A && git commit && git push`
- **원격 맥에서 반영**: 원할 때 `git pull` (자동 pull 없음, 수동 동기화)
- 원격 맥에서 수정했다면 그쪽에서 push 후 주 맥에서 pull.

## Codex와 공통 원본 사용

Codex에서도 규칙·스킬·명령·에이전트 **본문은 이 저장소 한 곳에서만 관리**한다.

| 항목 | 연결 방식 |
|---|---|
| 전역 지침 | `~/.codex/AGENTS.md` → 이 저장소의 `CLAUDE.md` 심볼릭 링크 |
| 스킬 | `~/.agents/skills/<name>` → 원본 스킬 디렉터리 링크. 보조 스크립트도 함께 공유 |
| 명령 | 짧은 Codex 스킬 등록 파일에서 `commands/<name>.md` 원본을 읽도록 연결 |
| 에이전트 | 짧은 TOML 등록 파일에서 `agents/<name>.md` 원본을 읽도록 연결 |
| 훅 | Codex 이벤트 6개가 `codex/bridge.py`를 호출. `settings.json`의 훅과 기존 검사 로직을 실행 시 읽음 |
| Atlassian | `~/.claude.json`의 기존 서버 정의를 시작 시 조회. 인증정보를 저장소에 복사하지 않음 |

Python 3.11 이상과 PyYAML이 필요하다. Atlassian의 SSE 연결에는 Node/npm과 `mcp-remote@0.8.3`을 사용한다.

```bash
python3 codex/sync.py          # 읽기 전용 변경 미리보기
python3 codex/sync.py --apply  # 백업 후 설치·동기화
python3 -m unittest discover -s codex/tests -v
```

기존 공통 본문 수정은 링크/원본 참조를 통해 반영된다. 명령 설명·새 스킬·새 에이전트 등록은 위 동기화 명령 또는 다음 세션의 `SessionStart`에서 갱신된다. 이미 열린 세션의 프롬프트까지 다시 작성하지는 않으므로 지침 변경 후에는 새 세션을 시작한다. Claude와 Codex가 같은 출력을 번갈아 덮어쓰지 않도록 Codex의 내장 자동 가져오기는 비활성화한다. 모델·기존 플러그인·관련 없는 설정은 유지한다.

첫 설치 후 Codex의 `/hooks` 화면에서 실행 명령을 검토하고 신뢰 등록한다. 신뢰 정보를 직접 생성하거나 검토 절차를 우회하지 않는다. 새 Mac에서는 이 절차와 필요한 외부 연결 로그인을 다시 수행한다.

명령은 `$tdd-pipeline`, `$pr`, `$push`처럼 호출한다. 기본 명령과 충돌하는 원본 `/plan`, `/review`는 `$command-plan`, `$command-review`로 등록한다. `/` 접두사 자체가 양쪽 제품에서 같다고 보장하지 않는다. [플랫폼 대응 규칙](codex/INTEGRATION.md)을 함께 따른다.

### 훅 검증 범위와 차이

- 쉘 명령·패치로 수정하는 각 파일·질문 도구·서브에이전트 호출을 기존 검사기가 이해하는 입력으로 변환한다. 패치 추가·수정·이동·삭제를 구별한다.
- `Notification(permission_prompt)`는 Codex `PermissionRequest`로 대응한다. 원본 알림·cmux 스크립트를 공유하며 cmux 밖에서는 원본처럼 조용히 종료한다.
- 대화 기록이 필요한 훅은 실행 동안만 권한 제한된 임시 호환 파일을 사용하고 바로 지운다. Codex 기록 형식이 바뀌면 변환 테스트를 갱신해야 한다.
- 컨텍스트 비율은 Codex가 기록한 실제 입력 토큰과 창 크기가 있을 때만 사용한다. Claude의 모델 크기를 Codex에 임의 적용하지 않는다.
- 파이프라인은 계획 도구 기록 또는 [보조 상태 명령](codex/INTEGRATION.md)으로 선언한 단계의 완료를 검사한다.
- 호스팅 도구, 이미 실행된 프로세스에 입력을 보내는 경로 등 Codex가 훅에 전달하지 않는 작업까지 검사할 수는 없다. 훅은 전체 보안 경계를 대신하지 않는다.
- 어댑터 오류는 진단 메시지로 드러낸다. 원본 검사 로직을 복제하거나 오류를 검사 통과로 보고하지 않는다.

### 복원

변경 파일은 `~/.codex/compat-backups/<timestamp>/`에 링크 상태를 포함해 백업한다. 설치 도중 오류가 나면 그 실행의 변경을 자동으로 되돌린다. 설치 결과가 출력한 백업 경로로 수동 복원할 수도 있다.

```bash
python3 codex/sync.py --restore ~/.codex/compat-backups/<timestamp>
```

복원은 해당 설치 직전 상태로 되돌리므로, 설치 이후 직접 수정한 설정이 있다면 먼저 보관한다. 원본 Claude 설정은 동기화 과정에서 수정하지 않는다.

## 전역 CLAUDE.md 크기 한도

`CLAUDE.md` 는 매 세션 컨텍스트에 통째로 실린다. **유효 본문 200줄 이내**(Anthropic 권고 원문 "target under 200 lines per CLAUDE.md file")를 `hooks/claude-md-size-guard.py` 가 두 곳에서 강제한다 — Claude Code `PostToolUse(Edit|Write)` 훅(넘기면 같은 턴에서 줄이게 block)과 `git-hooks/pre-commit`(넘긴 채 커밋 불가).

- **유효 본문** = 줄 첫머리에서 시작하는 `<!-- … -->` 블록 주석을 뺀 것. Claude Code 가 그 주석을 컨텍스트에 싣지 않는 것을 `claude -p` 로 실측했다(2026-09-03). 배경·경위·인용은 `docs/ADR.md` 에 적고 CLAUDE.md 의 규칙 자리엔 `<!-- ADR-NNN -->` 한 줄만 둔다 — 파일엔 남고 컨텍스트엔 안 실린다. 코드 펜스 안 주석과 줄 중간의 인라인 주석은 본문으로 센다.
- 직접 재기: `python3 hooks/claude-md-size-guard.py --check` · 훅 검증: `bash hooks/test/claude-md-size-guard-test.sh`
- **바이트는 판정하지 않는다**(2026-09-08). 도입 당시 "줄 늘이기 우회"를 막으려 20KB 를 같이 뒀는데, 근거로 삼은 Anthropic 권고 원문에는 바이트가 없고 실제로 바이트 쪽이 먼저 차서 **규칙을 지워야 새 규칙을 넣는** 상태가 됐다. 지운 규칙은 100% 누락이라 한도의 목적(준수율)과 거꾸로다. 우회 감시는 `--check` 출력의 바이트·최장 줄로 대신한다.
- **자리가 모자라면 지우지 말고 옮긴다.** 기계로 검사되는 규칙은 훅으로(걸렸을 때만 주입돼 컨텍스트 0), 여러 단계짜리 절차는 스킬로. 응답 형식 규칙을 `hooks/format-guard.py` 로 옮긴 것이 그 예다.
- `~/.claude/rules/` 로 쪼개는 것은 답이 아니다 — `paths:` 없는 rules 파일은 매 세션 똑같이 로드돼 컨텍스트 총량이 그대로다.

## 응답 형식 강제 (`hooks/format-guard.py`)

설명형·분석형 응답의 **시작 띠 · 질문줄 · `## 결론` · `## 다음 해야할 Action` 표 · 끝 마커선 · 한글 전용**을 `Stop` 훅에서 검사하고, 빠졌으면 그 턴을 되돌려 채우게 한다. 형식 세부(띠 개수·마커 공백·적용 대상 판별)는 이 훅이 소유하므로 CLAUDE.md 에는 복사용 템플릿과 내용 지침만 둔다.

- 도입 근거(2026-09-08 실측): 최근 세션의 설명형 응답 중 **15~25%** 가 결론·Action·끝 마커를 빠뜨리고 있었다. 글로 적힌 규칙은 긴 턴에서 빠진다.
- 잡지 않는 것: 한 줄 확인·상태 보고·도구 호출만 하는 턴(시작 띠가 없고 본문 1200자 미만), 코드블록·인용 안의 영문.
- 같은 결함으로 두 번 막으면 세 번째는 통과시킨다(교착 방지). 훅 검증: `bash hooks/test/format-guard-test.sh`

## 주의

- `settings.json`의 훅은 macOS 전용 명령(`afplay`, `osascript`)과 cmux를 사용한다. cmux가 없는 맥에서도 `cmux-status.sh`는 조용히 실패할 뿐 세션 진행에는 지장 없음.
- 자격증명·토큰은 이 저장소에 절대 넣지 않는다 (`util/connection-info/`는 별도 관리).
