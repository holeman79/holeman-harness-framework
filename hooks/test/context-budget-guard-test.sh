#!/bin/bash
# context-budget-guard 검증 — 소프트 상한(30%) 위/아래, 사용자 override, PreToolUse 1회성, 폴백 분모,
#   Stop 은 하드 상한(50%)에서만 되돌린다(소프트~하드 사이는 진행 중 작업 마무리 구간), fail-open.
#
# 격리: HOME 을 임시 디렉토리로 바꿔 실제 ~/.claude/ctx 를 건드리지 않는다.
# 실행: bash ~/.claude/hooks/test/context-budget-guard-test.sh
set -u
HOOK="$(cd "$(dirname "$0")/.." && pwd)/context-budget-guard.py"
export HOME="$(mktemp -d)"; mkdir -p "$HOME/.claude/ctx"
trap 'rm -rf "$HOME"' EXIT
SID="test-session"
TR="$HOME/transcript.jsonl"
pass=0; fail=0

transcript() {  # transcript <컨텍스트 토큰>  — 마지막 assistant usage 가 그 값이 되게 쓴다
  python3 - "$TR" "$1" <<'PY'
import json,sys
p,tok=sys.argv[1],int(sys.argv[2])
with open(p,'w') as f:
    f.write(json.dumps({"type":"user","message":{"content":"x"}})+"\n")
    f.write(json.dumps({"type":"assistant","message":{"usage":{"input_tokens":100,"cache_read_input_tokens":tok-100,"cache_creation_input_tokens":0}}})+"\n")
PY
}
ctxfile() { echo "{\"session_id\":\"$SID\",\"context_window_size\":$1,\"total_input_tokens\":0,\"updated_at\":0}" > "$HOME/.claude/ctx/$SID.json"; }
turn() {  # turn <컨텍스트 토큰> <프롬프트> <도구,도구|none> <handoff|none>  — 한 턴 전체를 쓴다
  python3 - "$TR" "$1" "$2" "$3" "$4" <<'PY'
import json,sys
p,tok,prompt,tools,hand=sys.argv[1:6]; tok=int(tok)
u={"input_tokens":100,"cache_read_input_tokens":tok-100,"cache_creation_input_tokens":0}
with open(p,'w') as f:
    f.write(json.dumps({"type":"user","promptId":"p0","message":{"content":"이전 턴"}})+"\n")
    f.write(json.dumps({"type":"assistant","message":{"content":[{"type":"text","text":"▼▼▼ 여기부터 복사 (이전 턴 인계)"}],"usage":u}})+"\n")
    f.write(json.dumps({"type":"user","promptId":"p1","message":{"content":prompt}})+"\n")
    if tools!="none":
        for tname in tools.split(","):
            f.write(json.dumps({"type":"assistant","message":{"content":[{"type":"tool_use","name":tname}],"usage":u}})+"\n")
            f.write(json.dumps({"type":"user","promptId":"p1","message":{"content":[{"type":"tool_result","content":"ok"}]}})+"\n")  # 실제로 tool_result 에도 promptId 가 붙는다
    text="▼▼▼ 여기부터 복사 (COPY FROM HERE)" if hand=="handoff" else "작업 끝났다."
    f.write(json.dumps({"type":"assistant","message":{"content":[{"type":"text","text":text}],"usage":u}})+"\n")
PY
}
run() {  # run <event> [prompt] [extras-json]  → stdout
  local extras="${3:-}"; [ -z "$extras" ] && extras='{}'
  python3 - "$HOOK" "$1" "$SID" "$TR" "${2:-}" "$extras" <<'PY'
import json,subprocess,sys
hook,event,sid,tr,prompt,extras=sys.argv[1:7]
inp={"hook_event_name":event,"session_id":sid,"transcript_path":tr,"prompt":prompt,"tool_name":"Edit"}
inp.update(json.loads(extras or "{}"))
r=subprocess.run(["python3",hook],input=json.dumps(inp),capture_output=True,text=True)
sys.stdout.write(r.stdout); sys.exit(r.returncode)
PY
}
check() {  # check <fire|quiet|block> <설명> <출력>
  local want="$1" desc="$2" out="$3" got
  if   [[ "$out" == *'"decision": "block"'* ]]; then got=block
  elif [[ "$out" == *context-budget* ]];        then got=fire
  else got=quiet; fi
  if [ "$got" = "$want" ]; then pass=$((pass+1)); printf '  ✅ %-6s %s\n' "$got" "$desc"
  else fail=$((fail+1)); printf '  ❌ %-6s %s  (기대 %s)\n' "$got" "$desc" "$want"; fi
}

echo "── 상태줄 창 크기 1,000,000 ──"
ctxfile 1000000
transcript 250000; check quiet "25% · UserPromptSubmit"                    "$(run UserPromptSubmit '다음 뭐 할까')"
transcript 350000; check fire  "35% · UserPromptSubmit"                    "$(run UserPromptSubmit '이것도 구현해줘')"
check quiet "35% · '이 세션에서 계속' 명시 → 사용자 지시 우선"             "$(run UserPromptSubmit '이 세션에서 계속 진행해')"
rm -f "$HOME/.claude/ctx/$SID.notified"
check fire  "35% · PreToolUse 첫 발화"                                     "$(run PreToolUse)"
check quiet "35% · PreToolUse 두 번째 → 마커로 침묵"                       "$(run PreToolUse)"
transcript 250000; run UserPromptSubmit '응' >/dev/null
[ ! -e "$HOME/.claude/ctx/$SID.notified" ] && { pass=$((pass+1)); echo "  ✅ 25% 로 내려오면 마커 제거"; } || { fail=$((fail+1)); echo "  ❌ 마커가 남아 있다"; }
transcript 350000; check fire  "다시 35% · PreToolUse 재발화"              "$(run PreToolUse)"

echo "── 상태줄 파일 없음 → settings 로 분모 근사 (settings 없음 = 200k) ──"
rm -f "$HOME/.claude/ctx/$SID.json" "$HOME/.claude/ctx/$SID.notified"
transcript 70000;  check fire  "70k/200k = 35%"                             "$(run UserPromptSubmit '고쳐줘')"
transcript 50000;  check quiet "50k/200k = 25%"                             "$(run UserPromptSubmit '고쳐줘')"
mkdir -p "$HOME/.claude"; echo '{"model":"claude-fable-5-1[1m]"}' > "$HOME/.claude/settings.json"
transcript 70000;  check quiet "settings [1m] → 70k/1M = 7%"                "$(run UserPromptSubmit '고쳐줘')"

echo "── Stop: 소프트~하드 사이(30~50%)는 진행 중 작업 마무리 구간 — 되돌리지 않는다 ──"
rm -f "$HOME/.claude/ctx/$SID".*; ctxfile 1000000
turn 350000 "이것도 구현해줘" "Edit,Bash" none;   check quiet "35% · Edit+Bash · 인계 없음 → 소프트 구간이라 통과"  "$(run Stop)"
turn 450000 "이것도 구현해줘" "Edit,Bash" none;   check quiet "45% · Edit+Bash · 인계 없음 → 아직 하드 아래"        "$(run Stop)"

echo "── Stop: 하드 상한(50%) 부터는 작업한 턴을 인계 없이 못 끝낸다 ──"
turn 550000 "이것도 구현해줘" "Edit,Bash" none;   check block "55% · Edit+Bash · 인계 없음"                      "$(run Stop)"
turn 550000 "이것도 구현해줘" "Edit,Bash" handoff; check quiet "55% · Edit+Bash · 인계 구분선 있음"               "$(run Stop)"
turn 550000 "이건 왜 그래?"   none        none;    check quiet "55% · 도구 없음(질문 답변) → 안 막는다"            "$(run Stop)"
turn 550000 "구현해줘"        "Read,Grep" none;    check quiet "55% · Read/Grep 만 → 작업 아님"                    "$(run Stop)"
turn 250000 "구현해줘"        "Edit"      none;    check quiet "25% · Edit · 상한 아래"                            "$(run Stop)"
turn 550000 "이 세션에서 계속 진행해" "Edit" none; check quiet "55% · 사용자 override"                            "$(run Stop)"
turn 550000 "구현해줘" "Edit" none
check quiet "55% · 트랜스크립트엔 없지만 last_assistant_message 에 구분선 → 통과" "$(run Stop '' '{"last_assistant_message":"▼▼▼ 여기부터 복사"}')"
rm -f "$HOME/.claude/ctx/$SID.stopblocks"
check block "되돌림 1회째"                                                  "$(run Stop)"
check block "되돌림 2회째"                                                  "$(run Stop)"
check quiet "3회째 → 놓아준다 (무한 루프 방지)"                             "$(run Stop)"
run UserPromptSubmit '다음' >/dev/null
check block "새 프롬프트로 카운터 리셋 → 다시 막는다"                       "$(run Stop)"

echo "── fail-open ──"
out=$(echo 'not json' | python3 "$HOOK"); rc=$?
[ $rc -eq 0 ] && [ -z "$out" ] && { pass=$((pass+1)); echo "  ✅ 깨진 stdin → 출력 없음, exit 0"; } || { fail=$((fail+1)); echo "  ❌ 깨진 stdin 처리 (rc=$rc out=$out)"; }
out=$(echo '{"hook_event_name":"UserPromptSubmit","session_id":"nope","transcript_path":"/nonexistent"}' | python3 "$HOOK"); rc=$?
[ $rc -eq 0 ] && [ -z "$out" ] && { pass=$((pass+1)); echo "  ✅ 트랜스크립트 없음 → 침묵"; } || { fail=$((fail+1)); echo "  ❌ 트랜스크립트 없음 (rc=$rc)"; }

echo; echo "통과 $pass · 실패 $fail"
[ $fail -eq 0 ]
