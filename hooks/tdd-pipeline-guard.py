#!/usr/bin/env python3
"""tdd-pipeline-guard — 기능 개발이 파이프라인을 건너뛰고 커밋/PR 되는 것을 막는다.

배경(2026-08-01 kurly-clone P5-2): `/tdd-pipeline` 을 호출하지 않고 파이프라인 "모양"만
손으로 흉내 내다가 **리뷰 단계가 통째로 빠졌고**, 컨벤션을 깬 코드(`application` 서비스에
상수 companion object)가 GREEN 빌드로 PR 까지 올라갔다. 사람이 기억해서 커맨드를 호출하는
방식에 기대면 같은 실패가 반복된다.

그래서 **의지가 아니라 결과를 검사**한다:

  1. UserPromptSubmit — 기능 개발로 보이는 요청이면 `/tdd-pipeline` 을 쓰라고 컨텍스트에 주입한다.
  2. PreToolUse(Bash: git commit / gh pr create) — 변경분의 규모를 재고,
     기능 규모(Tier A)면 아래를 만족해야 통과시킨다.
       · 테스트 파일이 같이 바뀌었을 것 (프로덕션 코드만 늘어나는 것을 막는다)
       · 프로젝트 컨벤션 검사 통과 (`<repo>/.claude/convention-check.sh`)
     소규모(Tier B)는 컨벤션 검사만 본다 — 오탈자 고치는 데 파이프라인을 강제하지 않는다.

컨벤션 규칙은 **프로젝트가 소유한다**. 이 훅은 규칙을 모른다 — 레포에 검사 스크립트가 있으면
돌리고, 없으면 그 프로젝트에는 아무 제약도 걸지 않는다(다른 프로젝트를 깨뜨리지 않기 위해).

실패는 항상 fail-open — 가드 오류가 작업을 막지 않는다.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from hooks.skill_calls import command_call, explicit_invocation, unquoted_text

# ── 규모 기준 ────────────────────────────────────────────────
# 소스 파일 이 개수 이상이면 기능 개발로 본다.
TIER_A_FILE_THRESHOLD = 3

# 이 디렉토리 밑에 **새 파일**이 생기면 개수와 무관하게 기능 개발이다.
FEATURE_DIRS = ("/domain/", "/application/", "/api/", "/adapter/", "/repository/")

SOURCE_EXT = (".kt", ".java", ".ts", ".tsx", ".py", ".go")
# ⭐⭐ `.sh` 는 **테스트 쪽에서만** 센다 — 프로덕션으로는 절대 안 센다.
#   왜: 어떤 레포는 계약을 쉘 하네스로 검증한다(musinsa-clone 의 `backend/script/test/*-test.sh` —
#   시드가 굽는 산출물을 실제로 열어 대조한다). 그걸 못 보면 **테스트를 같이 올렸는데도**
#   「테스트 없이 프로덕션이 바뀌었다」로 막힌다(2026-08-22 실제 차단).
#   ⛔ 그렇다고 SOURCE_EXT 에 넣으면 배포·기동 스크립트 한 줄 고침이 「프로덕션 변경」으로 세어져
#   오탐이 는다. 그래서 **테스트 판정에만** 넓힌다.
TEST_EXT = SOURCE_EXT + (".sh",)
TEST_HINT = re.compile(r"(^|/)(test|tests|__tests__)/|Test\.[a-z]+$|\.test\.|\.spec\.")

COMMIT_RE = re.compile(r"\bgit\s+commit\b")
PR_RE = re.compile(r"\bgh\s+pr\s+create\b")

# 사용자가 파이프라인을 직접 지목한 말 — 이건 기본값이 아니라 **지시**다.
# 2026-08-20: "TDD 파이프라인으로 ... 구현해줘" 를 받고도 커맨드를 안 부르고
# 손으로 단계를 나눠 돌렸다. 이 패턴만은 명사 목록과 무관하게 항상 발화시킨다.
#
# ⚠ 2026-08-21 musinsa-clone — 방아쇠를 **호출 문법**으로 좁혔다.
# 맨 `파이프라인` 은 그것을 **이야기할 때 쓰는 낱말**이라, 질문("...도 tdd-pipeline 으로 할 일이야?")
# 과 **부정**("태울 필요가 없는 일에도 태우려 했잖아")에도 발화했다. 그 결과 CI 워크플로 설정처럼
# **애초에 대상이 아닌 일**까지 태우려 한 프롬프트가 나왔다(CLAUDE.md 「대상 아님」 절 신설의 계기).
# ⛔ 훅은 정당한지 판단할 수 없다 — 강제할 수 있는 것은 **선택이 드러나 있느냐**뿐이고,
#   새는 것은 `파이프라인: 생략 — <부류> (검증: <무엇>)` 한 줄이 받는다.
#
# 등록된 첫 줄 호출 OR 문장 끝의 실행 명령을 인정한다. Codex/Claude 표기를 묻는 질문에
# 이름이 등장했다는 이유로 파이프라인을 시작시키지 않는다(2026-09-21).
PIPELINE_IMPERATIVE_RE = re.compile(
    r"(tdd[-\s]?pipeline|파이프라인).{0,25}(구현해|만들어|진행해|태워|돌려|시작해|태우)"
    r"(?:줘|주세요|봐|자|라|어|요)*[\s.!~]*$"
)
# 「쓰지 마라」는 지목이 아니다 — 질문·부정·회고에는 침묵한다.
PIPELINE_NEGATED_RE = re.compile(r"(필요\s*가?\s*없|안\s*태워|말고|아니야|아닌|하지\s*마|없는\s*일)")


def pipeline_named(prompt: str) -> bool:
    """사용자가 파이프라인을 **태우라고 지목**했나. 이야기만 한 것과 가른다."""
    prompt = unquoted_text(prompt).lower()
    if explicit_invocation(prompt) in ('$tdd-pipeline', '/tdd-pipeline'):
        return True
    sentences = re.split(r'(?<=[.!?？])\s+|\n', prompt)
    return any(PIPELINE_IMPERATIVE_RE.search(sentence) and not PIPELINE_NEGATED_RE.search(sentence)
               for sentence in sentences)

# 기능 개발 요청으로 보이는 말 — UserPromptSubmit 안내용(차단 아님).
# 명사 목록에 `필드·타입·값 객체·리팩터…` 를 더한 이유: 2026-08-20 에 실측해 보니
# "port 필드부터 구현해줘"·"evidence 를 sealed 타입으로 구현해줘" 가 둘 다 안 걸렸다.
FEATURE_REQUEST_RE = re.compile(
    r"(기능|api|엔드포인트|도메인|배치|잡|화면|페이지|모델|스키마"
    r"|필드|타입|값\s?객체|리팩터|리팩토링|클래스|테이블|컬럼|이벤트|수집기)"
    r"[^.]{0,40}?"
    r"(구현|추가|만들어|개발|붙여|바꿔|바꾸|옮겨|고쳐|노출)"
)


def run(args, cwd):
    try:
        out = subprocess.run(
            args, cwd=cwd, capture_output=True, text=True, timeout=15,
        )
        return out.returncode, out.stdout.strip(), out.stderr.strip()
    except Exception:
        return 1, "", ""


def repo_root(cwd):
    code, out, _ = run(["git", "rev-parse", "--show-toplevel"], cwd)
    return out if code == 0 and out else None


def changed_files(command, root):
    """커밋이면 스테이지된 것, PR 이면 기본 브랜치와의 차이."""
    if COMMIT_RE.search(command):
        code, out, _ = run(["git", "diff", "--cached", "--name-only"], root)
        return out.splitlines() if code == 0 else []

    for base in ("origin/main", "origin/master", "main", "master"):
        code, merge_base, _ = run(["git", "merge-base", base, "HEAD"], root)
        if code == 0 and merge_base:
            code, out, _ = run(["git", "diff", "--name-only", f"{merge_base}..HEAD"], root)
            if code == 0:
                return out.splitlines()
    return []


def classify(files):
    """프로덕션과 테스트를 가른다 — **두 쪽의 확장자 목록이 다르다**(위 TEST_EXT 주석 참고)."""
    prod = [f for f in files if f.endswith(SOURCE_EXT) and not TEST_HINT.search(f)]
    tests = [f for f in files if f.endswith(TEST_EXT) and TEST_HINT.search(f)]
    return prod, tests


# ⭐ JS/TS 러너 부재 예외 (2026-08-27 프론트 실측):
#   프론트 스택(vite/tsc/oxlint 뿐, vitest 없음)의 .tsx 3파일 변경이 Tier A 로 막혔는데,
#   러너가 없는 스택에는 「테스트를 같이 올린다」의 정규 통과 경로 자체가 없다.
#   그래서 **변경 프로덕션이 전부 .ts/.tsx 이고, 소속 package.json 에 러너 의존성도
#   test 스크립트도 없을 때만** 테스트 동반 요구를 면제한다(검증은 파이프라인 7단계
#   실기동이 대신한다 — 준수 라인에 드러난다).
#   ⛔ 감지 기반이라 예외는 스스로 닫힌다 — vitest 를 넣는 순간 다시 무장된다.
#   ⛔ .kt 등 다른 확장자가 하나라도 섞이면 예외 없음(그쪽은 러너가 항상 있다).
#   ⛔ package.json 을 못 찾거나 못 읽으면 러너 있음 취급(보수 — 가드 유지).
JS_TEST_RUNNER_DEPS = ("vitest", "jest", "@playwright/test", "mocha", "ava")


def nearest_package_json(path, root):
    """파일 위치에서 repo 루트까지 올라가며 가장 가까운 package.json 을 찾는다."""
    root_abs = os.path.abspath(root)
    d = os.path.dirname(os.path.join(root_abs, path))
    while os.path.abspath(d).startswith(root_abs):
        pkg = os.path.join(d, "package.json")
        if os.path.isfile(pkg):
            return pkg
        if os.path.abspath(d) == root_abs:
            break
        d = os.path.dirname(d)
    return None


def package_has_test_runner(pkg_path):
    try:
        with open(pkg_path) as f:
            pkg = json.load(f)
    except Exception:
        return True  # 못 읽으면 러너 있음 취급 — 가드가 풀리는 쪽으로 틀리지 않는다
    deps = {}
    for key in ("dependencies", "devDependencies"):
        deps.update(pkg.get(key) or {})
    if any(runner in deps for runner in JS_TEST_RUNNER_DEPS):
        return True
    return "test" in (pkg.get("scripts") or {})


def all_prod_in_runnerless_js_package(prod, root):
    """변경 프로덕션이 전부 .ts/.tsx 이고, 전부 러너 없는 package.json 소속인가."""
    if not prod or not all(f.endswith((".ts", ".tsx")) for f in prod):
        return False
    for f in prod:
        pkg = nearest_package_json(f, root)
        if pkg is None or package_has_test_runner(pkg):
            return False
    return True


def is_new_feature_file(path, root, command):
    """추적되지 않던 파일이 기능 디렉토리에 생겼나."""
    if not any(d in "/" + path for d in FEATURE_DIRS):
        return False
    if COMMIT_RE.search(command):
        code, out, _ = run(["git", "diff", "--cached", "--diff-filter=A", "--name-only"], root)
        return code == 0 and path in out.splitlines()
    return True  # PR 시점엔 base 대비 신규 여부를 diff 로 이미 걸렀다


def convention_violations(root, files):
    """프로젝트가 소유한 검사. 스크립트가 없으면 검사 없음(빈 목록)."""
    script = os.path.join(root, ".claude", "convention-check.sh")
    if not os.path.isfile(script):
        return []
    code, out, err = run(["bash", script] + files, root)
    if code == 0:
        return []
    return [line for line in (out or err).splitlines() if line.strip()]


def deny(reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))
    sys.exit(0)


def handle_pre_tool_use(payload):
    command = (payload.get("tool_input") or {}).get("command", "")
    if not (COMMIT_RE.search(command) or PR_RE.search(command)):
        sys.exit(0)

    cwd = payload.get("cwd") or os.getcwd()
    root = repo_root(cwd)
    if not root:
        sys.exit(0)

    files = changed_files(command, root)
    if not files:
        sys.exit(0)

    prod, tests = classify(files)
    if not prod:
        sys.exit(0)  # 문서·테스트만 바뀐 변경은 그냥 통과

    problems = convention_violations(root, files)

    tier_a = (
        len(prod) >= TIER_A_FILE_THRESHOLD
        or any(is_new_feature_file(f, root, command) for f in prod)
    )
    if tier_a and not tests and not all_prod_in_runnerless_js_package(prod, root):
        problems.append(
            f"테스트 없이 프로덕션 코드 {len(prod)}개가 바뀌었다. "
            "기능 규모 변경은 테스트를 같이 올려야 한다(RED 를 먼저 본 흔적)."
        )

    if not problems:
        sys.exit(0)

    tier = "Tier A(기능)" if tier_a else "Tier B(소규모)"
    lines = "\n".join(f"  · {p}" for p in problems)
    deny(
        f"[tdd-pipeline-guard] {tier} — 아래를 먼저 해결하라.\n{lines}\n\n"
        f"기능 개발이면 `{command_call('tdd-pipeline', payload.get('runtime'))}` 로 진행하라"
        "(스켈레톤 → RED → GREEN → **리뷰** → 검증). "
        "이 검사는 '커맨드를 호출했나'가 아니라 '결과가 규칙을 지키나'를 본다."
    )


def handle_user_prompt_submit(payload):
    prompt = unquoted_text(payload.get("prompt")).lower()
    named = pipeline_named(prompt)
    requested = FEATURE_REQUEST_RE.search(prompt) and re.search(
        r"(?:해|만들어|붙여|바꿔|옮겨|고쳐)(?:줘|주세요|봐|요)*[\s.!~]*$", prompt)
    if not (named or requested) or (not named and re.search(r'[?？]', prompt)):
        sys.exit(0)

    call = command_call('tdd-pipeline', payload.get('runtime'))
    invocation = f'`{call}` 스킬을 읽고 실행' if payload.get('runtime') == 'codex' else '`Skill(tdd-pipeline)` 을 호출'

    if named:
        head = (
            "⛔ [tdd-pipeline-guard] 사용자가 **파이프라인을 직접 지목**했다. "
            f"이건 기본값이 아니라 **지시**다 — {invocation}하라. "
            "`Skill(tdd)` 로드는 커맨드 호출이 아니다."
        )
    else:
        head = (
            "⚠️ [tdd-pipeline-guard] 기능 개발 요청으로 보인다. "
            f"파이프라인 모양을 손으로 흉내 내지 말고 **{invocation}**하라."
        )

    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": (
                head + " "
                "(스켈레톤 → 테스트 선작성/RED → 구현/GREEN → **code-reviewer 리뷰** → 검증 → 문서 → PR). "
                "빈 단계는 커맨드 안에서 '해당 없음'으로 처리한다 — 커맨드를 벗어날 이유가 아니다. "
                f"⛔ 완료 보고와 MR 본문 **양쪽**에 `파이프라인: 준수 ({call})` / "
                "`파이프라인: 부분 수동 — N단계 … (사유: …)` 한 줄을 반드시 넣어라."
            ),
        }
    }))
    sys.exit(0)


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)  # fail-open

    try:
        event = payload.get("hook_event_name") or payload.get("hookEventName")
        if event == "UserPromptSubmit" or ("prompt" in payload and "tool_input" not in payload):
            handle_user_prompt_submit(payload)
        else:
            handle_pre_tool_use(payload)
    except Exception:
        sys.exit(0)  # fail-open — 가드 오류가 작업을 막지 않는다


if __name__ == "__main__":
    main()
