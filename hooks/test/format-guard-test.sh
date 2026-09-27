#!/bin/bash
# format-guard 검증 — 「설명형 응답에 시작 띠·질문줄·결론·Action 표·끝 마커가 있는가」 를 제대로 보는지.
#
# ⚠ 이 훅이 틀리는 두 방식은 값이 다르다:
#    거짓 통과(형식이 빠졌는데 통과) = 훅을 둔 이유가 사라진다 — 누락이 그대로 남는다.
#    거짓 차단(멀쩡한 턴을 되돌림)   = 비싸다 — 진행 보고·짧은 답까지 매번 되돌리면 훅을 꺼 버리게 된다.
#    그래서 「거짓 차단」 케이스(짧은 응답·인용된 영문·코드블록 안 영문)가 깨지면 더 크게 봐야 한다.
#
# 실행: bash ~/.claude/hooks/test/format-guard-test.sh

set -u
HOOK="$(cd "$(dirname "$0")/.." && pwd)/format-guard.py"
TMP="$(mktemp -d)"
pass=0; fail=0
seq_id=0
# 연속 차단 카운터는 세션별 상태 파일에 남는다. 훅은 tempfile.gettempdir() 를 쓰므로
# TMPDIR 을 테스트 임시 디렉토리로 돌려 **이전 실행에 오염되지 않게** 격리한다.
trap 'rm -rf "$TMP"' EXIT

report() {          # report <기대> <실제> <설명>
  if [ "$1" = "$2" ]; then pass=$((pass+1)); printf '  ✅ %-6s %s\n' "$2" "$3"
  else fail=$((fail+1)); printf '  ❌ %-6s (기대 %s) %s\n' "$2" "$1" "$3"; fi
}

run() {             # run <기대: allow|block> <설명> <본문파일> [세션id]
  local out got sid
  seq_id=$((seq_id+1))
  sid="${4:-test-$seq_id}"
  out=$(python3 -c '
import json,sys
print(json.dumps({"hook_event_name":"Stop","session_id":sys.argv[2],
                  "last_assistant_message":open(sys.argv[1],encoding="utf-8").read()}))' "$3" "$sid" | TMPDIR="$TMP" python3 "$HOOK")
  if grep -q '"block"' <<<"$out"; then got=block; else got=allow; fi
  report "$1" "$got" "$2"
}

full() {            # full [빼는 것] — 완전한 형식에서 한 부분만 뺀다
  python3 - "$1" <<'PY'
import sys
drop = sys.argv[1] if len(sys.argv) > 1 else ""
bar = "━"*40
end = "═"*39 + "◆     끝     ◆" + "═"*39
parts = []
if drop != "banner":
    parts += [bar, "🔴 **테스트 요약**", bar, ""]
parts += ["본문 문장입니다. "*150, ""]
if drop != "question":
    parts += ["> 📌 **질문**: 형식 훅이 제대로 도는가?", ""]
if drop != "conclusion":
    parts += ["## 결론", "한 줄로 끝나는 결론.", ""]
if drop != "action":
    parts += ["## 다음 해야할 Action"]
    if drop == "table":
        parts += ["- 사용자가 확인한다."]
    else:
        parts += ["| # | 누가 | 할 일 | 왜 지금 |", "|---|------|-------|---------|",
                  "| 1 | 사용자 | 확인한다 | 지금 필요하다 |"]
    parts += [""]
if drop != "endmark":
    parts += [end]
print("\n".join(parts))
PY
}

echo "── 통과해야 하는 것 ─────────────────────────────────────────"
full "" > "$TMP/ok.md";                     run allow "완전한 형식" "$TMP/ok.md"
printf '네, 확인했습니다. 브랜치를 만들었습니다.\n' > "$TMP/short.md"
                                            run allow "짧은 응답 — 한 줄 확인은 형식 대상이 아니다" "$TMP/short.md"
{ echo "진행 상황을 짧게 적는다."; printf '```\n%s\n```\n' "$(python3 -c 'print("x"*3000)')"; } > "$TMP/code.md"
                                            run allow "코드블록만 긴 응답 — 펜스 안은 길이에서 뺀다" "$TMP/code.md"
{ full ""; echo '> target under 200 lines per CLAUDE.md file reduces adherence'; } > "$TMP/quote.md"
                                            run allow "영문 인용줄(> 로 시작)은 한글 전용 위반이 아니다" "$TMP/quote.md"
{ full ""; printf '```\nthis is an english sentence inside a fenced code block ok\n```\n'; } > "$TMP/engcode.md"
                                            run allow "코드블록 안 영문도 위반이 아니다" "$TMP/engcode.md"

echo "── 막아야 하는 것 ───────────────────────────────────────────"
full banner     > "$TMP/b.md";              run block "시작 띠 없음(본문 1200자 초과)" "$TMP/b.md"
full question   > "$TMP/q.md";              run block "질문줄 없음 — 2026-09-08 신설" "$TMP/q.md"
full conclusion > "$TMP/c.md";              run block "결론 섹션 없음" "$TMP/c.md"
full action     > "$TMP/a.md";              run block "Action 섹션 없음" "$TMP/a.md"
full table      > "$TMP/t.md";              run block "Action 이 표가 아님 — 번호 지목이 안 된다" "$TMP/t.md"
full endmark    > "$TMP/e.md";              run block "끝 마커선 없음" "$TMP/e.md"
{ full ""; echo 'I measured the whole thing again and here is what came out.'; } > "$TMP/eng.md"
                                            run block "영문 서술 문장 — 한글 전용 위반" "$TMP/eng.md"

echo "── 새 세션 인계 프롬프트 — 복사 구분선 (2026-09-27) ─────────"
PROMPT="DEMO 100만 건 성능 데이터셋의 1만 시범 적재 준비를 시작할게. 먼저 ~/util/projects/acme/demo-backend/HANDOFF-perf-dataset-1m.md 와 계획서를 읽고, git status 로 다른 세션 작업을 확인해줘. 이번 세션 범위는 생성기 구현이다. 108 은 읽기만 한다."
{ full ""; printf '\n```\n%s\n```\n' "$PROMPT"; } > "$TMP/ho-bare.md"
                                            run block "인계 프롬프트를 구분선 없이 냄 (30~50% 구간 누락 재현)" "$TMP/ho-bare.md"
{ full ""; printf '\n▼▼▼  여기부터 복사 (COPY FROM HERE)  ▼▼▼\n\n```\n%s\n```\n\n▲▲▲  여기까지 복사 (COPY TO HERE)  ▲▲▲\n' "$PROMPT"; } > "$TMP/ho-ok.md"
                                            run allow "인계 프롬프트가 구분선 사이에 있음" "$TMP/ho-ok.md"
{ full ""; printf '\n```bash\ncat ~/util/projects/acme/demo-backend/HANDOFF-perf-dataset-1m.md\n```\n'; } > "$TMP/ho-cmd.md"
                                            run allow "HANDOFF 경로가 든 짧은 명령 블록 — 인계 프롬프트 아님" "$TMP/ho-cmd.md"
{ echo "새 세션에 붙여넣을 프롬프트입니다."; printf '```\n%s\n```\n' "$PROMPT"; } > "$TMP/ho-short.md"
                                            run block "짧은 응답이어도 인계 프롬프트면 구분선 검사" "$TMP/ho-short.md"

echo "── 교착 방지·견고성 ─────────────────────────────────────────"
run block "같은 결함 1회차" "$TMP/c.md" stuck-session
run block "같은 결함 2회차" "$TMP/c.md" stuck-session
run allow "같은 결함 3회차 — 가두지 않고 통과시킨다" "$TMP/c.md" stuck-session
got=$(printf 'not json' | python3 "$HOOK" >/dev/null 2>&1; echo "exit=$?")
report "exit=0" "$got" "깨진 입력 — fail-open"
got=$(python3 -c 'import json;print(json.dumps({"hook_event_name":"Stop","session_id":"x","last_assistant_message":""}))' | python3 "$HOOK")
report "" "$got" "빈 응답(도구만 쓴 턴) — 아무것도 내지 않는다"

echo
echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]
