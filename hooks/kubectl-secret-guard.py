#!/usr/bin/env python3
"""kubectl-secret-guard — k8s Secret 의 값(.data base64)을 터미널/기록으로 덤프하는 것을 막는다.

배경 (2026-09-11, 하루에 세 번째 같은 유출):
  서브에이전트가 Secret 을 만든 뒤 키 이름을 보려고 `kubectl get secret X -o custom-columns=…:.data | sed …` 를 쳤는데
  sed 마스킹이 빗나가 base64 값이 기록에 찍혔다. `-o json|yaml` 도 `.data` 를 통째로 싣는다.
  `infra-hosts-guard` 는 파일만 본다 — k8s Secret 출력은 다른 경로다.
  ⚠ **파이프가 있어도 안전하지 않다** — 그날 유출도 `| sed` 로 갔고 sed 가 터미널에 뱉었다.
  그래서 값 덤프는 **`$( )` 캡처나 파일 리다이렉트일 때만** 허용한다.

정책 (대상 = `kubectl … get … secret(s) …` 에 값을 뱉는 출력 형식):
  · 값을 뱉는 형식: `-o yaml|json`(항상 .data 포함), `-o jsonpath|go-template|custom-columns|template`(템플릿이 `data` 를 참조할 때).
  · 허용: 그 get-secret 이 `$( )` 안(값이 변수로만 감)이거나 `>`/`>>` 로 파일에 리다이렉트될 때.
  · 그 외(맨 출력·`| sed`·`| grep`·`| cat` 등)는 deny → describe(크기만) 또는 $( ) 캡처로 돌려보낸다.
  · `kubectl describe secret`, `-o name`, `-o jsonpath='{.metadata.name}'`(data 미참조)은 통과.
  · create/apply 등 값을 **쓰는** 동사는 대상 아님(그건 입력이지 출력이 아니다).

실패는 항상 fail-open.
"""
import json
import re
import sys

# kubectl(또는 별칭 k)로 secret 을 get 하는 호출. oc 도 같은 문법이라 포함.
GET_SECRET_RE = re.compile(
    r"\b(?:kubectl|oc|k)\b(?=[^|;&]*\bget\b)(?=[^|;&]*\bsecrets?\b)[^|;&]*", re.I
)
DUMP_FLAG_RE = re.compile(
    r"(?:-o\s*=?\s*|--output[=\s]+)[\"']?(yaml|json|jsonpath|jsonpath-as-json|go-template|go-template-file|custom-columns|custom-columns-file|template)\b",
    re.I,
)
DATA_REF_RE = re.compile(r"\.?\bdata\b", re.I)  # 템플릿/컬럼이 .data 를 참조하는가


def dumps_values(segment: str) -> bool:
    m = DUMP_FLAG_RE.search(segment)
    if not m:
        return False
    fmt = m.group(1).lower()
    if fmt in ("yaml", "json"):
        return True  # 전체 객체 → .data 항상 포함
    # jsonpath/go-template/custom-columns: 템플릿이 data 를 건드릴 때만 위험
    return bool(DATA_REF_RE.search(segment[m.end():] + " " + segment))


NONEXEC_RE = re.compile(r"^\s*(?:echo|printf|:|true|false|#|\w+\s*=\s*[\"'])", re.I)
SEP_RE = re.compile(r"\|\||&&|[|;&\n`]|\$\(")


def is_argument_not_command(cmd: str, start: int) -> bool:
    """매치 앞의 세그먼트 첫 단어가 echo/printf/: 이면 kubectl 은 실행이 아니라 인자다."""
    seg_start = 0
    for m in SEP_RE.finditer(cmd[:start]):
        seg_start = m.end()
    return bool(NONEXEC_RE.match(cmd[seg_start:start]))


def is_captured(cmd: str, start: int) -> bool:
    """start 위치가 열려 있는 `$(` … 안에 있는가 — 앞쪽의 $( 와 ) 균형으로 판정."""
    depth = 0
    i = 0
    while i < start:
        if cmd.startswith("$(", i):
            depth += 1
            i += 2
            continue
        if cmd[i] == ")" and depth > 0:
            depth -= 1
        i += 1
    return depth > 0


def is_file_redirected(cmd: str, seg_start: int) -> bool:
    """그 get-secret 세그먼트 뒤(다음 연산자 전)에 `>`/`>>` 파일 리다이렉트가 있는가."""
    rest = re.split(r"[|;]|&&|\|\|", cmd[seg_start:])[0]
    return bool(re.search(r">>?\s*[^\s|;&>]+", rest))


HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def strip_heredoc_bodies(cmd: str) -> str:
    """heredoc 본문을 빈 줄로 치운다 — 커밋 메시지·echo 산문에 든 예시 kubectl 명령을
    실행으로 오인하지 않게. (셸로 먹이는 heredoc 은 드물어 fail-open 으로 감수.)"""
    lines = cmd.split("\n")
    out, i = [], 0
    while i < len(lines):
        out.append(lines[i])
        m = HEREDOC_RE.search(lines[i])
        if m:
            i += 1
            while i < len(lines) and lines[i].strip() != m.group(2):
                out.append("")  # 본문 제거
                i += 1
            if i < len(lines):
                out.append(lines[i])  # 종료 구분자
        i += 1
    return "\n".join(out)


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    if data.get("tool_name") != "Bash":
        return
    cmd = strip_heredoc_bodies(str((data.get("tool_input") or {}).get("command", "")))
    if "secret" not in cmd.lower():
        return

    for m in GET_SECRET_RE.finditer(cmd):
        seg = m.group(0)
        if not dumps_values(seg):
            continue
        if is_argument_not_command(cmd, m.start()):
            continue
        if is_captured(cmd, m.start()) or is_file_redirected(cmd, m.start()):
            continue
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    "[kubectl-secret-guard] k8s Secret 값(.data base64)을 터미널/기록으로 덤프한다 "
                    "(파이프 마스킹은 빗나간다 — 09-11 실제 유출). 키 이름만 볼 땐 `kubectl describe secret <이름>`, "
                    "값이 필요하면 `VAR=$(kubectl get secret <이름> -o jsonpath='{.data.<키>}' | base64 -d)` 로 변수에 받거나 "
                    "`-o yaml > 파일` 로 파일에 쓴다. 값을 대화 기록에 싣지 않는다."
                ),
            }
        }, ensure_ascii=False))
        sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)  # fail-open
