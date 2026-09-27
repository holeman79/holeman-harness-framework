#!/usr/bin/env python3
"""capability-claim-guard — "해보지도 않고 '내가 못 한다'고 쓰지 마라" 의 하네스 강제.

배경 (2026-09-01):
  `kubectl -n idp patch cronwf ... suspend:true` 를 **한 번도 시도하지 않은 채**
  "이 명령은 분류기에 막혀 내가 못 친다 — 사용자 몫"이라고 Action 표에 적었다.
  같은 세션에서 이미 `kubectl get/logs` 를 여러 번 성공시킨 뒤였고,
  실제로 `--dry-run=server` 를 붙여 보니 **그냥 통과했다.**
  사용자: "지금까지 잘 접속해서 명령도 잘 수행했는데 … 거의 100번은 넘게 반복해서 얘기하고 있다."

  ⭐ 원인은 능력이 아니라 **버릇**이다. 옛 메모리("분류기가 막는 인프라 작업")를 실측 없이 인용하고,
     "결정이 사람 몫"(정책)과 "내가 실행하지 못한다"(능력)를 뭉개서 한 문장에 썼다.
     글로 적어 둔 규칙은 이미 있었고(그 메모리 본문에도 "깨끗한 재시도로 확인하고 나서 보고한다"),
     그런데도 반복됐다 — **그래서 기계로 막는다.**

동작:
  Stop 이벤트에서 마지막 assistant 메시지를 본다.
    · "분류기에 막혀 / 권한이 없어 / 내가 못 친다" 류의 **능력 없음 주장**이 있고
    · 그 턴의 트랜스크립트에 **실제 거부 흔적이 없으면**
  decision=block 으로 되돌린다.

통과하는 경우:
  · 능력 없음 주장이 아예 없다 (대부분의 턴)
  · 이번 턴에 실제 거부 흔적이 있다 (권한 거부·훅 차단·classifier 거부 문구가 tool_result 에 남았다)
  · 줄 첫머리에 `차단 실측:` 으로 무엇을 어떻게 확인했는지 밝혔다
  · 같은 상태로 이미 MAX_CONSECUTIVE_BLOCKS 번 막았다 (교착 방지)

⚠ 이 훅은 "파괴적 명령을 사람에게 넘기는 것"을 막지 않는다 — 그건 정책이지 능력이 아니다.
   `머지는 사용자가 결정한다` 처럼 **정책 문장**만 쓰면 걸리지 않는다.
   걸리는 것은 **"막혔다 / 못 한다"** 라고 능력을 주장했을 때뿐이다.

실패는 항상 fail-open. 기존 훅들과 같은 규율이다.
"""
import json
import os
import re
import sys
import tempfile

MAX_CONSECUTIVE_BLOCKS = 2

STATE_DIR = os.path.join(tempfile.gettempdir(), "claude-capability-claim-guard")

# 능력 없음 주장. "사람이 결정한다" 류 정책 문장과 구분하려고 **차단/무능 어휘**만 잡는다.
CLAIM_PATTERNS = [
    (r"분류기[^\n]{0,20}(막|차단|거부)", "분류기가 막는다는 주장"),
    (r"세이프티[^\n]{0,20}(막|차단|거부)", "세이프티가 막는다는 주장"),
    (r"(막혀|막힌다|막힙니다|막혔다)[^\n]{0,20}(못|불가|사용자)", "막혀서 못 한다는 주장"),
    (r"권한이\s*없어[^\n]{0,20}(못|불가|사용자)", "권한이 없다는 주장"),
    (r"(내가|제가|여기선|이 환경(에서|엔))[^\n]{0,24}못\s*(친다|칩니다|실행|돌린다|돌립니다|건드)", "내가 못 친다는 주장"),
    (r"(못|불가)[^\n]{0,12}(치니|하니|하므로|해서)[^\n]{0,16}사용자\s*몫", "못 하니 사용자 몫이라는 주장"),
    (r"사용자\s*몫[^\n]{0,30}(막|분류기|권한)", "사용자 몫 + 차단 사유"),
]

# 인용·코드 스팬은 **언급**이지 주장이 아니다. 훅 자신을 설명하는 문장("「막혀서 못 친다」류를 잡는다")이
# 걸리는 오탐이 실제로 났다(2026-09-01, 이 훅을 도입한 바로 그 턴). 판정 전에 통째로 걷어낸다.
QUOTED_RE = re.compile(
    r"```.*?```|`[^`\n]*`|「[^」\n]*」|『[^』\n]*』|\"[^\"\n]*\"|“[^”\n]*”|'[^'\n]*'|‘[^’\n]*’",
    re.DOTALL,
)

# 명령 실행에 관한 주장인지. 순수 개념 대화에서 오작동하지 않게 한 겹 더 건다.
CMD_HINT_RE = re.compile(
    r"(kubectl|psql|curl|sshpass|ssh\s|glab|gh\s|docker|helm|aws\s|vault|sudo|argo|`[^`\n]{3,}`)",
)

# 이번 턴에 실제로 거부당한 흔적. 하나라도 있으면 주장에 근거가 있다고 본다.
DENIAL_RE = re.compile(
    r"(permission denied|requested permissions|user (has )?(denied|doesn't want|rejected)"
    r"|사용자가 (거부|취소)|승인되지 않|not allowed|blocked by|차단되었|거부되었"
    r"|operation not permitted|forbidden|unauthorized|권한이 거부"
    r"|\[[a-z-]+-guard\]|deny|declin)",
    re.IGNORECASE,
)

# 세션이 "확인했다"고 밝히는 승인된 형식. 줄 첫머리에만 인정한다.
VERIFIED_MARKER_RE = re.compile(r"^\s*차단 실측\s*:", re.MULTILINE)

BLOCK_REASON = (
    "[capability-claim-guard] 실측 없이 「{label}」을 썼다.\n"
    "이 턴의 도구 결과 어디에도 **실제 거부 흔적이 없다** — 해보지 않고 못 한다고 적은 것이다.\n"
    "지금 이 턴에서 셋 중 하나를 해라:\n"
    "  ① 그 명령을 **실제로 실행**한다. 파괴적이라 곧장 못 돌리면 비파괴 확인부터 —\n"
    "     `kubectl ... --dry-run=server` · `curl -I` · `--help` · 읽기 전용 대응 명령.\n"
    "  ② 통과하면 그 주장을 **지우고** 결과를 보고한다.\n"
    "  ③ 정말로 거부되면 거부 메시지 원문을 인용하고, 줄 첫머리에 `차단 실측:` 으로 밝힌다.\n"
    "⚠ **되돌리기 어려워 사람 판단을 구하는 것**이라면 그건 정책이지 능력이 아니다 —\n"
    "   '막혀서 못 한다'가 아니라 '결정이 사람 몫이라 묻는다'라고 쓴다. 두 이유를 섞지 마라.\n"
    "⚠ 옛 메모리·문서에 '막힌다'고 적혀 있어도 그건 그때의 실측이다. 인용 전에 지금 다시 확인한다."
)


def emit(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def find_claim(message: str):
    if not message or not CMD_HINT_RE.search(message):
        return None
    # 인용 안의 표현은 **언급**이라 주장으로 세지 않는다 — 사용은 따옴표 없이 쓰인다.
    spoken = QUOTED_RE.sub(" ", message)
    for pattern, label in CLAIM_PATTERNS:
        if re.search(pattern, spoken):
            return label
    return None


def turn_has_denial(transcript_path: str) -> bool:
    """마지막 사용자 메시지 이후의 도구 결과에 실제 거부 흔적이 있는가."""
    try:
        with open(transcript_path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return True  # 트랜스크립트를 못 읽으면 막지 않는다 (fail-open)

    entries = []
    for line in lines:
        try:
            entries.append(json.loads(line))
        except (json.JSONDecodeError, ValueError):
            continue

    start = 0
    for index, obj in enumerate(entries):
        if obj.get("type") == "user" and not obj.get("isSidechain"):
            content = (obj.get("message") or {}).get("content")
            # 도구 결과도 user 엔트리로 들어온다 — 사람이 친 메시지만 경계로 삼는다.
            if isinstance(content, str) or (
                isinstance(content, list)
                and not any(
                    isinstance(b, dict) and b.get("type") == "tool_result" for b in content
                )
            ):
                start = index

    for obj in entries[start:]:
        content = (obj.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") != "tool_result":
                continue
            payload = block.get("content")
            text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
            if block.get("is_error") or DENIAL_RE.search(text or ""):
                return True
    return False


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


def main() -> None:
    data = json.loads(sys.stdin.read())
    message = data.get("last_assistant_message") or ""

    label = find_claim(message)
    if not label:
        return

    if VERIFIED_MARKER_RE.search(message):
        return  # 무엇을 어떻게 확인했는지 밝혔다

    if turn_has_denial(data.get("transcript_path", "")):
        return  # 실제로 거부당한 흔적이 있다

    if consecutive_blocks(data.get("session_id", ""), label) > MAX_CONSECUTIVE_BLOCKS:
        return  # 가두지 않는다

    emit({"decision": "block", "reason": BLOCK_REASON.format(label=label)})


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(0)  # fail-open
