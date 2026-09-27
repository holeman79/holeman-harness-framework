#!/usr/bin/env python3
"""pipeline-stop-guard — "파이프라인 중간에 턴을 닫지 마라" 의 하네스 강제.

배경 (2026-08-08 musinsa-clone #7-c-②):
  긴 구현 파이프라인이 **두 번** 중간에 섰다.
    · #7-b  — question-guard 가 재무장해 소스 수정이 막혔는데, 세션이 그 사실을 알리지 못하고
              "한 마디만 달라"로 턴을 닫았다. 화면이 깨져 사용자는 그 질문을 못 봤다. **8시간 정지.**
    · #7-c-② — 막힌 것도, 새로 정할 것도 없었는데 세션이 체크포인트 커밋 뒤 상태 요약만 쓰고
              **그냥 턴을 닫았다.** 이정표를 결승선으로 취급한 실행 누락이다.

  ⭐ 첫 번째 사고 뒤 핸드오프에 "훅 설정을 손봐야 한다"고 적어 뒀는데도 재발했다.
     **글로는 안 막힌다는 것이 증명됐다.** 그래서 기계로 막는다.

동작:
  Stop 이벤트에서 트랜스크립트를 재생해 TaskCreate/TaskUpdate 로 열린 작업을 계산한다.
  열린 작업이 있는데 종료 사유를 밝히지 않고 턴을 닫으려 하면 decision=block 으로 되돌린다.

  ⭐ 이 판정에는 세션의 규율이 필요 없다 — 작업 도구 호출이 트랜스크립트에 이미 남기 때문이다.
     사후에 무언가를 기록해 달라고 요구하는 장치는 잊히는 순간 무력해진다.

종료가 허용되는 경우:
  · 열린 작업이 없다
  · 애초에 작업 목록을 만들지 않았다 (파이프라인을 선언하지 않은 짧은 턴)
  · 마지막 메시지가 result: / needs input: / failed: 로 사유를 밝혔다
  · 같은 상태로 이미 MAX_CONSECUTIVE_BLOCKS 번 막았다 (교착 방지 — 아래)

실패는 항상 fail-open (예외 시 아무것도 막지 않음). 기존 훅 3종과 같은 규율이다.
"""
import json
import os
import re
import sys
import tempfile

# 같은 상태로 이만큼 연속 차단하면 통과시킨다.
# 세션이 정말로 더 진행할 수 없는데 훅만 계속 되돌리면 무한 루프가 된다 —
# 막는 것이 목적이지 가두는 것이 목적이 아니다.
MAX_CONSECUTIVE_BLOCKS = 3

# 종료 사유를 밝히는 마커. 줄 첫머리에 있어야 한다(문장 속 언급과 구분).
STOP_MARKER_RE = re.compile(r"^\s*(result|needs input|failed)\s*:", re.IGNORECASE | re.MULTILINE)

CLOSED_STATUSES = ("completed", "deleted")

STATE_DIR = os.path.join(tempfile.gettempdir(), "claude-pipeline-stop-guard")

BLOCK_REASON = (
    "[pipeline-stop-guard] 파이프라인이 아직 안 끝났다 — 열린 작업: {open_list}.\n"
    "다음 단계를 **이 턴에서 바로 띄워라.** 이정표(체크포인트 커밋·단계 완료 보고)는 경계가 아니다.\n"
    "정말로 멈춰야 한다면 줄 첫머리에 사유를 밝혀라 — "
    "`result:`(다 끝남) · `needs input:`(사람 없이는 못 감) · `failed:`(구조적으로 불가)."
)


def emit(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def tool_uses(obj):
    """assistant 엔트리에서 tool_use 블록을 뽑는다."""
    content = (obj.get("message") or {}).get("content")
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]


def open_tasks(transcript_path: str):
    """(열린 작업 [(id, subject)], 작업을 하나라도 만든 적이 있는가)."""
    tasks = {}
    order = 0
    try:
        with open(transcript_path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return [], False

    for line in lines:
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        # 서브에이전트가 만든 작업은 부모의 파이프라인이 아니다.
        if obj.get("isSidechain"):
            continue
        for block in tool_uses(obj):
            name = block.get("name")
            data = block.get("input") or {}
            if name == "TaskCreate":
                order += 1
                tasks[str(order)] = {
                    "subject": (data.get("subject") or "").strip(),
                    "status": "pending",
                }
            elif name == "TaskUpdate":
                task = tasks.get(str(data.get("taskId")))
                if task and data.get("status"):
                    task["status"] = data["status"]

    remaining = [
        (task_id, task["subject"])
        for task_id, task in tasks.items()
        if task["status"] not in CLOSED_STATUSES
    ]
    return remaining, bool(tasks)


def consecutive_blocks(session_id: str, signature: str) -> int:
    """같은 상태로 연속 몇 번 막았는지. 상태가 바뀌면 0 부터 다시 센다."""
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

    remaining, declared = open_tasks(data.get("transcript_path", ""))
    if not declared or not remaining:
        return  # 파이프라인을 선언하지 않았거나 전부 닫혔다 — 정상 종료

    if STOP_MARKER_RE.search(data.get("last_assistant_message") or ""):
        return  # 사유를 밝혔다 — 승인된 종료 방식

    signature = ",".join(sorted(task_id for task_id, _ in remaining))
    if consecutive_blocks(data.get("session_id", ""), signature) > MAX_CONSECUTIVE_BLOCKS:
        return  # 진전 없이 반복 차단 중이다 — 가두지 않는다

    open_list = " · ".join(f"#{task_id} {subject}" for task_id, subject in remaining)
    emit({"decision": "block", "reason": BLOCK_REASON.format(open_list=open_list)})


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(0)  # fail-open — 가드 오류가 하네스를 깨지 않게
