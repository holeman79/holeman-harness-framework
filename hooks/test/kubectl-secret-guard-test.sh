#!/bin/bash
# kubectl-secret-guard 검증 — Secret 값 덤프는 막고, 캐시($())·파일·describe·이름 조회는 연다.
#
# ⚠ 틀리는 두 방식의 값이 다르다:
#    놓침(값 덤프를 통과시킴) = 비싸다 — base64 비밀이 대화 기록에 남는다(09-11 하루 세 번). 회전 말곤 못 되돌린다.
#    과잉(무해한 조회를 막음) = 싸다 — describe 나 $() 로 바꾸면 끝.
#
# 실행: bash ~/.claude/hooks/test/kubectl-secret-guard-test.sh

set -u
unset $(git rev-parse --local-env-vars)   # git 훅 안에서 불려도 GIT_DIR 등을 물려받아 바깥 저장소를 치지 않게
HOOK="$(cd "$(dirname "$0")/.." && pwd)/kubectl-secret-guard.py"
pass=0; fail=0

run() {   # run <기대 block|allow> <설명> <명령>
  local out got
  out="$(python3 -c 'import json,sys;print(json.dumps({"tool_name":"Bash","tool_input":{"command":sys.argv[1]}}))' "$3" | python3 "$HOOK")"
  if printf '%s' "$out" | grep -q '"deny"'; then got=block; else got=allow; fi
  if [ "$1" = "$got" ]; then pass=$((pass+1)); printf '  ✅ %-5s %s\n' "$got" "$2"
  else fail=$((fail+1)); printf '  ❌ %-5s (기대 %s) %s\n' "$got" "$1" "$2"; fi
}

echo "── 막아야 한다"
run block "get -o json 맨 출력"            "kubectl -n inc get secret x -o json"
run block "get -o yaml 맨 출력"            "kubectl get secret x -o yaml"
run block "09-11 유출 형태: custom-columns .data | sed" "kubectl -n inc get secret x -o custom-columns=D:.data | sed 's/a/b/'"
run block "jsonpath .data | base64 맨 출력" "kubectl get secret x -o jsonpath='{.data}' | base64 -d"
run block "go-template 가 .data 참조"       "kubectl get secret x -o go-template='{{.data.password}}'"
run block "| cat 로도 터미널"               "kubectl get secret x -ojson | cat"
run block "oc 도 같은 문법"                 "oc get secret x -o yaml"
run block "--output json 긴 플래그"         "kubectl get secret x --output json"
run block "복수형 secrets"                  "kubectl get secrets -n inc -o yaml"

echo "── 통과해야 한다"
run allow "describe (크기만)"               "kubectl -n inc describe secret x"
run allow "\$() 캡처 + base64"              "PW=\$(kubectl get secret x -o jsonpath='{.data.password}' | base64 -d)"
run allow "파일 리다이렉트"                  "kubectl get secret x -o yaml > /tmp/s.yaml"
run allow "-o name (값 아님)"                "kubectl get secret -o name"
run allow "jsonpath metadata.name (data 미참조)" "kubectl get secret x -o jsonpath='{.metadata.name}'"
run allow "get secret 목록(형식 없음)"       "kubectl get secret -n inc"
run allow "create --from-literal (입력)"     "kubectl create secret generic x --from-literal=p=\$(openssl rand -hex 16)"
run allow "secret 무관 명령"                 "kubectl get pods -n inc -o json"
run allow "산문에 secret"                    "echo 'rotate the secret please'"
run allow "커밋 메시지 heredoc 의 예시 명령"   "$(printf "git commit -F - <<'MSG'\nhooks: kubectl get secret x -o json | sed 로 샜다\nMSG")"
run allow "echo 에 예시 명령"                 "echo 'kubectl get secret x -o yaml 는 막힌다'"

echo
echo "결과: 통과 $pass · 실패 $fail"
[ "$fail" -eq 0 ]
