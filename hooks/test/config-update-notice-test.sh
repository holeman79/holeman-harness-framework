#!/usr/bin/env bash
# config-update-notice 회귀 — 임시 HOME 의 ~/.claude/CLAUDE.md 를 임시 클론으로 링크하고 출력(경고 문구)을 본다.
# 실행: bash hooks/test/config-update-notice-test.sh
set -u
unset $(git rev-parse --local-env-vars)   # git 훅 안에서 불려도 GIT_DIR 등을 물려받아 바깥 저장소를 치지 않게
HOOK="$(cd "$(dirname "$0")/.." && pwd)/config-update-notice.sh"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
g() { git -c user.email=t@t -c user.name=t -c init.defaultBranch=master "$@"; }
g init -q --bare "$TMP/origin.git"
g clone -q "$TMP/origin.git" "$TMP/core" 2>/dev/null
echo base > "$TMP/core/CLAUDE.md"; g -C "$TMP/core" add -A; g -C "$TMP/core" commit -qm init; g -C "$TMP/core" push -q origin master
mkdir -p "$TMP/home/.claude"; ln -s "$TMP/core/CLAUDE.md" "$TMP/home/.claude/CLAUDE.md"
run() { HOME="$TMP/home" HOLEMAN_HARNESS_PRIVATE="$TMP/none" bash "$HOOK" 2>&1; }

pass=0; fail=0
check() {  # $1=설명 $2=기대 패턴(빈 문자열이면 무출력 기대)
  out="$(run)"
  if { [ -z "$2" ] && [ -z "$out" ]; } || { [ -n "$2" ] && printf '%s' "$out" | grep -q -- "$2"; }; then
    echo "  ✅ $1"; pass=$((pass+1)); else echo "  ❌ $1 — 출력: ${out:-<없음>}"; fail=$((fail+1)); fi
}

check "master·최신이면 아무것도 안 찍는다" ""

g -C "$TMP/core" switch -q -c fix/merged
g -C "$TMP/core" switch -q master
g -C "$TMP/core" switch -q fix/merged
check "머지된 브랜치에 있으면 머지됐다고 경고" "이미 master 에 머지된 브랜치다"

echo more >> "$TMP/core/CLAUDE.md"; g -C "$TMP/core" commit -qam more
check "머지된 브랜치에 커밋을 더 쌓았어도 기본 브랜치 아님을 경고" "master 가 아니라 fix/merged 에 있다"
out="$(run)"
if printf '%s' "$out" | grep -q "이미 master 에 머지된"; then echo "  ❌ master 에 없는 커밋이 있는데 머지됐다고 함"; fail=$((fail+1)); else echo "  ✅ master 에 없는 커밋이 있으면 '머지됨'을 붙이지 않는다"; pass=$((pass+1)); fi

g -C "$TMP/core" switch -q --detach HEAD
check "detached HEAD 도 경고" "(detached HEAD) 에 있다"

g -C "$TMP/core" switch -q master
g clone -q "$TMP/origin.git" "$TMP/other" 2>/dev/null
echo x >> "$TMP/other/CLAUDE.md"; g -C "$TMP/other" commit -qam x; g -C "$TMP/other" push -q origin master
g -C "$TMP/core" fetch -q
check "기존 동작 유지 — 원격보다 뒤처지면 알린다" "1커밋 뒤처져 있다"
out="$(run)"
if printf '%s' "$out" | grep -q "master 가 아니라"; then echo "  ❌ master 인데 브랜치 경고"; fail=$((fail+1)); else echo "  ✅ master 에선 브랜치 경고 없음"; pass=$((pass+1)); fi

echo; echo "결과: 통과 $pass · 실패 $fail"
[ $fail = 0 ]
