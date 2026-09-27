#!/bin/bash
# cmux-tab-status 검증 — 「탭 제목 앞 글리프」가 올바른 탭에만, 중복 없이 붙는지.
#
# ⚠ 이 스크립트가 틀리는 두 방식은 값이 다르다:
#    cmux 가 자동 관리하는 탭을 건드림 = 비싸다 — rename 하는 순간 그 탭의 자동 제목 갱신이 **영구히** 멈춘다.
#    사용자 지정 탭을 못 건드림       = 싸다 — 글리프가 안 붙을 뿐 기존과 같다.
#    그래서 「SKIP 되어야 하는데 rename 했다」 케이스가 깨지면 더 크게 봐야 한다.
#
# 실행: bash ~/.claude/hooks/test/cmux-tab-status-test.sh

set -u
SCRIPT="$(cd "$(dirname "$0")/../.." && pwd)/cmux-tab-status.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
pass=0; fail=0
SID="TEST-SURFACE-0001"

report() { if [ "$1" = "$2" ]; then pass=$((pass+1)); printf '  ✅ %-24s %s\n' "$2" "$3"
           else fail=$((fail+1)); printf '  ❌ %-24s (기대 %s) %s\n' "$2" "$1" "$3"; fi; }

# cmux 를 흉내 내는 가짜 CLI — tree 는 TITLE 파일을 읽어 답하고, rename-tab 은 RENAME 로그에 적는다.
cat > "$TMP/fake-cmux" <<'FAKE'
#!/bin/bash
case "$1" in
  tree)   printf '        ├── surface surface:9 [terminal] "%s" %s tty=ttys001\n' "$(cat "$FAKE_TITLE")" "$FAKE_SID" ;;
  rename-tab) shift; while [ "$1" != "--" ]; do shift; done; shift; printf '%s\n' "$1" >> "$FAKE_RENAME" ;;
esac
exit 0
FAKE
chmod +x "$TMP/fake-cmux"
export CMUX_BUNDLED_CLI_PATH="$TMP/fake-cmux" FAKE_TITLE="$TMP/title" FAKE_SID="$SID" FAKE_RENAME="$TMP/renames"

run() {   # run <제목> <상태> [keep-cache]
  printf '%s' "$1" > "$TMP/title"
  [ "${3:-}" = "keep-cache" ] || rm -rf "$TMP/claude-cmux-tab/$SID"
  : > "$TMP/renames"
  CMUX_SURFACE_ID="$SID" TMPDIR="$TMP" bash "$SCRIPT" "$2"
  cat "$TMP/renames" 2>/dev/null | tail -1
}

echo "── 사용자가 이름을 지은 탭 — 붙어야 한다 ─────────────────"
report "🔴 ioc 캡쳐"   "$(run 'ioc 캡쳐' turn-start)"         "턴 시작 → ●"
report "⚡ ioc 캡쳐"  "$(run 'ioc 캡쳐' waiting)"            "권한 대기 → ⚡"
report "❓ ioc 캡쳐"  "$(run 'ioc 캡쳐' choice)"             "선택지 → ❓"
report "✅ ioc 캡쳐"  "$(run 'ioc 캡쳐' done)"               "완료 → ✅"
report "🔴 keda"       "$(run 'keda' working)"                 "영문 이름도 동일"

echo "── 중복 방지 ─────────────────────────────────────────────"
report "✅ ioc 캡쳐"  "$(run '● ioc 캡쳐' done)"             "이미 붙은 글리프는 벗기고 새로 붙인다"
report "🔴 ioc 캡쳐"   "$(run '⚡ ioc 캡쳐' working)"         "⚡ → ● 로 교체 (누적되지 않음)"
report "🔴 ioc 캡쳐"   "$(run '❓ ioc 캡쳐' working)"         "❓ 도 벗겨진다"
report "🔴 ioc 캡쳐"   "$(run '● ioc 캡쳐' working)"          "옛 글리프 ● 도 계속 벗긴다(이미 붙은 탭 대비)"

echo "── cmux 가 자동 관리하는 탭 — 건드리면 안 된다 ───────────"
report "" "$(run '◐ 질문 표시 결론 섹션' working)"            "◐(작업 중) 자동 제목 → SKIP"
report "" "$(run '✳ 주문 목록 상태 필터' working)"        "✳(대기) 자동 제목 → SKIP"
report "" "$(run '…/IdeaProjects/util' working)"              "경로 자동 제목(…) → SKIP"
report "" "$(run '~/IdeaProjects/study' working)"             "경로 자동 제목(~) → SKIP"
report "" "$(run '/Users/someone/x' working)"                "경로 자동 제목(/) → SKIP"

echo "── 현재 제목 우선, 캐시는 폴백 (#17: 턴 도중 바꾼 이름이 옛 이름으로 되돌아가던 버그) ──"
run 'ioc 캡쳐' turn-start >/dev/null                           # 캐시 생성
report "✅ ioc 캡쳐" "$(run '' done keep-cache)"               "tree 응답이 비면 캐시로 폴백"
report "✅ DIFFERENT" "$(run 'DIFFERENT' done keep-cache)"     "턴 도중 이름을 바꾸면 done 이 **새 이름**을 쓴다"
report "🔴 RENAMED" "$(run 'RENAMED' working keep-cache)"      "working(도구 호출)도 매번 현재 제목을 읽는다"
report "🔴 DIFFERENT" "$(run 'DIFFERENT' turn-start keep-cache)" "turn-start 만 트리를 다시 읽어 새 이름을 반영"

echo "── 선택지(❓)가 권한(⚡)에 덮이지 않는다 ─────────────────"
run 'ioc 캡쳐' turn-start >/dev/null
run 'ioc 캡쳐' choice keep-cache >/dev/null
report ""             "$(run 'ioc 캡쳐' waiting keep-cache)"  "choice 직후의 waiting 은 무시된다(순서 무관)"
report ""             "$(run 'ioc 캡쳐' waiting keep-cache)"  "10초 창 안이면 두 번째 waiting 도 억제된다"
printf 'done 0' > "$TMP/claude-cmux-tab/$SID.state"
report "⚡ ioc 캡쳐"  "$(run 'ioc 캡쳐' waiting keep-cache)"  "직전이 choice 가 아니면 waiting 은 정상 적용"
report "🔴 ioc 캡쳐"   "$(run 'ioc 캡쳐' working keep-cache)"  "working 은 choice 여부와 무관하게 적용"

echo "── 안전장치 ─────────────────────────────────────────────"
got=$(printf '%s' 'x' > "$TMP/title"; : > "$TMP/renames"; TMPDIR="$TMP" bash "$SCRIPT" working; cat "$TMP/renames")
report "" "$got" "CMUX_SURFACE_ID 없음(cmux 밖) → 아무것도 안 함"
report "" "$(run 'ioc 캡쳐' __bogus__)"                        "모르는 상태 인자 → 아무것도 안 함"

echo
echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]
