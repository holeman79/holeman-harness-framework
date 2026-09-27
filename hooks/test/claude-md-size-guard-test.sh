#!/bin/bash
# claude-md-size-guard 검증 — 「유효 본문(블록 HTML 주석 제외) 200줄」 을 제대로 재는지 본다.
# (2026-09-08: 바이트 한도는 판정에서 뺐다 — Anthropic 권고 원문은 200줄뿐. 바이트는 출력에만 남는다.)
#
# ⚠ 이 훅이 틀리는 두 방식은 값이 다르다:
#    과소 측정(실제 주입량보다 적게 잼) = 비싸다 — 한도를 넘긴 파일이 통과해 매 세션 컨텍스트를 먹는다.
#    과대 측정(주석까지 셈)             = 싸다 — 주석을 조금 더 줄이면 끝.
#    그래서 「과소 측정」 케이스(펜스 안 주석·인라인 주석)가 깨지면 더 크게 봐야 한다.
#
# 실행: bash ~/.claude/hooks/test/claude-md-size-guard-test.sh

set -u
HOOK="$(cd "$(dirname "$0")/.." && pwd)/claude-md-size-guard.py"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
pass=0; fail=0

report() {          # report <기대> <실제> <설명>
  if [ "$1" = "$2" ]; then pass=$((pass+1)); printf '  ✅ %-6s %s\n' "$2" "$3"
  else fail=$((fail+1)); printf '  ❌ %-6s (기대 %s) %s\n' "$2" "$1" "$3"; fi
}

check_file() {      # check_file <기대: ok|over> <설명> <파일>
  local got
  if python3 "$HOOK" --check "$3" >/dev/null; then got=ok; else got=over; fi
  report "$1" "$got" "$2"
}

hook_run() {        # hook_run <기대: allow|block|warn> <설명> <편집 경로> <대상 파일>
  local out got
  out=$(printf '{"hook_event_name":"PostToolUse","tool_name":"Edit","tool_input":{"file_path":"%s"}}' "$3" \
        | CLAUDE_MD_SIZE_GUARD_TARGET="$4" python3 "$HOOK")
  if grep -q '"block"' <<<"$out"; then got=block
  elif grep -q 'additionalContext' <<<"$out"; then got=warn
  else got=allow; fi
  report "$1" "$got" "$2"
}

lines() { yes "- 규칙 한 줄" | head -n "$1"; }          # n 줄 본문

# ── --check 모드 ─────────────────────────────────────────────
lines 150 > "$TMP/ok.md";                                   check_file ok   "150줄 — 통과" "$TMP/ok.md"
lines 200 > "$TMP/edge.md";                                 check_file ok   "정확히 200줄 — 통과(경계 포함)" "$TMP/edge.md"
lines 201 > "$TMP/over.md";                                 check_file over "201줄 — 초과" "$TMP/over.md"
{ lines 100; printf '<!-- 배경\n'; lines 150; printf '%s\n' '-->'; } > "$TMP/commented.md"
                                                            check_file ok   "원문 252줄이지만 블록 주석 152줄 제외 → 유효 100줄 — 통과" "$TMP/commented.md"
{ lines 100; for i in $(seq 101); do echo "<!-- 한 줄 배경 $i -->"; done; } > "$TMP/oneline-comments.md"
                                                            check_file ok   "한 줄짜리 블록 주석 101개 제외 → 유효 100줄 — 통과" "$TMP/oneline-comments.md"
{ lines 100; printf '```\n<!-- 펜스 안 주석\n'; lines 100; printf '%s\n' '-->' '```'; } > "$TMP/fenced.md"
                                                            check_file over "코드 펜스 안 주석은 본문으로 셈 → 204줄 — 초과 (과소 측정 방지)" "$TMP/fenced.md"
{ lines 100; for i in $(seq 101); do echo "- 규칙 <!-- 인라인 주석 -->"; done; } > "$TMP/inline.md"
                                                            check_file over "인라인 주석은 보수적으로 셈 → 201줄 — 초과 (과소 측정 방지)" "$TMP/inline.md"
# 2026-09-08: 바이트는 **판정하지 않는다** (Anthropic 권고 원문은 200줄뿐). 재서 보여만 준다.
{ for i in $(seq 40); do head -c 600 /dev/zero | tr '\0' 'x'; echo; done; } > "$TMP/fat.md"
                                                            check_file ok "40줄 24KB — 바이트는 판정 안 함 (줄 수만)" "$TMP/fat.md"
got=$(python3 "$HOOK" --check "$TMP/fat.md" | grep -c "최장 줄 600B")
report 1 "$got" "그래도 바이트·최장 줄은 출력에 찍힌다 (우회가 눈에 보이게)"
got=$(lines 150 | python3 "$HOOK" --check - >/dev/null && echo ok || echo over)
report ok "$got" "--check - (stdin, pre-commit 경로) — 통과"
got=$(lines 201 | python3 "$HOOK" --check - >/dev/null && echo ok || echo over)
report over "$got" "--check - (stdin, pre-commit 경로) — 초과"

# ── PostToolUse 훅 모드 ──────────────────────────────────────
hook_run allow "다른 파일을 고친 턴 — 무관, 통과"           "$TMP/other.md"  "$TMP/over.md"
hook_run block "대상 파일이 201줄 — block"                   "$TMP/over.md"   "$TMP/over.md"
hook_run allow "대상 파일이 150줄 — 통과"                    "$TMP/ok.md"     "$TMP/ok.md"
lines 185 > "$TMP/near.md"
hook_run warn  "대상 파일이 185줄(90% 초과) — 경고만"         "$TMP/near.md"   "$TMP/near.md"
ln -s "$TMP/over.md" "$TMP/link.md"
hook_run block "심볼릭 링크 경로로 고쳐도 realpath 로 대상 인식 — block" "$TMP/link.md" "$TMP/over.md"
got=$(printf '{"hook_event_name":"PostToolUse","tool_name":"Bash","tool_input":{"command":"x"}}' \
      | CLAUDE_MD_SIZE_GUARD_TARGET="$TMP/over.md" python3 "$HOOK" | grep -c block || true)
report 0 "$got" "Bash 도구 이벤트는 무시(잡는 건 Edit/Write 뿐)"
got=$(echo 'not json' | python3 "$HOOK"; echo "exit=$?")
report "exit=0" "$got" "깨진 입력 — fail-open"

echo
echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]
