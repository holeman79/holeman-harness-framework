#!/usr/bin/env python3
"""skill-size-guard — `skills/*/SKILL.md` 유효 본문이 300줄을 넘지 못하게 하는 하네스 강제 (250줄부터 경고).

배경 (2026-09-11):
  code-impl SKILL.md 가 이틀 새 280 → 323줄로 자랐다 — 늘어난 43줄이 전부 §15 의 사고 서술이었고, 그 사이
  「이미 있는 규칙을 안 보는」 사고가 났다. Anthropic 스킬 권고는 「500줄 이내」이나 code-impl 처럼 **매 코드 턴에 실리는**
  스킬은 그보다 낮게 — 300(차단)/250(경고)은 09-11 사용자 승인값. 규칙 문장만 본문에 두고 사고·수치·인용은
  `references/` 로 보내라는 것이 이 훅이 강제하는 형태다.

무엇을 재나:
  · 측정은 `claude-md-size-guard.py` 와 **같은 함수**(`measure`)를 import 해 쓴다 — 블록 HTML 주석 제외, 코드 펜스 안은 본문.
  · **판정은 줄 수만 한다.** 바이트·최장 줄은 `--check` 출력에 보여만 준다 (claude-md-size-guard 와 같은 규율).

어디서 부르나:
  · settings.json PostToolUse(Edit|Write|MultiEdit) — `file_path` 가 `**/skills/<이름>/SKILL.md` 일 때만 잰다.
    300 초과면 decision=block 으로 같은 턴에서 줄이게 하고, 250 초과면 additionalContext 로 경고만 준다.
  · `--check <경로…>` — 사람이 직접 잰다. 하나라도 한도 초과면 exit 1.

실패는 항상 fail-open. 기존 훅들과 같은 규율이다.
"""
import importlib.util
import json
import os
import sys

MAX_LINES = 300
WARN_LINES = 250
EDIT_TOOLS = {"Edit", "Write", "MultiEdit"}

HERE = os.path.dirname(os.path.realpath(__file__))

BLOCK_REASON = (
    "[skill-size-guard] {label} 이 한도를 넘었다 — 유효 본문 {lines}줄 "
    "(한도 {max_lines}줄, HTML 주석 제외; 참고로 {kb:.1f}KB).\n"
    "지금 이 턴에서 줄여라. 넘긴 채로 두지 않는다:\n"
    "  ① 사고 서술·수치·사용자 인용·긴 코드 예시는 같은 스킬의 `references/` 로 — 본문엔 규칙 문장과 한 줄 포인터만.\n"
    "  ② 다른 주제의 절이 섞여 있으면 별 스킬로 분리하고 에이전트 Required Skills 에 배선한다.\n"
    "  ③ 같은 말을 두 절에서 하고 있으면 하나로 합친다.\n"
    "한도 300/250 은 매 코드 턴에 실리는 스킬 기준(2026-09-11 승인). 절 번호는 다른 문서가 인용하므로 당기지 않는다."
)

WARN_CONTEXT = (
    "[skill-size-guard] {label} 이 {warn_lines}줄을 넘었다 — 유효 본문 {lines}줄 "
    "(한도 {max_lines}줄; 참고로 {kb:.1f}KB). 더 보태기 전에 사고 서술·예시를 `references/` 로 옮겨 자리를 만들어라."
)


def _load_measure():
    """claude-md-size-guard.py 의 measure/effective_text 를 그대로 쓴다 — 측정 정본은 한 곳."""
    path = os.path.join(HERE, "claude-md-size-guard.py")
    spec = importlib.util.spec_from_file_location("claude_md_size_guard", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.measure, mod.effective_text


def is_skill_md(file_path: str) -> bool:
    """`<...>/skills/<이름>/SKILL.md` 인가 — 심링크(~/.claude/skills) 를 거쳐도 realpath 로 같은 판정."""
    if not file_path:
        return False
    for p in {os.path.expanduser(file_path), os.path.realpath(os.path.expanduser(file_path))}:
        if os.path.basename(p) != "SKILL.md":
            continue
        skill_dir = os.path.dirname(p)
        if os.path.basename(os.path.dirname(skill_dir)) == "skills":
            return True
    return False


def label_of(path: str) -> str:
    """보고용 이름 — `skills/<이름>/SKILL.md`."""
    parts = os.path.normpath(path).split(os.sep)
    return os.sep.join(parts[-3:]) if len(parts) >= 3 else path


def fmt(template: str, label: str, lines: int, nbytes: int) -> str:
    return template.format(label=label, lines=lines, kb=nbytes / 1024, max_lines=MAX_LINES, warn_lines=WARN_LINES)


def emit(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def run_check(paths) -> int:
    """`--check <경로…>` — 파일마다 잰 값을 찍고, 하나라도 한도 초과면 1."""
    measure, effective_text = _load_measure()
    rc = 0
    for arg in paths:
        path = os.path.realpath(os.path.expanduser(arg))
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        lines, nbytes = measure(raw)
        raw_lines = raw.count("\n") + (1 if raw and not raw.endswith("\n") else 0)
        status = "OVER" if lines > MAX_LINES else ("NEAR" if lines > WARN_LINES else "OK")
        body = [l for l in effective_text(raw).splitlines() if l.strip()]
        longest = max((len(l.encode("utf-8")) for l in body), default=0)
        print(
            f"{status:<4}  유효 {lines}줄 (한도 {MAX_LINES}줄·경고 {WARN_LINES}줄)  ·  참고 {nbytes / 1024:.1f}KB / "
            f"본문 {len(body)}줄 / 최장 줄 {longest}B  ·  파일 원문 {raw_lines}줄  {label_of(path)}"
        )
        if status == "OVER":
            rc = 1
    return rc


def run_hook() -> None:
    data = json.loads(sys.stdin.read())
    if data.get("hook_event_name") not in (None, "PostToolUse"):
        return
    if data.get("tool_name") not in EDIT_TOOLS:
        return
    file_path = (data.get("tool_input") or {}).get("file_path") or ""
    if not is_skill_md(file_path):
        return
    path = os.path.realpath(os.path.expanduser(file_path))
    measure, _ = _load_measure()
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    lines, nbytes = measure(raw)
    label = label_of(path)
    if lines > MAX_LINES:
        emit({"decision": "block", "reason": fmt(BLOCK_REASON, label, lines, nbytes)})
    elif lines > WARN_LINES:
        emit({
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": fmt(WARN_CONTEXT, label, lines, nbytes),
            }
        })


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--check":
        return run_check(sys.argv[2:])
    run_hook()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)  # fail-open
