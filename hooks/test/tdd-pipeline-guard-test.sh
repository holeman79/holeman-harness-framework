#!/bin/bash
# tdd-pipeline-guard 방아쇠 검증 —「태우라고 지목했나」와「그냥 이야기했나」를 가르는지 본다.
#
# ⚠ 이 훅이 틀리는 두 방식은 값이 다르다:
#    헛경보(이야기만 했는데 발화) = 싸다 — 한 줄 무시하면 끝.
#    놓침(진짜 시켰는데 침묵)     = 비싸다 — 파이프라인을 통째로 건너뛴다(과거 3회).
#    그래서 「놓침」 케이스가 깨지면 더 크게 봐야 한다.
#
# 실행: bash ~/.claude/hooks/test/tdd-pipeline-guard-test.sh

set -u
HOOK="$(cd "$(dirname "$0")/.." && pwd)/tdd-pipeline-guard.py"
pass=0; fail=0

check() {           # check <기대: fire|quiet> <설명> <프롬프트>
  local want="$1" desc="$2" prompt="$3"
  local got
  got=$(python3 - "$HOOK" "$prompt" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("guard", sys.argv[1])
g = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(g)
except SystemExit:
    pass
print("fire" if g.pipeline_named(sys.argv[2].lower()) else "quiet")
PY
)
  if [ "$got" = "$want" ]; then
    pass=$((pass+1)); printf '  ✅ %-6s %s\n' "$got" "$desc"
  else
    fail=$((fail+1)); printf '  ❌ %-6s (기대 %s) %s\n     └ %s\n' "$got" "$want" "$desc" "$prompt"
  fi
}

echo "== A. 태우라고 지목했다 — 반드시 발화 (놓치면 비싸다) =="
check fire  "슬래시 호출"                 "/tdd-pipeline plans/PLAN-x.md 를 구현해줘"
check fire  "슬래시 + 공백"               "/tdd pipeline 으로 진행해줘"
check fire  "⭐ 슬래시 없는 진짜 지시(2026-08-20 사건)" "TDD 파이프라인으로 다음 기능을 구현해줘"
check fire  "⭐ 짧은 명령형(메모리: 명령형을 놓친다)"              "파이프라인 태워줘"
check fire  "태우다 활용형"               "이번 건 파이프라인으로 태우자 진행해줘"
check fire  "영문 표기 + 명령형"          "tdd-pipeline 으로 만들어줘"

echo "== B. 이야기만 했다 — 침묵해야 한다 (2026-08-21 오발 사례) =="
check quiet "질문"                        "부채 ①도 tdd-pipeline 으로 할 일이야?"
check quiet "부정 — 대상이 아니다"        "지금 /tdd-pipeline 을 태울 필요가 없는 일에도 태우려 한 거잖아"
check quiet "부정 — 쓰지 마라"            "이건 파이프라인 말고 그냥 해줘"
check quiet "설명 요청"                   "파이프라인이 뭔지 설명해줘"
check quiet "무관한 말"                   "CLAUDE.md 는 200줄 내로 유지해야 하는데"
check quiet "훅 자체를 손보는 말"         "훅도 수정하고 커밋해줘"


# ── classify() — 무엇을 프로덕션으로 세고 무엇을 테스트로 세나 ────────────────────
# ⚠ 방아쇠(pipeline_named)만 재던 하네스였다. 2026-08-22 에 **판정기 쪽**이 실제로 오작동했다 —
#   musinsa-clone 에서 `.sh` 하네스 2개를 같이 올렸는데 훅이 「테스트 0개」로 보고 커밋을 막았다.
classify() {        # classify <기대 prod 개수> <기대 test 개수> <설명> <파일...>
  local want_prod="$1" want_tests="$2" desc="$3"; shift 3
  local got
  got=$(python3 - "$HOOK" "$@" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("guard", sys.argv[1])
g = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(g)
except SystemExit:
    pass
prod, tests = g.classify(sys.argv[2:])
print(f"{len(prod)}/{len(tests)}")
PY
)
  if [ "$got" = "$want_prod/$want_tests" ]; then
    pass=$((pass+1)); printf '  ✅ %-7s %s\n' "$got" "$desc"
  else
    fail=$((fail+1)); printf '  ❌ %-7s (기대 %s/%s) %s\n' "$got" "$want_prod" "$want_tests" "$desc"
  fi
}

echo "== C. classify — 쉘 하네스는 **테스트로만** 세어야 한다 =="
classify 1 1 "⭐ 실제 차단 사례: .py 프로덕션 + test/ 밑 .sh 하네스" \
  "backend/script/generate-dev-seed.py" "backend/script/test/seed-campaign-test.sh"
classify 3 2 "⭐⭐ 2026-08-22 그 커밋 그대로 (막히면 안 된다)" \
  "backend/script/generate-dev-seed.py" "backend/script/generate-review-survey-sql.py" \
  "backend/script/harvest-category-tree.py" \
  "backend/script/test/research-snapshot-test.sh" \
  "backend/script/test/research-snapshot-mutation-test.sh"
classify 0 0 "⛔ test/ 밖의 .sh 는 **프로덕션으로도 안 센다** (배포 스크립트 오탐 방지)" \
  "backend/script/measure-up.sh" "infra/scripts/env.sh"
classify 1 0 "test/ 밖 .sh 가 섞여도 .py 만 프로덕션이다" \
  "backend/script/generate-dev-seed.py" "backend/script/measure-up.sh"
classify 0 1 "테스트만 바뀐 변경" "backend/script/test/seed-snap-test.sh"
classify 1 1 "기존 규칙은 그대로 — .kt 는 양쪽 다 센다" \
  "src/main/kotlin/Foo.kt" "src/test/kotlin/FooTest.kt"

echo "== D. JS/TS 러너 부재 예외 — 러너가 없을 때만 열리고, 생기면 스스로 닫힌다 =="
runnerless() {      # runnerless <기대: exempt|guard> <설명> <devDeps JSON> <prod...>
  local want="$1" desc="$2" deps="$3"; shift 3
  local got
  got=$(python3 - "$HOOK" "$deps" "$@" <<'PY'
import importlib.util, sys, tempfile, os, json
spec = importlib.util.spec_from_file_location("guard", sys.argv[1])
g = importlib.util.module_from_spec(spec)
try:
    spec.loader.exec_module(g)
except SystemExit:
    pass
deps = json.loads(sys.argv[2])
prod = sys.argv[3:]
root = tempfile.mkdtemp()
os.makedirs(os.path.join(root, "frontend/src/pages"), exist_ok=True)
with open(os.path.join(root, "frontend/package.json"), "w") as f:
    json.dump({"devDependencies": deps, "scripts": {"build": "vite build"}}, f)
print("exempt" if g.all_prod_in_runnerless_js_package(prod, root) else "guard")
PY
)
  if [ "$got" = "$want" ]; then
    pass=$((pass+1)); printf '  ✅ %-6s %s\n' "$got" "$desc"
  else
    fail=$((fail+1)); printf '  ❌ %-6s (기대 %s) %s\n' "$got" "$want" "$desc"
  fi
}

runnerless exempt "⭐ 2026-08-27 그 커밋: .tsx 만 + 러너 없는 package.json (풀려야 한다)" \
  '{"vite":"^8"}' "frontend/src/pages/IocsPage.tsx" "frontend/src/components/IocTable.tsx"
runnerless guard  "vitest 가 생기면 재무장" \
  '{"vite":"^8","vitest":"^2"}' "frontend/src/pages/IocsPage.tsx"
runnerless guard  ".kt 가 섞이면 예외 없음" \
  '{"vite":"^8"}' "frontend/src/pages/IocsPage.tsx" "src/main/kotlin/Foo.kt"
runnerless guard  "package.json 을 못 찾으면 보수적으로 가드 유지" \
  '{"vite":"^8"}' "elsewhere/src/App.tsx"

echo
echo "결과: 통과 $pass · 실패 $fail"
[ "$fail" -eq 0 ] || exit 1
