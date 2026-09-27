#!/usr/bin/env python3
"""context-budget-guard — Claude의 인계 상한과 Codex의 사용량 안내.

Codex(2026-09-21 사용자 확정): 브리지가 runtime=codex를 전달한다. 실제 창 크기로 사용량만
  안내하며 30%/50% 인계 규칙과 Stop 차단은 적용하지 않는다. 내장 자동 압축 설정은 건드리지 않는다.
아래 상한·인계 절차는 Claude 전용이다.

왜 (2026-09-06 사용자): "컨텍스트가 30% 이상 차면 더이상 작업을 하는 것을 좋아하지 않아. 물론 중간에
  멈출 수 없는 작업이면 어쩔 수 없지만 되도록이면 새 세션에서 작업을 이어할 수 있도록 하고 싶어."
  Claude Code 에 'N% 에서 멈춰라' 설정은 없다 — 내장은 끝 무렵(≈95%) 자동 압축뿐이고 그건 반대 방향이다.
  CLAUDE.md 에 넣지 않는 이유: 이 메시지가 규칙 자체라 넘었을 때만 실린다 — 평소엔 0토큰.

분모는 **상태줄에 보이는 그 숫자**다 (context_window.used_percentage).
  훅 stdin 엔 그 값이 안 오므로 statusline-command.sh 가 ~/.claude/ctx/<session_id>.json 에 창 크기를
  써 두고 여기서 읽는다. 화면의 [ctx:NN%] 와 훅의 판정이 같은 분모여야 사용자가 예측할 수 있다.
  분자는 트랜스크립트 마지막 assistant usage(input+cache_read+cache_creation)로 잰다 — 상태줄의
  total_input_tokens 와 같은 값이고(2026-09-06 실측 234,929 = 234,929), 턴 도중에도 갱신된다.
  서브에이전트는 자기 트랜스크립트가 작으므로 저절로 조용하다 — 부모 % 를 물려받지 않는다.

⚠ 의미 정정 (2026-09-06 저녁, 사용자): "30% 만 되면 하던 작업을 칼같이 끊는다 — **진행 중인 작업은 마무리하고,
  새 작업을 시작할 때에만** 30% 넘으면 새 세션으로 인계하도록 해."
  → 30% 는 **소프트 상한**: 진행 중인 작업은 끝까지 한다. 새 작업(다른 목표·다른 프로젝트·새 파이프라인)만
    착수하지 말고 인계한다. 이 판단은 모델이 한다 — "같은 작업의 연속인가"를 스크립트가 가를 방법이 없다.
  → 그래서 Stop 되돌림은 소프트 상한에서 **하지 않는다.** 대신 **하드 상한(기본 50%)** 을 따로 두고 거기서만
    지금처럼 되돌린다 — 진행 중 작업이라도 그쯤이면 자동 압축(≈95%) 전에 인계해야 한다.
    (첫 구현은 30% 에서 Stop 을 막아 이력서 수정 도중에 인계를 강제했다 — 사용자 지적으로 정정.)

세 지점:
  UserPromptSubmit — ≥소프트 상한이면 매 프롬프트마다: **진행 중 작업의 연속이면 계속, 새 작업이면 인계.**
                     사용자가 "이 세션에서 계속" 이라 명시하면 조용히 통과(사용자 지시가 우선).
  PreToolUse       — 턴 도중 처음 넘는 순간 **1회만**: 진행 중 작업은 끝까지, 끝난 뒤 새 작업만 금지.
                     마커 ~/.claude/ctx/<session_id>.notified — UserPromptSubmit 발화도 마커를 찍고,
                     상한 아래로 내려오면(압축 등) 마커를 지워 다시 넘을 때 또 알린다.
  Stop             — **≥하드 상한**에서만: 작업 도구를 쓴 턴을 인계 프롬프트(복사 구분선) 없이 끝내려 하면
                     되돌린다(block). 질문만 답한 턴은 안 막는다. 턴당 최대 2회(무한 루프 방지).
                     소프트~하드 사이에서는 되돌리지 않는다 — 여기가 "진행 중 작업을 마무리하는" 구간이다.

위 둘은 권고다 — "중간에 멈출 수 없는 작업"을 가르는 건 스크립트가 못 한다. 도구를 deny 하면
  커밋 직전에 끊긴다. 판단 재료만 주고 멈추는 건 모델이 한다. (2026-09-06 결정)

상한: 소프트 CLAUDE_CTX_BUDGET_PCT (기본 30, 상태줄 빨간색 기준과 동일) · 하드 CLAUDE_CTX_BUDGET_HARD_PCT (기본 50).
  ⛔ 검증하려고 settings.json 의 env 블록으로 낮추지 마라 — 살아 있는 모든 세션에 즉시 주입되고 원복해도 안 빠진다
     (2026-09-06 실측: 다른 세션이 1 로 낮춘 값이 이 세션에 남아 20% 에서 계속 발화). 테스트 스크립트를 쓰거나
     `CLAUDE_CTX_BUDGET_PCT=1 python3 …` 처럼 그 명령 한 줄에만 붙인다.
실패는 항상 fail-open.
테스트: bash ~/.claude/hooks/test/context-budget-guard-test.sh (Stop 케이스 포함)
"""
import json
import os
import re
import sys
import time

THRESHOLD = float(os.environ.get("CLAUDE_CTX_BUDGET_PCT", "30"))          # 소프트: 새 작업만 인계
HARD = float(os.environ.get("CLAUDE_CTX_BUDGET_HARD_PCT", "50"))          # 하드: 진행 중 작업도 인계 (Stop 되돌림)
HOME = os.path.expanduser("~")
CTX_DIR = os.path.join(HOME, ".claude", "ctx")
OVERRIDE = re.compile(r"이\s*세션에서\s*(계속|이어|진행)|계속\s*여기서|여기서\s*계속")
WORK_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "Agent", "Skill", "Workflow"}
HANDOFF_MARKS = ("여기부터 복사", "COPY FROM HERE", "▼▼▼")   # session-handoff 스킬의 복사 구분선
MAX_STOP_BLOCKS = 2


def scan_turn(path):
    """마지막 사용자 발화 이후를 훑어 (작업 도구 썼나, 인계 구분선 냈나, 발화 원문)을 돌려준다.
    진짜 발화 = type=user 이면서 content 가 문자열이거나, 리스트여도 tool_result 블록이 없는 줄.
    ⚠ promptId 로 가르면 안 된다 — tool_result 줄에도 promptId 가 붙는다(2026-09-06 실측 70/87).
      그러면 턴 시작이 마지막 tool_result 로 잡혀 Stop 시점엔 tool_use 가 하나도 안 보여 영원히 안 막힌다."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    rows = []
    for line in raw.split(b"\n"):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    start, prompt = None, ""
    for i, o in enumerate(rows):
        if o.get("type") != "user":
            continue
        c = (o.get("message") or {}).get("content")
        if isinstance(c, str):
            start, prompt = i, c
        elif isinstance(c, list) and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            start = i
            prompt = " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    if start is None:
        return None
    worked = handed = False
    for o in rows[start + 1:]:
        if o.get("type") != "assistant":
            continue
        for b in ((o.get("message") or {}).get("content") or []):
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and b.get("name") in WORK_TOOLS:
                worked = True
            if b.get("type") == "text" and any(m in (b.get("text") or "") for m in HANDOFF_MARKS):
                handed = True
    return worked, handed, prompt


def tail_usage(path, tail_bytes=256 * 1024):
    """트랜스크립트 꼬리에서 마지막 assistant usage 합 = 현재 컨텍스트 토큰."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - tail_bytes))
            data = f.read()
    except OSError:
        return None
    for line in reversed(data.split(b"\n")):
        if b'"usage"' not in line:
            continue
        try:
            o = json.loads(line)
        except Exception:
            continue                      # seek 경계에 잘린 줄 등 — 건너뛴다
        if o.get("type") != "assistant":
            continue
        u = (o.get("message") or {}).get("usage") or {}
        tot = (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
               + u.get("cache_creation_input_tokens", 0))
        if tot > 0:
            return tot
    return None


def window_size(session_id):
    """분모 — 상태줄이 써 둔 창 크기. 없으면 settings.json 의 모델명으로 근사."""
    try:
        with open(os.path.join(CTX_DIR, f"{session_id}.json"), encoding="utf-8") as f:
            w = int(json.load(f).get("context_window_size") or 0)
            if w > 0:
                return w, "statusline"
    except Exception:
        pass
    try:
        with open(os.path.join(HOME, ".claude", "settings.json"), encoding="utf-8") as f:
            model = json.load(f).get("model", "") or ""
    except Exception:
        model = ""
    return (1_000_000 if "[1m]" in model else 200_000), "settings"


def measure(session_id, transcript):
    used = tail_usage(transcript) if transcript else None
    if used is None:
        try:                              # 트랜스크립트를 못 읽으면 상태줄 값으로
            with open(os.path.join(CTX_DIR, f"{session_id}.json"), encoding="utf-8") as f:
                used = int(json.load(f).get("total_input_tokens") or 0)
        except Exception:
            return None
    if not used:
        return None
    win, _ = window_size(session_id)
    return used / win * 100.0, used, win


def codex_usage(event, session_id):
    """Codex 실측값만 안내한다. Claude 모델 설정으로 분모를 추정하지 않는다."""
    if event not in ('UserPromptSubmit', 'PreToolUse'):
        return
    marker = os.path.join(CTX_DIR, f'{session_id}.codex-notified')
    if event == 'PreToolUse' and os.path.exists(marker):
        return
    try:
        with open(os.path.join(CTX_DIR, f'{session_id}.json'), encoding='utf-8') as stream:
            usage = json.load(stream)
        used = int(usage.get('total_input_tokens') or 0)
        win = int(usage.get('context_window_size') or 0)
    except (OSError, ValueError, TypeError):
        return
    if used <= 0 or win <= 0:
        return
    print(json.dumps({'hookSpecificOutput': {
        'hookEventName': event,
        'additionalContext': f'[context-usage] Codex 컨텍스트 {used / win * 100:.0f}% ({used:,}/{win:,} 토큰).',
    }}, ensure_ascii=False))
    try:
        with open(marker, 'w') as stream:
            stream.write(str(used))
    except OSError:
        pass


def emit(event, pct, used, win, msg):
    head = f"⚠️ [context-budget] 컨텍스트 {pct:.0f}% ({used:,}/{win:,} 토큰) — 사용자 상한 {THRESHOLD:.0f}% 를 넘었다. "
    print(json.dumps({
        "hookSpecificOutput": {"hookEventName": event, "additionalContext": head + msg}
    }, ensure_ascii=False))


MSG_PROMPT = (
    f"규칙: **{THRESHOLD:.0f}% 를 넘으면 새 작업은 새 세션에서 한다. 진행 중인 작업은 여기서 마무리한다.** 이번 턴은 — "
    "① 지금까지 하던 작업의 연속(같은 목표·같은 파일·검토 반영·후속 수정)이면 **그대로 계속한다.** "
    "② 새 작업(다른 목표·다른 프로젝트·새 파이프라인)이면 착수하지 말고 `Skill(session-handoff)` 로 인계 프롬프트를 만들어 주고 멈춘다. "
    "③ 질문이면 답만 한다. "
    f"하던 작업이 끝나면 완료 보고에 컨텍스트 % 와 '다음 작업은 새 세션 권장' 한 줄을 적는다. 하드 상한 {HARD:.0f}% 부터는 진행 중 작업도 인계한다. "
    "예외: 사용자가 이 메시지에서 '이 세션에서 계속'이라고 명시하면 그 지시가 우선한다. 새 세션용 시작 프롬프트를 채팅에 낼 때는 **구간(30%·50%)과 무관하게** `Skill(session-handoff)` 형식(▼▼▼ 복사 구분선)으로 낸다 — format-guard 가 검사한다."
)
MSG_STOP = (
    "⛔ [context-budget] 컨텍스트 {pct:.0f}% ({used:,}/{win:,} 토큰) — **하드 상한 {thr:.0f}%** 를 넘은 상태에서 "
    "작업 도구를 쓴 턴을 인계 없이 끝내려 했다. 끝내기 전에 `Skill(session-handoff)` 로 새 세션용 시작 프롬프트"
    "(▼▼▼ 복사 구분선 포함)를 만들어 출력하라. 진행 중 단위가 커밋 가능 상태가 아니면 그것까지만 마무리하고 인계한다. "
    "이 되돌림은 턴당 최대 {max}회다."
)
MSG_TOOL = (
    "턴 도중에 소프트 상한을 넘었다. **진행 중인 작업은 끝까지 한다** — 끊지 않는다. 끝난 뒤 새 작업을 시작하지 말고, "
    f"완료 보고에 컨텍스트 % 와 '다음 작업은 새 세션 권장' 한 줄을 적는다. 하드 상한 {HARD:.0f}% 부터는 진행 중 작업도 인계한다. 새 세션용 시작 프롬프트를 채팅에 낼 때는 **구간(30%·50%)과 무관하게** `Skill(session-handoff)` 형식(▼▼▼ 복사 구분선)으로 낸다 — format-guard 가 검사한다."
)


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    event = data.get("hook_event_name") or ""
    transcript = data.get("transcript_path") or ""
    session_id = data.get("session_id") or os.path.splitext(os.path.basename(transcript))[0]
    if not session_id:
        return
    if data.get('runtime') == 'codex':
        codex_usage(event, session_id)
        return
    m = measure(session_id, transcript)
    if m is None:
        return
    pct, used, win = m
    marker = os.path.join(CTX_DIR, f"{session_id}.notified")
    counter = os.path.join(CTX_DIR, f"{session_id}.stopblocks")   # 이번 턴에 Stop 을 되돌린 횟수

    if event == "UserPromptSubmit":       # 새 턴 — 되돌림 횟수는 턴 단위다
        try:
            os.remove(counter)
        except OSError:
            pass

    if pct < THRESHOLD:
        for f in (marker, counter):       # 아래로 내려왔다 — 다시 넘으면 또 알린다
            try:
                os.remove(f)
            except OSError:
                pass
        return

    if event == "UserPromptSubmit":
        if OVERRIDE.search(data.get("prompt") or ""):
            return                        # 사용자가 이 세션에서 계속하라고 했다
        emit(event, pct, used, win, MSG_PROMPT)
    elif event == "PreToolUse":
        if os.path.exists(marker):
            return                        # 이 세션에서 이미 알렸다
        emit(event, pct, used, win, MSG_TOOL)
    elif event == "Stop":
        if pct < HARD:
            return                        # 소프트~하드 사이: 진행 중 작업을 마무리하는 구간 — 되돌리지 않는다
        scan = scan_turn(transcript)
        if scan is None:
            return
        worked, handed, prompt = scan
        if any(mk in (data.get("last_assistant_message") or "") for mk in HANDOFF_MARKS):
            handed = True
        if not worked or handed or OVERRIDE.search(prompt):
            return
        try:
            n = int(open(counter).read().strip() or 0)
        except Exception:
            n = 0
        if n >= MAX_STOP_BLOCKS:
            return                        # 무한 루프 방지 — 두 번 되돌렸으면 놓아준다
        try:
            os.makedirs(CTX_DIR, exist_ok=True)
            with open(counter, "w") as f:
                f.write(str(n + 1))
        except OSError:
            pass
        print(json.dumps({"decision": "block",
                          "reason": MSG_STOP.format(pct=pct, used=used, win=win, thr=HARD, max=MAX_STOP_BLOCKS)},
                         ensure_ascii=False))
        return
    else:
        return
    try:
        os.makedirs(CTX_DIR, exist_ok=True)
        with open(marker, "w") as f:
            f.write(f"{pct:.1f}\n")
    except OSError:
        pass


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass                              # fail-open
