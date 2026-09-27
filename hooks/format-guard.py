#!/usr/bin/env python3
"""format-guard — 응답 형식(시작 띠·질문줄·결론·Action 표)이 빠진 채 턴을 닫는 것을 막는다.

왜 훅인가 (2026-09-08):
  사용자: "난 누락이 최대한 없는 방향으로 가고 싶은건데".
  형식 규칙은 CLAUDE.md 에 글로 적혀 있었지만, 글로 적은 규칙은 긴 턴에서 빠진다 —
  `capability-claim-guard` 배경에 이미 같은 문장이 있다: "글로 적은 규칙은 이미 있었는데도 반복돼서, 훅으로 강제한다."
  형식은 **기계가 100% 검사할 수 있는 부류**(띠가 있나 · 결론 섹션이 있나 · 표가 있나)라 훅이 정확히 맞는다.
  덤으로 "왜 그렇게 쓰나 · 예외는 뭔가"를 CLAUDE.md 에서 덜어내 걸렸을 때만 주입할 수 있다.

무엇을 검사하나 — 설명형·분석형 응답에 한해:
  ① 시작 띠 (`━` 줄 + `🔴 **요약**`)
  ② `## 결론` 바로 앞(또는 첫 줄)의 `> 📌 **질문**:` 한 줄   ← 2026-09-08 신설
  ③ `## 결론` 섹션
  ④ `## 다음 해야할 Action` 섹션 + 번호 칸이 있는 표
  ⑤ 끝 마커선 (`◆     끝     ◆`)
  ⑥ 한글 전용 — 영문 문장으로만 된 줄이 없을 것 (인용·코드·경로는 제외)

무엇을 통과시키나:
  · 짧은 응답(코드블록 제외 {MIN} 자 미만) — 한 줄 확인·상태 보고·도구 호출만 하는 턴
  · 같은 결함으로 이미 두 번 막았다 (교착 방지)

출력 규율 (2026-09-08):\n  1차 차단은 한 줄만 낸다 + `suppressOutput` — 사용자 화면을 먹지 않는다.\n  같은 결함으로 두 번째 막힐 때만 형식 전문을 편다(그때는 내가 못 알아들은 것이다).\n\n⚠ 이 훅은 **형식만** 본다. 내용이 좋은지·결론이 맞는지는 검사하지 않는다.
실패는 항상 fail-open. 기존 훅들과 같은 규율이다.
"""
import json
import os
import re
import sys
import tempfile

# 「설명형·분석형인가」를 두 갈래로 본다:
#   · 시작 띠를 이미 붙였다  → 스스로 설명형이라고 선언한 것이다. 나머지 형식도 전부 요구한다.
#   · 띠가 없다             → 이 길이를 넘을 때만 형식을 요구한다. 진행 보고·한 줄 확인을 잡지 않으려고 넉넉히 잡았다.
MIN_VISIBLE_CHARS = 1200
MAX_CONSECUTIVE_BLOCKS = 2

STATE_DIR = os.path.join(tempfile.gettempdir(), "claude-format-guard")

FENCE_RE = re.compile(r"^\s*(```|~~~)")
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")

BANNER_RE = re.compile(r"^\s*━{20,}\s*$", re.MULTILINE)
HEADLINE_RE = re.compile(r"^\s*🔴\s*\*\*.+\*\*\s*$", re.MULTILINE)
END_MARK_RE = re.compile(r"═{10,}◆\s{2,}끝\s{2,}◆═{10,}")
CONCLUSION_RE = re.compile(r"^##\s*결론\s*$", re.MULTILINE)
ACTION_RE = re.compile(r"^##\s*다음 해야할 Action\s*$", re.MULTILINE)
# ⚠ `**질문**` 뒤에 꼬리말을 붙여도(`**질문(정정)**`·`**질문 2**`) 통과시킨다 — 2026-09-13 실측:
# `> 📌 **질문(정정)**:` 로 쓴 긴 응답이 이 패턴에 안 맞아 턴이 되돌려졌고, 같은 본문이 두 번 출력돼
# 토큰을 그대로 두 배 썼다. 검사 목적은 「질문줄이 결론 앞에 있는가」이지 라벨의 글자 일치가 아니다.
QUESTION_RE = re.compile(r"^>\s*📌\s*\*\*질문[^*\n]*\*\*\s*:", re.MULTILINE)
# Action 표 헤더 — 맨 앞 칸이 번호(#)여야 "N번 진행해"로 지목할 수 있다.
ACTION_TABLE_RE = re.compile(r"^\|\s*#\s*\|[^\n]*누가[^\n]*\|[^\n]*\|", re.MULTILINE)

# 영문 문장으로만 된 줄. 기술 용어 한두 개가 아니라 **문장**일 때만 잡는다.
ENGLISH_LINE_RE = re.compile(r"^[^가-힣\n]*?\b([A-Za-z][A-Za-z'’-]*\s+){5,}[A-Za-z][A-Za-z'’.!?-]*\s*$")

TEMPLATE = """━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔴 **<질문/주제 요약>**
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

<본문>

> 📌 **질문**: <사용자가 이번 턴에 물은 것 — 1줄, 길면 2줄>

## 결론
<5줄 이내. 원인 하나(또는 판단 하나) + 그래서 뭘 해야 하는지. 표·중첩목록·코드블록 금지>

## 다음 해야할 Action
| # | 누가 | 할 일 | 왜 지금 |
|---|------|-------|---------|
| 1 | 사용자 / 나 | … | … |

═══════════════════════════════════════◆     끝     ◆═══════════════════════════════════════"""

HINTS = {
    "banner": "시작 띠 — `━` 40개 줄 + `🔴 **요약**` + `━` 줄",
    "endmark": "끝 마커선 — `═`(~39개) + `◆     끝     ◆` + `═`, 마커 양옆 공백 5칸(시작 띠와 모양이 다르다)",
    "question": "`## 결론` 바로 앞 `> 📌 **질문**: …` 한 줄 — 사용자가 스크롤을 올리지 않고도 무엇에 대한 결론인지 알게 하는 줄이다",
    "conclusion": "`## 결론` 섹션 — 5줄 이내, 답만. 근거·과정·대안은 본문에",
    "action": "`## 다음 해야할 Action` 섹션 — 없으면 '없음 — 이 건은 끝났다'라고 명시한다",
    "handoff_divider": "새 세션 시작 프롬프트는 ▼▼▼ 여기부터 복사 / ▲▲▲ 여기까지 복사 구분선 사이에 — `Skill(session-handoff)` 형식. 컨텍스트 구간(30%·50%)과 무관하게 언제나",
    "action_table": "Action 은 **개수와 무관하게 언제나 표**, 맨 앞 칸은 번호(`#`) — 사용자가 'N번 진행해'로 지목한다",
    "english": "한글 전용 — 영문 문장으로 된 줄이 있다. 코드·경로·에러 원문·인용은 예외지만 서술은 한국어로",
}

# 1차 차단은 **한 줄**이다 — 화면을 먹지 않는다(2026-09-08 사용자 지시: "응답 메세지에 안뜨게 해").
# 형식 전문은 CLAUDE.md 에 이미 있으므로 되풀이하지 않는다. 같은 결함으로 **또** 막혔을 때만 전문을 편다.
BLOCK_REASON_SHORT = "[format-guard] 형식 누락: {missing} — 채워서 다시 낸다."

BLOCK_REASON_FULL = (
    "[format-guard] 같은 형식이 또 빠졌다 — 빠진 것: {missing}\n"
    "{hints}\n"
    "지금 이 턴에서 빠진 부분을 채워 다시 낸다. 형식 전문:\n\n{template}\n\n"
    "⚠ 적용 대상은 설명형·분석형 응답이다. 한 줄 확인·상태 보고·도구 호출만 하는 턴은 이 훅이 잡지 않는다."
)


def emit(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def strip_fences(text: str):
    """코드 펜스 안을 걷어낸 줄들. 길이 판정과 영문 검사 양쪽에서 쓴다."""
    out, in_fence = [], False
    for line in text.splitlines():
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append(line)
    return out


def near_conclusion(text: str) -> bool:
    """질문줄이 `## 결론` 바로 앞(또는 바로 뒤 첫 줄)에 있는가."""
    m = CONCLUSION_RE.search(text)
    if not m:
        return bool(QUESTION_RE.search(text))
    lines = text[: m.start()].splitlines()[-4:] + text[m.end():].splitlines()[:2]
    return any(QUESTION_RE.match(l) for l in lines)


def english_only_line(lines) -> bool:
    for line in lines:
        stripped = INLINE_CODE_RE.sub(" ", line).strip()
        # 인용(원문 인용)·표·목록 기호·링크·머리말은 서술문이 아니다.
        if not stripped or stripped.startswith((">", "|", "#", "-", "*", "[", "!")):
            continue
        if "http" in stripped or "/" in stripped:
            continue
        if ENGLISH_LINE_RE.match(stripped):
            return True
    return False


def find_missing(message: str):
    missing = []
    if not BANNER_RE.search(message) or not HEADLINE_RE.search(message):
        missing.append("banner")
    if not END_MARK_RE.search(message):
        missing.append("endmark")
    if not CONCLUSION_RE.search(message):
        missing.append("conclusion")
    elif not near_conclusion(message):
        missing.append("question")
    if not ACTION_RE.search(message):
        missing.append("action")
    elif not ACTION_TABLE_RE.search(message):
        missing.append("action_table")
    if english_only_line(strip_fences(message)):
        missing.append("english")
    return missing


def consecutive_blocks(session_id: str, signature: str) -> int:
    os.makedirs(STATE_DIR, exist_ok=True)
    path = os.path.join(STATE_DIR, re.sub(r"[^\w.-]", "_", session_id or "unknown"))
    previous = {}
    try:
        with open(path, encoding="utf-8") as f:
            previous = json.load(f)
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    count = previous.get("count", 0) + 1 if previous.get("signature") == signature else 1
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"signature": signature, "count": count}, f)
    except OSError:
        pass
    return count



HANDOFF_MARKS = ("여기부터 복사", "COPY FROM HERE")
HANDOFF_PROMPT_RE = re.compile(r"HANDOFF[-_][^\s`]*\.md")


def handoff_prompt_without_divider(text: str) -> bool:
    """코드블록 안에 「HANDOFF-*.md 를 읽고」 꼴의 새 세션 시작 프롬프트가 있는데 복사 구분선이 없는가.
    구분선은 session-handoff 스킬에만 정의돼 있어, 스킬을 거치지 않는 인계(30~50% 구간 등)에서 빠졌다(2026-09-27)."""
    if any(m in text for m in HANDOFF_MARKS):
        return False
    block, in_fence = [], False
    for line in text.splitlines():
        if FENCE_RE.match(line):
            if in_fence:
                body = "\n".join(block)
                if HANDOFF_PROMPT_RE.search(body) and "읽" in body and len(body) >= 120:
                    return True
                block = []
            in_fence = not in_fence
            continue
        if in_fence:
            block.append(line)
    return False

def check(message: str):
    """형식이 필요한 응답인지 보고, 빠진 항목을 돌려준다. 필요 없으면 None."""
    if not message:
        return None
    if handoff_prompt_without_divider(message):
        return (find_missing(message) or []) + ["handoff_divider"]
    declared = bool(BANNER_RE.search(message) and HEADLINE_RE.search(message))
    visible = "\n".join(strip_fences(message)).strip()
    if not declared and len(visible) < MIN_VISIBLE_CHARS:
        return None
    return find_missing(message) or None


def main() -> None:
    data = json.loads(sys.stdin.read())
    message = data.get("last_assistant_message") or ""

    missing = check(message)
    if not missing:
        return

    signature = ",".join(missing)
    count = consecutive_blocks(data.get("session_id", ""), signature)
    if count > MAX_CONSECUTIVE_BLOCKS:
        return  # 가두지 않는다

    names = ", ".join(HINTS[k].split(" — ")[0] for k in missing)
    if count <= 1:
        reason = BLOCK_REASON_SHORT.format(missing=names)
    else:
        reason = BLOCK_REASON_FULL.format(
            missing=names,
            hints="\n".join(f"  · {HINTS[k]}" for k in missing),
            template=TEMPLATE,
        )

    # suppressOutput: 훅 출력이 사용자 화면(트랜스크립트)에 뜨지 않게 한다 — 지시는 나에게만 오면 된다.
    emit({"decision": "block", "reason": reason, "suppressOutput": True})


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(0)  # fail-open
