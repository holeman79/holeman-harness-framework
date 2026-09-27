#!/usr/bin/env python3
"""claude-md-size-guard — 전역 CLAUDE.md 가 200줄을 넘지 못하게 하는 하네스 강제.

배경 (2026-09-03):
  전역 CLAUDE.md 가 234줄·30KB 까지 자랐다. Anthropic 공식 권고는
  "target under 200 lines per CLAUDE.md file. Longer files consume more context and reduce adherence."
  "200줄을 넘기지 말라"를 CLAUDE.md 안에 문장으로 적는 것은 자기 자신을 못 지킨다 —
  이미 234줄인 파일이 그 증거다. 그래서 기계로 잰다.

무엇을 재나:
  · 유효 본문 = 파일에서 **블록 HTML 주석**(`<!--` 로 시작하는 줄부터 `-->` 까지)을 뺀 것.
    Claude Code 는 블록 주석을 컨텍스트에 싣지 않으므로, 배경·경위는 주석으로 두면 파일엔 남고 컨텍스트엔 안 실린다.
  · 코드 펜스(``` / ~~~) 안의 주석은 본문으로 센다 (Claude Code 도 그렇게 한다).
  · 줄 안에 끼어든 인라인 주석은 **보수적으로 센다** — 실제 주입량보다 적게 재는 일은 없게.
  · **판정은 줄 수만 한다.** 바이트는 재서 같이 찍되 통과/차단을 가르지 않는다 (아래 배경 2026-09-08).

바이트를 판정에서 뺀 배경 (2026-09-08):
  도입 당시 "줄 수만 재면 한 줄을 길게 늘여 우회할 수 있다"며 20KB 한도를 같이 넣었다.
  그런데 근거로 삼은 Anthropic 권고 원문에는 바이트가 없다 — "target under 200 lines per CLAUDE.md file" 뿐이다.
  실제로 20KB 쪽이 먼저 차서(2026-09-08 실측: 179줄 / 20,381B — 줄 여유 21줄, 바이트 여유 99B)
  **규칙을 지워야 새 규칙을 넣을 수 있는** 상태가 됐다. 지운 규칙은 100% 누락이므로 한도의 목적(준수율)과 거꾸로다.
  사용자 지시: "Anthropic 권고 원문대로 진행해". 그래서 한도는 원문 그대로 200줄 하나.
  ⚠ 우회 우려("한 줄에 규칙 여럿을 이어 붙이면 줄 수는 안 는다")는 사라지지 않았다 —
     기계로 막는 대신 `--check` 출력에 바이트와 **가장 긴 줄**을 같이 찍어 눈에 보이게 둔다.

어디서 부르나:
  · settings.json PostToolUse(Edit|Write) — 전역 CLAUDE.md 를 고친 직후 한도를 넘으면 decision=block 으로
    같은 턴에서 줄이게 한다. 한도의 90% 를 넘으면 additionalContext 로 경고만 준다.
  · git-hooks/pre-commit — 스테이징된 CLAUDE.md 를 `--check -` 로 재서 커밋을 막는다 (Bash 로 고친 경우의 뒷문 봉쇄).
  · `--check [경로|-]` — 사람이 직접 잰다. 한도 초과면 exit 1.

실패는 항상 fail-open. 기존 훅들과 같은 규율이다.
"""
import json
import os
import re
import sys

MAX_LINES = 200
WARN_RATIO = 0.9

TARGET = os.path.realpath(
    os.path.expanduser(os.environ.get("CLAUDE_MD_SIZE_GUARD_TARGET", "~/.claude/CLAUDE.md"))
)
EDIT_TOOLS = {"Edit", "Write", "MultiEdit"}

FENCE_RE = re.compile(r"^\s*(```|~~~)")

BLOCK_REASON = (
    "[claude-md-size-guard] 전역 CLAUDE.md 가 한도를 넘었다 — 유효 본문 {lines}줄 "
    "(한도 {max_lines}줄, HTML 주석 제외; 참고로 {kb:.1f}KB).\n"
    "지금 이 턴에서 줄여라. 넘긴 채로 두지 않는다:\n"
    "  ① 배경·경위·인용문은 `<!-- … -->` 블록 주석(줄 첫머리에서 시작)으로 — 컨텍스트에 안 실리고 파일엔 남는다.\n"
    "  ② 여러 단계짜리 절차는 스킬/커맨드로 옮기고 여기엔 한 줄 포인터만 둔다.\n"
    "  ③ 같은 말을 두 절에서 하고 있으면 하나로 합친다.\n"
    "한도는 Anthropic 공식 권고(\"target under 200 lines per CLAUDE.md file\")다. "
    "`~/.claude/rules/` 로 쪼개는 것은 매 세션 똑같이 로드돼 컨텍스트가 그대로라 답이 아니다."
)

WARN_CONTEXT = (
    "[claude-md-size-guard] 전역 CLAUDE.md 가 한도의 90% 를 넘었다 — 유효 본문 {lines}줄 "
    "(한도 {max_lines}줄; 참고로 {kb:.1f}KB). 더 보태기 전에 배경을 주석화하거나 절차를 스킬·훅으로 옮겨 자리를 만들어라."
)


def effective_text(raw: str) -> str:
    """Claude Code 가 컨텍스트에 싣는 본문 — 블록 HTML 주석을 뺀 것. 코드 펜스 안은 보존."""
    out = []
    in_fence = False
    in_comment = False
    for line in raw.splitlines(keepends=True):
        if in_comment:
            if "-->" in line:
                in_comment = False
                tail = line.split("-->", 1)[1]
                if tail.strip():
                    out.append(tail)  # 닫는 마커 뒤에 본문이 이어지면 그 부분은 센다
            continue
        if FENCE_RE.match(line):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        if line.lstrip().startswith("<!--"):
            if "-->" in line:
                tail = line.split("-->", 1)[1]
                if tail.strip():
                    out.append(tail)
                continue
            in_comment = True
            continue
        out.append(line)
    return "".join(out)


def measure(raw: str):
    text = effective_text(raw)
    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    return lines, len(text.encode("utf-8"))


def over(lines: int, nbytes: int) -> bool:
    return lines > MAX_LINES


def near(lines: int, nbytes: int) -> bool:
    return lines > MAX_LINES * WARN_RATIO


def fmt(template: str, lines: int, nbytes: int) -> str:
    return template.format(lines=lines, kb=nbytes / 1024, max_lines=MAX_LINES)


def emit(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def run_check(arg: str) -> int:
    """`--check [경로|-]` — 잰 값을 찍고 한도 초과면 1."""
    if arg == "-":
        raw = sys.stdin.read()
        label = "<stdin>"
    else:
        path = os.path.realpath(os.path.expanduser(arg)) if arg else TARGET
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        label = path
    lines, nbytes = measure(raw)
    raw_lines = raw.count("\n") + (1 if raw and not raw.endswith("\n") else 0)
    status = "OVER" if over(lines, nbytes) else ("NEAR" if near(lines, nbytes) else "OK")
    # 바이트·최장 줄은 판정하지 않고 **보여만 준다** — 줄 수만 재면 한 줄에 규칙을 이어 붙여
    # 우회할 수 있다는 우려는 그대로라, 눈에 띄게 두는 것으로 대신한다.
    body = [l for l in effective_text(raw).splitlines() if l.strip()]
    longest = max((len(l.encode("utf-8")) for l in body), default=0)
    print(
        f"{status}  유효 {lines}줄 (한도 {MAX_LINES}줄)  ·  참고 {nbytes / 1024:.1f}KB / "
        f"본문 {len(body)}줄 / 최장 줄 {longest}B  ·  파일 원문 {raw_lines}줄 "
        f"{len(raw.encode('utf-8')) / 1024:.1f}KB  {label}"
    )
    return 1 if status == "OVER" else 0


def run_hook() -> None:
    data = json.loads(sys.stdin.read())
    if data.get("hook_event_name") not in (None, "PostToolUse"):
        return
    if data.get("tool_name") not in EDIT_TOOLS:
        return
    file_path = (data.get("tool_input") or {}).get("file_path") or ""
    if not file_path or os.path.realpath(os.path.expanduser(file_path)) != TARGET:
        return
    with open(TARGET, encoding="utf-8") as f:
        raw = f.read()
    lines, nbytes = measure(raw)
    if over(lines, nbytes):
        emit({"decision": "block", "reason": fmt(BLOCK_REASON, lines, nbytes)})
    elif near(lines, nbytes):
        emit({
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": fmt(WARN_CONTEXT, lines, nbytes),
            }
        })


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--check":
        return run_check(sys.argv[2] if len(sys.argv) >= 3 else "")
    run_hook()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)  # fail-open
