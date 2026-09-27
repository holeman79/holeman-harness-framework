#!/bin/bash
# handoff-pipeline-guard 검증 —「코드 인계인데 착수법이 빠졌나」를 가르는지 본다.
#
# ⚠ 이 훅이 틀리는 두 방식은 값이 다르다:
#    헛경보(조사 인계인데 막음)   = 싸다 — 신호 단어를 줄이거나 한 번 무시하면 끝.
#    놓침(구현 인계인데 통과)     = 비싸다 — 다음 세션이 시작법 없는 문서를 열고,
#                                  파이프라인을 통째로 건너뛴다(2026-08-22).
#    그래서 「놓침」 케이스가 깨지면 더 크게 봐야 한다.
#
# 실행: bash ~/.claude/hooks/test/handoff-pipeline-guard-test.sh

set -u
HOOK="$(cd "$(dirname "$0")/.." && pwd)/handoff-pipeline-guard.py"
pass=0; fail=0

check() {           # check <기대: deny|allow> <설명> <파일경로> <본문> [도구명]
  local want="$1" desc="$2" path="$3" body="$4" tool="${5:-Write}"
  local got
  got=$(python3 - "$HOOK" "$tool" "$path" "$body" <<'PY'
import json, subprocess, sys
hook, tool, path, body = sys.argv[1:5]
payload = json.dumps({"tool_name": tool, "tool_input": {"file_path": path, "content": body}})
out = subprocess.run(["python3", hook], input=payload, capture_output=True, text=True).stdout
print("deny" if '"deny"' in out else "allow")
PY
)
  if [ "$got" = "$want" ]; then
    pass=$((pass+1)); printf '  ✅ %-5s %s\n' "$got" "$desc"
  else
    fail=$((fail+1)); printf '  ❌ %-5s (기대 %s) %s\n' "$got" "$want" "$desc"
  fi
}

IMPL="리팩터링을 진행하고 테스트를 GREEN 으로 만든 뒤 커밋하고 MR 을 올린다. 빌드는 gradlew build."
PROMPT_SECTION='## 시작 프롬프트
```
/tdd-pipeline /x/HANDOFF-a.md

먼저 읽고 진행해줘.
```'

echo "== A. 코드 인계인데 착수법이 빠졌다 — 반드시 막는다 (놓치면 비싸다) =="
check deny  "둘 다 없음"                       "/x/HANDOFF-a.md" "$IMPL"
check deny  "⭐ 프롬프트가 채팅에만(섹션 없음)"  "/x/HANDOFF-a.md" "$IMPL
/tdd-pipeline 은 본문에 언급만 돼 있다"
check deny  "섹션은 있는데 파이프라인 없음"     "/x/HANDOFF-a.md" "$IMPL
## 시작 프롬프트
\`\`\`
그냥 진행해줘.
\`\`\`"
check deny  "소문자 확장자·경로 깊어도"         "/a/b/c/HANDOFF-2026-08-22-x.md" "$IMPL"

echo "== B. 막으면 안 된다 — 통과해야 한다 (헛경보가 잦으면 무뎌진다) =="
check allow "둘 다 갖춤"                       "/x/HANDOFF-a.md" "$PROMPT_SECTION
$IMPL"
check allow "⭐ 조사·분석 인계(구현 신호 부족)"  "/x/HANDOFF-b.md" "로그를 읽어보니 원인은 DNS 였다. 담당자에게 공유만 하면 된다."
check allow "신호 1개뿐(임계 미만)"             "/x/HANDOFF-c.md" "이 건은 배포 담당자에게 상황만 전달한다."
check allow "핸드오프 문서가 아님"              "/x/PLAN-2026-08-22.md" "$IMPL"
check allow "Edit 호출은 보지 않는다"           "/x/HANDOFF-a.md" "$IMPL" "Edit"

echo "== C. 스택 게이트 (2026-08-27) — 비 백엔드 스택 선언은 /tdd-pipeline 을 면제한다 =="
# 파이프라인은 백엔드 Kotlin/Java 전용(전역 CLAUDE.md). 셸 인계는 파이프라인을 넣으면 안 되는 쪽이라,
# 선언이 있으면 통과해야 한다. 단 착수 프롬프트 섹션은 스택과 무관하게 여전히 필수다.
check allow "셸 인계: 선언 + 프롬프트 섹션 → 통과" "/x/HANDOFF-shell.md" "$IMPL
파이프라인: 생략 — 비 백엔드 스택 (검증: 셸 테스트 7벌)
## 시작 프롬프트
\`\`\`
먼저 문서를 읽고 진행해줘.
\`\`\`"
check deny  "⭐ 선언만 있고 프롬프트 섹션 없음 → 막는다" "/x/HANDOFF-shell.md" "$IMPL
파이프라인: 생략 — 비 백엔드 스택 (검증: 셸 테스트 7벌)"
check deny  "선언 형식이 어긋나면(생략 단어 없음) 면제 안 됨" "/x/HANDOFF-shell.md" "$IMPL
파이프라인은 비 백엔드 스택이라 뺐다"

echo
echo "결과: 통과 $pass · 실패 $fail"
[ "$fail" -eq 0 ] || exit 1
