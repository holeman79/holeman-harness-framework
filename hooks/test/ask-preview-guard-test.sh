#!/bin/bash
# ask-preview-guard 검증 — preview 차단 + 대안 선택 질문의 도식 표지 요구.
#
# ⚠ 틀리는 두 방식의 값이 다르다:
#    헛경보(순수 확인 질문인데 막음) = 싸다 — 표지 한 줄 달면 끝.
#    놓침(대안 질문인데 통과)       = 비싸다 — 사용자가 머릿속으로 렌더해야 한다(2026-09-27 질책).
#
# 실행: bash ~/.claude/hooks/test/ask-preview-guard-test.sh

set -u
HOOK="$(cd "$(dirname "$0")/.." && pwd)/ask-preview-guard.py"
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
DIAGRAM="$TMP/d.html"; echo '<svg></svg>' > "$DIAGRAM"
pass=0; fail=0

check() {           # check <기대: deny|allow> <설명> <tool_input JSON>
  local want="$1" desc="$2" input="$3" got
  out=$(printf '{"tool_name":"AskUserQuestion","tool_input":%s}' "$input" | python3 "$HOOK")
  if echo "$out" | grep -q '"deny"'; then got=deny; else got=allow; fi
  if [ "$got" = "$want" ]; then
    pass=$((pass+1)); printf '  ✅ %-5s %s\n' "$got" "$desc"
  else
    fail=$((fail+1)); printf '  ❌ %-5s (기대 %s) %s\n' "$got" "$want" "$desc"
  fi
}

q() {  # q <질문> <라벨1> <라벨2> — 옵션 2개짜리 질문 JSON
  printf '{"question":"%s","header":"H","multiSelect":false,"options":[{"label":"%s","description":"d"},{"label":"%s","description":"d"}]}' "$1" "$2" "$3"
}

echo "== A. 대안 선택 질문 — 표지 없으면 막는다 (놓치면 비싸다) =="
check deny  "⭐ 2026-09-27 Q4 모양: 추천안 그대로 / 다른 안" "{\"questions\":[$(q '통합 승인 조합 이대로?' '세 조합 그대로 (Recommended)' '두 버튼만')]}"
check deny  "⭐ 한 호출에 표지 있는 Q + 없는 Q 섞임"         "{\"questions\":[$(q "Q1 (도식: $DIAGRAM#q1)" 'A' 'B'),$(q 'Q5 나머지 주문?' '표시만' '자동 거절')]}"
check deny  "표지는 있는데 파일이 없다"                    "{\"questions\":[$(q '어느 안? (도식: /nonexistent/x.html)' 'A' 'B')]}"
check deny  "상대경로 표지"                               "{\"questions\":[$(q '어느 안? (도식: diagrams/x.html)' 'A' 'B')]}"
check deny  "preview 필드"                               '{"questions":[{"question":"q","header":"H","multiSelect":false,"options":[{"label":"A","description":"d","preview":"x"},{"label":"B","description":"d"}]}]}'

echo "== B. 통과해야 하는 것 (헛경보) =="
check allow "표지 + 실제 파일"                            "{\"questions\":[$(q "어느 안? (도식: $DIAGRAM)" 'A' 'B')]}"
check allow "표지 + 앵커"                                 "{\"questions\":[$(q "어느 안? (도식: $DIAGRAM#q4)" 'A' 'B')]}"
check allow "전각 콜론 표지"                              "{\"questions\":[$(q "어느 안? (도식： $DIAGRAM)" 'A' 'B')]}"
check allow "순수 확인: 진행 / 보류"                       "{\"questions\":[$(q '진행할까요?' '진행' '보류')]}"
check allow "순수 확인: 예 / 아니오"                       "{\"questions\":[$(q '머지할까요?' '예' '아니오')]}"
check allow "질문 0개"                                     '{"questions":[]}'

echo
echo "합계: 통과 $pass · 실패 $fail"
[ "$fail" -eq 0 ]
