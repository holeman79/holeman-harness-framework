#!/usr/bin/env bash
# identifier-check 회귀 — 임시 git 저장소에 줄을 스테이징해 pre-commit 판정(exit)을 본다.
# 실행: bash hooks/test/identifier-check-test.sh
# ⚠ 이 파일 자체가 공용 코어에 커밋되므로 식별자를 문자 그대로 적지 않는다 — printf 로 조립한다.
set -u
unset $(git rev-parse --local-env-vars)   # git 훅 안에서 불려도 GIT_DIR 등을 물려받아 바깥 저장소를 치지 않게
CHECK="$(cd "$(dirname "$0")/../.." && pwd)/git-hooks/identifier-check.py"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
REPO="$TMP/core"; PRIV="$TMP/holeman-harness-private"
mkdir -p "$REPO" "$PRIV/acme"
printf 'acmecorp\n# 주석 줄은 무시\n' > "$PRIV/acme/forbidden-words.txt"
git -C "$REPO" init -q; git -C "$REPO" config user.email t@t; git -C "$REPO" config user.name t
printf 'base\n%s\n' "$(printf '/Us%s/%s' ers olduser)" > "$REPO/a.md"   # 기존 줄에 식별자 — 추가 줄이 아니므로 통과해야 한다
git -C "$REPO" add -A; git -C "$REPO" commit -qm init

pass=0; fail=0
check() {  # $1=기대(block|pass) $2=설명 $3=추가할 줄
  printf '%s\n' "$3" >> "$REPO/a.md"; git -C "$REPO" add -A
  (cd "$REPO" && HOLEMAN_HARNESS_PRIVATE="$PRIV" python3 "$CHECK" >/dev/null 2>&1); rc=$?
  git -C "$REPO" checkout -q -- a.md 2>/dev/null; git -C "$REPO" reset -q; git -C "$REPO" checkout -q -- a.md
  if { [ "$1" = block ] && [ $rc = 1 ]; } || { [ "$1" = pass ] && [ $rc = 0 ]; }; then
    echo "  ✅ $1 — $2"; pass=$((pass+1)); else echo "  ❌ 기대 $1, rc=$rc — $2"; fail=$((fail+1)); fi
}

check block "개인 절대경로"            "경로 $(printf '/Us%s/%s' ers alice)/x"
check pass  "가상 계정 경로"           "경로 $(printf '/Us%s/someone' ers)/x"
check block "티켓 키 모양"             "티켓 $(printf '%s-%s' ABCD 1724)"
check pass  "허용 접두어(ADR·UTF·PROJ)" "$(printf '%s-%s %s-%s %s-%s' ADR 001 UTF 8x PROJ 123)"
check pass  "계획서 파일명(PLAN-날짜)" "$(printf 'docs/plans/%s-%s-09-26-demo.md' PLAN 2026)"
check block "MR 번호 모양"             "머지 $(printf '!%s' 789)"
check pass  "가상 MR 번호"             "머지 $(printf '!%s' 456)"
check pass  "!= 연산자·이미지 문법"      'if a != b; ![img](x.png)'
check block "오버레이 금지어(대소문자 무시)" "프로젝트 $(printf 'Acme%s' Corp) 배경"
check pass  "우회 주석"                "티켓 $(printf '%s-%s' ABCD 1724)  # identifier-ok"
check pass  "평범한 줄"                "규칙 본문 한 줄"
# 사설 IP(10/8·172.16/12·192.168/16) — 2026-09-27: settings.json 권한 규칙에 사내 IP 가 들어와 3커밋 동안 못 잡았다
check block "사설 IP 10/8 (권한 규칙 모양)"  "$(printf '"Bash(ssh someone@%s.%s.%s.%s:*)",' 10 0 20 141)"
check block "사설 IP 172.16/12"        "호스트 $(printf '%s.%s.%s.%s' 172 31 5 9)"
check block "사설 IP 192.168/16"       "게이트웨이 $(printf '%s.%s.%s.%s' 192 168 0 1)"
check pass  "172.16/12 밖(172.32)"     "호스트 $(printf '%s.%s.%s.%s' 172 32 5 9)"
check pass  "공인 IP"                  "DNS 8.8.8.8"
check pass  "버전 문자열 안의 10."      "버전 v1.10.0.2 · 3.10.0.1.4 · 1.2.3"
check pass  "루프백"                   "http://127.0.0.1:8080"

# 오버레이 없음(팀원 머신) — 금지어는 안 돌고 내장 패턴만
printf '%s\n' "$(printf 'Acme%s' Corp)" >> "$REPO/a.md"; git -C "$REPO" add -A
(cd "$REPO" && HOLEMAN_HARNESS_PRIVATE="$TMP/none" python3 "$CHECK" >/dev/null 2>&1); rc=$?
git -C "$REPO" reset -q; git -C "$REPO" checkout -q -- a.md
if [ $rc = 0 ]; then echo "  ✅ pass — 오버레이 없으면 금지어 검사 생략"; pass=$((pass+1)); else echo "  ❌ 오버레이 없음 rc=$rc"; fail=$((fail+1)); fi

echo; echo "결과: 통과 $pass · 실패 $fail"
[ $fail = 0 ]
