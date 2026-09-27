#!/usr/bin/env bash
# pre-commit 회귀 — 임시 저장소에 git-hooks/ 를 복사해 core.hooksPath 로 걸고 실제 `git commit` 의 성패를 본다.
# 실행: bash hooks/test/pre-commit-test.sh
set -u
unset $(git rev-parse --local-env-vars)   # git 훅 안에서 불려도 GIT_DIR 등을 물려받아 바깥 저장소를 치지 않게
SRC="$(cd "$(dirname "$0")/../.." && pwd)/git-hooks"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
REPO="$TMP/core"
g() { git -C "$REPO" -c user.email=t@t -c user.name=t "$@"; }
git init -q -b master "$REPO"; cp -R "$SRC" "$REPO/git-hooks"
echo base > "$REPO/a.md"; g add -A; g commit -q --no-verify -m init
g config core.hooksPath git-hooks
export HOLEMAN_HARNESS_PRIVATE="$TMP/none"

pass=0; fail=0; n=0
check() {  # $1=기대(block|pass) $2=설명 · 나머지는 커밋 앞에 붙일 환경변수
  local want="$1" desc="$2"; shift 2; n=$((n+1))
  echo "line $n" >> "$REPO/a.md"; g add -A
  env "$@" git -C "$REPO" -c user.email=t@t -c user.name=t commit -q -m "c$n" >/dev/null 2>&1; rc=$?
  [ $rc = 0 ] || { g reset -q; g checkout -q -- a.md; }
  if { [ "$want" = block ] && [ $rc != 0 ]; } || { [ "$want" = pass ] && [ $rc = 0 ]; }; then
    echo "  ✅ $want — $desc"; pass=$((pass+1)); else echo "  ❌ 기대 $want, rc=$rc — $desc"; fail=$((fail+1)); fi
}

check block "master 직접 커밋"
check pass  "master 라도 ALLOW_MASTER_COMMIT=1 이면 통과" ALLOW_MASTER_COMMIT=1
g switch -q -c fix/x
check pass  "feature 브랜치 커밋"
g switch -q -c main
check block "main 직접 커밋"

# 짝 테스트가 바깥 커밋의 GIT_DIR·GIT_INDEX_FILE 을 물려받지 않는다 — 임시 저장소를 만드는 짝 테스트가 이 저장소를 치면 안 된다.
# linked worktree 에서 커밋해야 재현된다 — 훅의 GIT_DIR 이 절대경로(.git/worktrees/<이름>)가 된다(일반 트리는 상대 .git).
g switch -q fix/x
g worktree add -q "$TMP/wt" -b fix/leak
WT="$TMP/wt"; mkdir -p "$WT/hooks/test"
printf '%s\n' '#!/usr/bin/env bash' 'd="$(mktemp -d)"; git init -q -b master "$d/x"; rc=$?; rm -rf "$d"; exit $rc' > "$WT/hooks/test/leaky-test.sh"
echo tool > "$WT/hooks/leaky.sh"; git -C "$WT" add -A
git -C "$WT" -c user.email=t@t -c user.name=t commit -q -m leaky >/dev/null 2>&1; rc=$?
bare="$(git --git-dir="$REPO/.git" config --get core.bare)"
if [ $rc = 0 ] && [ "$bare" = false ]; then echo "  ✅ pass — 짝 테스트의 git init 이 바깥 저장소를 재초기화하지 않는다"; pass=$((pass+1))
else echo "  ❌ 짝 테스트 누수 — commit rc=$rc, core.bare=$bare"; fail=$((fail+1)); git --git-dir="$REPO/.git" config core.bare false; fi

echo; echo "결과: 통과 $pass · 실패 $fail"
[ $fail = 0 ]
