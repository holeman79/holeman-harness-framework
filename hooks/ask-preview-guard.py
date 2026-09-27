#!/usr/bin/env python3
"""ask-preview-guard — AskUserQuestion 의 preview 필드를 막고, 대안 선택 질문엔 도식 표지를 요구한다.

배경 (2026-08-04 확정 · 2026-08-05 재발):
  preview 는 터미널 모노스페이스 박스로 렌더돼 사용자가 읽지 못한다("아예 완전히 배제").
  같은 지시가 기록돼 있었지만 **한 프로젝트 메모리 한 곳에만** 있었고,
  프로젝트 메모리는 그 프로젝트 세션에서만 읽히므로 다른 세션에 닿지 않아 그대로 재발했다.
  기억이 아니라 하네스가 막아야 한다 (chrome-profile-guard 와 같은 결론).

배경 2 (2026-09-27 질책 — 「이건 왜 도식화해서 안보여주는데?」):
  care-market S4 설계 인터뷰에서 한 AskUserQuestion 에 Q1 은 도식을 붙이고 Q4~Q6(통합 승인 조합·
  반려 시 나머지 주문·허용품목 범위)은 글로만 물었다. 규칙은 「라운드마다 도식」이었는데
  "화면 배치가 아니니 글로 충분"이라고 **질문별로 내가 판정**한 것이 원인이다.
  판정을 없애려고 **질문마다 표지**를 요구한다 — 표지가 없으면 그 질문을 그리지 않았다는 뜻이다.

정책:
  · preview 가 하나라도 실리면 deny (대안: 도식을 띄우고 라벨 + description 만으로 다시 호출).
  · 도식 스킬(~/.claude/skills/diagram-response/show.sh)이 있는 환경에서는,
    **대안 선택 질문마다** question 본문에 `도식: <절대경로>.html` 표지가 있어야 한다.
    경로의 파일이 실제로 있어야 한다(#앵커는 붙여도 된다 — 한 파일에 Q별 섹션을 두는 경우).
  · 예외 = 순수 확인 질문: 옵션이 2개이고 그중 하나의 라벨이 예/아니오·진행/중단·보류 류로 시작.
    「추천안 그대로 / 다른 안」처럼 **다른 설계를 고르게 하는 질문은 예외가 아니다** (Q4 가 그 모양이었다).

훅이 못 잡는 것은 문서가 맡는다 (rules/personal.md 「도식 정리」 절):
  결정을 산문으로 나열하고 **아예 안 묻는** 실패, 표지만 달고 그림이 그 질문을 안 그린 실패.

실패는 항상 fail-open — 가드 오류가 작업을 막지 않는다.
"""
import json
import os
import re
import sys

SHOW_SH = os.path.expanduser("~/.claude/skills/diagram-response/show.sh")
DIAGRAM_MARK = re.compile(r"도식\s*[:：]\s*(/\S+?\.html)(?:#\S*)?")
CONFIRM_LABEL = re.compile(r"^\s*(예|네|아니오|아니요|진행|중단|보류)(?![가-힣])")


def label_of(question):
    return question.get("header") or (question.get("question") or "")[:24]


def preview_hits(tool_input):
    """preview 가 실린 (질문, 옵션) 을 사람이 읽을 수 있는 한 줄로."""
    hits = []
    for question in (tool_input.get("questions") or []):
        for option in (question.get("options") or []):
            if option.get("preview"):
                hits.append(f'{label_of(question)} → {option.get("label", "")}')
    return hits


def is_confirmation(question):
    options = question.get("options") or []
    return len(options) == 2 and any(CONFIRM_LABEL.match(o.get("label") or "") for o in options)


def missing_diagram(tool_input):
    """대안 선택 질문 중 존재하는 도식 파일을 가리키는 표지가 없는 것."""
    misses = []
    for question in (tool_input.get("questions") or []):
        if is_confirmation(question):
            continue
        mark = DIAGRAM_MARK.search(question.get("question") or "")
        if not mark:
            misses.append(f"{label_of(question)} — `도식: <절대경로>.html` 표지 없음")
        elif not os.path.isfile(mark.group(1)):
            misses.append(f"{label_of(question)} — 도식 파일이 없다: {mark.group(1)}")
    return misses


def deny(reason):
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }, ensure_ascii=False))


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    if payload.get("tool_name") != "AskUserQuestion":
        sys.exit(0)

    tool_input = payload.get("tool_input") or {}
    try:
        hits = preview_hits(tool_input)
        if hits:
            deny(
                "AskUserQuestion 의 preview 필드는 쓰지 않는다 — 터미널 박스라 사용자가 읽지 못한다.\n"
                + "\n".join(f"  · {h}" for h in hits)
                + "\n선택지를 눈으로 비교시켜야 하면 도식 스킬(있으면 diagram-response, show.sh --reason decision)로"
                  " 먼저 보여 주고, 질문은 라벨 + description 만으로 다시 호출한다."
            )
            sys.exit(0)

        if not os.path.isfile(SHOW_SH):
            sys.exit(0)
        misses = missing_diagram(tool_input)
        if misses:
            deny(
                "대안을 고르게 하는 질문은 질문마다 도식을 먼저 띄운다 — 「화면이 아니니 글로 충분」을 질문별로"
                " 판정하지 않는다(2026-09-27 질책).\n"
                + "\n".join(f"  · {m}" for m in misses)
                + "\n그 질문의 선택지를 그림으로 그려 show.sh --reason decision 으로 띄운 뒤, question 본문에"
                  " `도식: <절대경로>.html#<앵커>` 를 넣어 다시 호출한다. 순수 예/아니오·진행/중단 확인만 예외다."
            )
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
