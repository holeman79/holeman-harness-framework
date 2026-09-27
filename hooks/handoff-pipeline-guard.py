#!/usr/bin/env python3
"""handoff-pipeline-guard — 코드 인계 핸드오프 문서에 착수 프롬프트가 빠지는 것을 막는다.

배경 (2026-08-22):
  패키지 재배치(90여 파일 이동)를 새 세션에 넘기며 두 가지가 동시에 무너졌다.
    ① 착수 프롬프트를 **채팅에만** 냈다. 문서에는 없었다 — 그래서 "문서의 프롬프트를 고치자"는
       말 자체가 존재하지 않는 것을 가리켰고, 다음 세션이 여는 문서에는 시작법이 없었다.
    ② 그 프롬프트에서 `/tdd-pipeline` 을 뺐다. 근거는 "동작 무변경이라 RED 관측이 성립 안 한다"였는데,
       tdd-pipeline 커맨드는 **빈 단계를 커맨드 안에서 '해당 없음'으로 처리하라**고 이미 정해 두고 있었다.
       규칙이 어떻게 적용되는지 확인하는 대신 적용 안 된다고 스스로 결정한 것이다.

  session-handoff 스킬에 문장을 더하는 것만으로는 ②가 다시 막히지 않는다 — 그 판단을 하는 주체가
  스킬을 읽고도 예외를 발명했기 때문이다. 그래서 파일에 대고 기계로 검사한다
  (ask-preview-guard·chrome-profile-guard 와 같은 결론: 기억이 아니라 하네스가 막는다).

정책:
  · 대상 = `HANDOFF*.md` 를 Write 하는 호출. Edit 은 보지 않는다(부분 수정마다 걸리면 무뎌진다).
  · **구현 인계로 보일 때만** 검사한다 — 구현 신호 단어가 하나도 없으면 조사·분석 인계로 보고 통과.
  · 검사 둘: 착수 프롬프트 섹션이 있는가 · 그 코드블록이 플랫폼별 파이프라인 호출로 시작하는가.
  · ⛔ **스택 게이트 (2026-08-27)**: 파이프라인은 백엔드 Kotlin/Java 전용이다(전역 CLAUDE.md).
    셸·Python·프론트·설정 인계는 `/tdd-pipeline` 을 넣으면 **안 되는** 쪽이므로, 본문에
    `파이프라인: 생략 — 비 백엔드 스택 (검증: <무엇>)` 선언이 있으면 그 요구를 면제한다.
    **착수 프롬프트 섹션 요구는 면제하지 않는다** — 시작법 없는 문서는 스택과 무관하게 사고다.
    (배경: 2026-08-27 musinsa-clone — 셸 스크립트 인계에 /tdd-pipeline 을 넣어 질책.
     스킬·이 훅이 게이트 없이 「구현이면 파이프라인」만 강제한 것이 누수 지점이었다.)
  · deny 하면서 **무엇을 넣어야 하는지 그대로 준다** — 1왕복으로 교정되게.

실패는 항상 fail-open — 가드 오류가 작업을 막지 않는다.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from hooks.skill_calls import command_call, explicit_invocation

# 이 단어가 하나도 없으면 조사·분석 인계로 본다(코드를 건드리지 않는 핸드오프는 검사 대상이 아니다).
IMPLEMENTATION_SIGNALS = (
    "구현", "리팩터", "마이그레이션", "이관", "테스트", "빌드", "GREEN",
    "커밋", "MR", "PR", "브랜치", "배포",
)

# 파이프라인 생략 선언 — `파이프라인: 생략 — <사유>` 가 있으면 /tdd-pipeline 을 요구하지 않는다.
# tdd 스킬이 문서화한 스킵 범주(비 백엔드 스택 · 측정 러닝 · 조사/분석 · 문서 · CI/gradle/docker 설정 ·
# 시드 생성 · 하네스 배선 · 소규모 버그픽스)는 전부 여기로 통과한다. 훅은 사유가 정당한지 판단할 수 없고
# (전역 CLAUDE.md 완료보고 가드와 같은 철학), 기계로 강제할 수 있는 것은 **선택이 의식적이고 드러나 있느냐**뿐이다.
# 사유(대시 뒤 비공백 한 글자 이상)를 요구해 빈 "생략"은 막는다.
PIPELINE_SKIP = re.compile(r"파이프라인\s*:\s*생략\s*[—-]\s*\S")

# 착수 프롬프트 섹션으로 인정하는 표기.
PROMPT_SECTION = re.compile(r"^#{1,3}\s*.*(시작 프롬프트|착수 프롬프트|붙여넣)", re.MULTILINE)


def is_handoff(file_path):
    return os.path.basename(file_path or "").upper().startswith("HANDOFF") and \
        (file_path or "").lower().endswith(".md")


def looks_like_implementation(content):
    return sum(1 for w in IMPLEMENTATION_SIGNALS if w in content) >= 2


def prompt_blocks(content):
    """시작 프롬프트 섹션 안의 코드블록만 검사한다. 참고 절의 언급은 제외한다."""
    section = PROMPT_SECTION.search(content)
    if not section:
        return []
    body = content[section.end():]
    level = len(re.match(r'#+', section.group()).group())
    end = re.search(r'^#{1,' + str(level) + r'}\s', body, re.MULTILINE)
    if end:
        body = body[:end.start()]
    return re.findall(r'^```[^\n]*\n(.*?)^```\s*$', body, re.MULTILINE | re.DOTALL)


def missing_parts(content, runtime='claude'):
    missing = []
    invocation = any(explicit_invocation(block) in ('$tdd-pipeline', '/tdd-pipeline')
                     for block in prompt_blocks(content))
    if not invocation and not PIPELINE_SKIP.search(content):
        missing.append(f"`{command_call('tdd-pipeline', runtime)}` — 착수 프롬프트 맨 앞에 와야 한다"
                       " (파이프라인 대상이 아니면 대신 `파이프라인: 생략 — <사유> (검증: <무엇>)` 을 선언"
                       " — 예: 비 백엔드 스택 · 측정 러닝 · 조사/분석 · 문서 · 설정 · 시드 생성)")
    if not PROMPT_SECTION.search(content):
        missing.append("`## 시작 프롬프트` 섹션 — 새 세션이 여는 것은 채팅이 아니라 이 문서다")
    return missing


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

    if payload.get("tool_name") != "Write":
        sys.exit(0)

    tool_input = payload.get("tool_input") or {}
    if not is_handoff(tool_input.get("file_path")):
        sys.exit(0)

    content = tool_input.get("content") or ""
    if not looks_like_implementation(content):
        sys.exit(0)

    runtime = payload.get('runtime')
    call = command_call('tdd-pipeline', runtime)
    missing = missing_parts(content, runtime)
    if not missing:
        sys.exit(0)

    deny(
        "코드 인계 핸드오프인데 다음이 빠졌다:\n"
        + "\n".join(f"  · {m}" for m in missing)
        + "\n\n문서 최상단에 이 형태로 넣고 다시 써라 — 채팅에만 내지 말 것:\n"
          "    ## 시작 프롬프트\n"
          "    ```\n"
          f"    {call} <이 문서의 절대경로>\n"
          "\n"
          "    먼저 그 문서를 읽고 <착수 조건>을 확인해줘. <첫 단계>부터 진행해줘.\n"
          "    ```\n"
          "⚠ '테스트를 먼저 못 쓴다'는 파이프라인을 뺄 사유가 아니다 — 동작 무변경 리팩터링·마이그레이션도\n"
          "   코드를 건드리면 파이프라인이고, 빈 단계는 커맨드 안에서 '해당 없음'으로 처리한다.\n"
          "⛔ 단, 스택 게이트가 먼저다 — 대상이 백엔드 Kotlin/Java 가 아니면(셸·Python·프론트·설정)\n"
          f"   {call} 을 넣지 말고 `파이프라인: 생략 — 비 백엔드 스택 (검증: <무엇>)` 을 선언하라.\n"
          "⛔ 코드를 안 건드리는 인계(측정 러닝·조사/분석·문서·설정·시드·배선)도 마찬가지 —\n"
          "   `파이프라인: 생략 — <그 사유> (검증: <무엇>)` 을 선언하면 통과한다.\n"
          "조사·분석만 넘기는 핸드오프라면 구현 신호 단어를 줄이거나 이 가드를 무시해도 된다."
    )
    sys.exit(0)


if __name__ == "__main__":
    main()
