#!/usr/bin/env python3
"""question-guard — "명시적 지시가 있을 때만 진행" 규칙의 하네스 강제.

정책 (2026-08-02 변경 — 기본값을 뒤집었다):
  이전: 의문문이면 차단, 나머지는 통과 (기본 = 허용).
  현재: **명령형 승인이 있을 때만 통과, 없으면 차단** (기본 = 차단).

  전역 CLAUDE.md "코드 수정은 명시적 지시가 있을 때만"의 문자 그대로다.
  의문문뿐 아니라 중립 서술("빌드 깨졌어", 에러 로그 붙여넣기)도 승인이 아니므로 막는다.
  매 턴 새로 판정한다 — 승인은 다음 턴으로 이월되지 않는다.

두 지점에서 동작한다:
  1. UserPromptSubmit — 이번 메시지에 승인이 없으면 그 사실을 컨텍스트에 알린다(차단 아님).
  2. PreToolUse(Edit|Write|NotebookEdit) — 승인이 없으면 소스 파일 수정을 deny 한다.
     게이트 대상은 파일 수정 도구뿐이다. Bash(커밋·푸시·설치 등)는 이 훅이 건드리지 않는다.

승인으로 치는 것:
  · command — 문장 끝의 명령형/청유형 ("진행해", "고쳐줘", "옮기자")
  · mixed   — 승인과 질문이 한 메시지에 (작업은 승인됨, 질문이 여는 결정만 사용자 몫)
  · 등록된 직접 호출 — Claude "/implement"·"/tdd-pipeline", Codex "$tdd-pipeline"
  · 계획 승인 — ExitPlanMode 를 통과한 직후 (하네스가 이미 사용자 승인을 받았다)

예외 경로: scratchpad·메모리·프로젝트 문서는 코드가 아니므로 승인 없이도 쓴다.
서브에이전트: 자기 트랜스크립트엔 사용자 발화가 없다 — 부모 세션을 되짚어 판정한다.

실패는 항상 fail-open (예외 시, 또는 판정 근거를 못 찾으면 아무것도 막지 않음).
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from hooks.skill_calls import explicit_invocation, unquoted_text

# ── 명령형 판정 ────────────────────────────────────────────────
# 모두 반드시 **문장 끝**에서만 매칭한다.
# ("구현해볼 수 있겠어?"의 '구현해'처럼 의문문 내부 부분 문자열 오탐 방지)
#
# 맨몸 '해'를 어간 없이 허용하면 '이상해'·'부족해'·'필요해' 같은 **서술형**이 전부 승인으로
# 잡힌다. 기본값이 '차단'인 지금은 오탐 하나가 곧 무단 구현이므로, 어간을 특정하거나(①·②),
# 요청 어미가 붙었거나(③), 독립된 한 글자 동사(④)·동작 명사(⑤)일 때만 명령형으로 본다.

# 요청 어미. 겹쳐 붙는다 — "알려줘봐", "확인해봐줘". 뒤에 인용 '고'가 올 수 있다("빼라고").
# 2026-09-20 추가 — 보조동사 '놔/놓아/둬/두라'. "등록해놔"가 neutral 로 떨어져 승인된 작업이 막혔다.
#   ①의 어간('등록해')까지는 맞는데 뒤의 '놔'를 어미로 못 받아 문장 끝($)에 닿지 못했고,
#   BARE_IMPERATIVE_RE 는 '놔' 앞에 공백을 요구하는데 어간에 붙어 있어 구제가 안 됐다
#   — 위 2026-08-08 주석이 경고한 바로 그 함정의 '놔' 판이다.
#   서술형 겹침 없음: "해놔"·"해둬"는 명령형 전용이다("이상해놔" 같은 말은 없다).
_REQUEST_TAIL = r"(?:\s?(?:줘|주세요|주라|주시죠|라|봐|놔|놓아|둬|두라))*(?:고)?"
IMPERATIVE_RE = re.compile(
    # ① 동작 어간 + 해 — "진행해", "배포해줘"
    r"(?:(?:진행|구현|수정|등록|적용|작성|생성|실행|반영|추가|제거|정리|커밋|푸시|푸쉬|머지|배포|"
    r"삭제|시작|확인|공유|저장|설치|기동|재시작|테스트|해결|변경|개선|처리|부탁|마무리|완료|"
    r"이관|분리|통합|교체|롤백|병합|빌드|검증|문서화|리팩터링|갱신|업데이트|복구|중단|정지|"
    # 2026-08-08 추가 — "다시 작업해"·"훅 편집해"가 neutral 로 떨어져 승인된 파이프라인이 두 번 막혔다.
    # 맨몸 '해'는 앞에 공백이 있어야만 잡히는데(BARE_IMPERATIVE_RE) 이것들은 어간에 붙어 있어 구제가 안 된다.
    r"편집|작업|수행|점검|조치|보완|보강|계속|재개|대응|착수|정지|취소|해제|승격|승인|중지|"
    # 2026-08-12 추가 — 규칙을 파일에 "기록해" 류.
    r"기록|기재|명시|표기)해"
    # ② 그 자체로 명령형인 어간 — "고쳐", "지워줘"
    r"|고쳐|바꿔|만들어|올려|옮겨|띄워|내려|지워|돌려|알려|넣어|빼|맞춰|"
    r"열어|닫아|멈춰|붙여|나눠|합쳐|비워|채워|숨겨|보내|찾아|읽어|눌러|뽑아|깔아|없애|되돌려|"
    # 2026-08-12 추가 — "CLAUDE.md 에 박아줘"가 neutral 로 떨어져 승인된 규칙 반영이 막혔다.
    # 서술형과 겹치지 않는 어간만 여기 둔다("적어"는 '양이 적어'와 겹쳐 ⑥으로 뺐다).
    r"박아|남겨|새겨|덧붙여|끼워|엎어|비켜|늘어놔|"
    r"낮춰|높여|늘려|줄여|키워|세워|잡아|풀어|걸어|막아|모아)"
    + _REQUEST_TAIL + r"[\s.!~요]*$"
)
# ③ 어간을 특정하지 않는 요청 — 요청 어미가 **반드시** 있어야 한다.
#    ("보여줘"는 명령, "화면이 안 보여"는 서술)
GENERIC_REQUEST_RE = re.compile(r"(?:해|보여)(?:\s?(?:줘|주세요|주라|주시죠|라|봐))+(?:고)?[\s.!~요]*$")
# ④ 한 글자 명령형은 **독립된 단어**일 때만 — 앞에 공백이 있거나 문장 첫머리.
#    한국어는 서술형을 붙여 쓰므로("이상해", "우리가") 이 띄어쓰기 하나가 명령/서술을 가른다.
#    "1번부터 해", "알림 꺼", "추천하는 대로 가", "껐다 켜봐" ↔ "이상해", "부족해"
BARE_IMPERATIVE_RE = re.compile(
    r"(?:^|\s)(?:해|가|와|꺼|켜|써|봐|줘|둬|놔)" + _REQUEST_TAIL + r"[\s.!~요]*$"
)
# 동사 뒤에 붙는 군말 — "껐다 켜봐 그럼", "이거 고쳐줘 좀" 처럼 지시 뒤에 흘러나오는 부사구
TRAILING_FILLER_RE = re.compile(
    r"(?:\s+(?:그럼|좀|이제|다시|한번|한 번|우선|일단|먼저|지금|빨리|얼른|제발|그냥|어서))+[\s.!~]*$"
)
# ⑤ 명사형 지시 — 문장이 동작 명사로 끝나면 지시다 ("자동 진행", "이제 배포")
NOUN_COMMAND_RE = re.compile(
    r"(?:^|\s)(?:진행|시작|중단|정지|배포|커밋|푸시|푸쉬|머지|롤백|재시작)[\s.!~]*$"
)
# 부정형은 승인이 아니다 — "안 해", "못 가"
NEGATED_RE = re.compile(r"(?:^|\s)(?:안|못)\s*(?:해|가|와|봐|써|켜|꺼)[\s.!~요]*$")
# 당위 서술 — "그건 내일 해야 해", "우리가 해야 돼", "먼저 확인해야 하지".
# 2026-09-20 발견: 띄어 쓴 '해야 해'의 끝 '해'가 BARE_IMPERATIVE_RE(앞에 공백인 한 글자 동사)에
#   걸려 **서술이 승인으로 읽혔다** — 이쪽 오탐은 무단 구현으로 이어지므로 명시적으로 배제한다.
#   (붙여 쓴 "동작해야해"는 '야' 뒤라 원래 안 걸렸다 — 띄어쓰기 하나가 갈랐다.)
#   ⚠ 명령할 때는 '해'·'해줘'를 쓰지 '해야 해'를 쓰지 않는다.
DUTY_RE = re.compile(r"(?:해야|하여야|되야|돼야)\s*(?:해|하지|하고|돼|되|된다|지)[\s.!~요]*$")
# 문장 끝 청유형(-하자/-보자/-갈까 제안 승인) — "옮기자", "만들자" 류
PROPOSITIVE_RE = re.compile(r"[가-힣]자[\s.!~]*$")
# 짧은 긍정 — "진행할까요?" 에 대한 "응" 이 승인으로 통해야 한다.
# **문장 전체가** 긍정어일 때만 인정한다 (문장 속에 섞인 '네'·'그래'를 승인으로 오인하지 않게).
AFFIRMATION_RE = re.compile(
    r"^(응+|어+|네+|넵|예|ㅇㅇ+|그래|그래요|좋아|좋아요|좋습니다|오케이|오키|콜|"
    r"ok|okay|yes|yep|yeah|sure)[\s.!~]*$",
    re.IGNORECASE,
)
# 영어 명령형 — 기본값이 '차단'이라 한국어 밖 표현도 승인으로 인정해준다.
IMPERATIVE_EN_RE = re.compile(
    r"^(?:yes[,\s]+)?(?:go ahead|proceed|do it|go for it|ship it|"
    r"implement|apply|fix|continue|make it so)\b",
    re.IGNORECASE,
)
# 물음표 없이도 의문문인 종결어미
INTERROGATIVE_END_RE = re.compile(
    r"(왜지|뭐지|뭐야|뭔데|뭔가요|어쩌라고|않았나|않았었나|안되나|안 되나|할까|일까|볼까|줄까|어때|"
    r"은가|인가|는가|나요|가요|까요|는지|런지|건가|거야|했지|한거지|는거지|은거지|인거지|건지|건데)[\s.!~]*$"
)
# 의문사로 시작하는 문장 — "왜 이렇게 했지", "뭐가 문제지" 류 (물음표 생략 대비)
INTERROGATIVE_START_RE = re.compile(r"^(왜|뭐가|뭐를|뭘|무엇|어디|어떻게|언제|누가|몇)")


def is_approval(sentence: str) -> bool:
    """이 한 문장이 '진행해도 된다'는 승인인가."""
    s = TRAILING_FILLER_RE.sub("", sentence).strip() or sentence
    if NEGATED_RE.search(s) or DUTY_RE.search(s):
        return False
    if re.fullmatch(r"(?:이\s*세션에서|여기서)\s*계속[\s.!~]*", s):
        return True
    if (IMPERATIVE_RE.search(s) or GENERIC_REQUEST_RE.search(s) or PROPOSITIVE_RE.search(s)
            or IMPERATIVE_EN_RE.match(s) or AFFIRMATION_RE.match(s)):
        return True
    # 약한 근거(한 글자 동사·명사형)만 있는데 의문사로 시작하면 지시가 아니라 물음이다.
    # "어떻게 해" / "뭘 해" 는 승인이 아니다.
    if INTERROGATIVE_START_RE.match(s):
        return False
    return bool(BARE_IMPERATIVE_RE.search(s) or NOUN_COMMAND_RE.search(s))


def classify(text: str) -> str:
    """command | mixed | question | neutral"""
    t = unquoted_text(text)
    if not t:
        return "neutral"
    # 실제 등록된 호출만 승인한다. 인용 예시·변수·파일 경로는 호출이 아니다.
    if explicit_invocation(t):
        return "command"
    sentences = [s.strip() for s in re.split(r"[.!\n?？]", t) if s.strip()]
    has_imp = any(is_approval(s) for s in sentences)
    has_q = ("?" in t) or ("？" in t) \
        or any(INTERROGATIVE_END_RE.search(s) for s in sentences) \
        or any(
            INTERROGATIVE_START_RE.match(s) and not is_approval(s)
            for s in sentences
        )
    if has_imp and has_q:
        return "mixed"
    if has_q:
        return "question"
    if has_imp:
        return "command"
    return "neutral"


# 사용자 발화가 아닌 하네스 래퍼들 (로컬 커맨드 출력, 시스템 알림 등)
WRAPPER_PREFIXES = ("<local-command-stdout>", "<system-reminder>", "<user-prompt-submit-hook>",
                    "Caveat:", "[SYSTEM")
# 백그라운드 서브에이전트 완료 알림. 프롬프트 어디에 박혀 오든 사용자 발화가 아니다.
NON_UTTERANCE_MARKERS = ("<task-notification>", "[SYSTEM NOTIFICATION")
# 컨텍스트 자동 압축 캐리어 — 사용자 발화가 아니라 이전 대화의 요약본이다.
# 요약문에 섞인 명령형/의문문을 사용자 승인으로 오독하면 판정이 요약 내용에 따라 흔들린다.
# 진행 중이던(이미 승인된) 작업이 압축 때문에 끊기지 않도록 판정 불가로 두고 fail-open 한다.
COMPACTION_PREFIX = "This session is being continued from a previous conversation"
COMMAND_NAME_RE = re.compile(r"<command-name>\s*(/?[\w:-]+)\s*</command-name>")
COMMAND_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)
PASTED_RE = re.compile(r"<pasted_content[^>]*>(.*?)</pasted_content[^>]*>", re.DOTALL)
# 작업 지시를 담지 않는 하네스 내장 커맨드. /clear 는 대화를 끊으므로 넣지 않는다(그 뒤엔 새 발화가 온다).
HARNESS_UI_COMMANDS = {
    "remote-control", "model", "fast", "config", "status", "statusline", "cost", "usage", "context",
    "help", "theme", "vim", "permissions", "hooks", "mcp", "agents", "ide", "doctor", "memory",
    "tasks", "bashes", "rename", "export", "login", "logout", "terminal-setup", "output-style",
}


def resolve_transcript(path: str) -> str:
    """서브에이전트 트랜스크립트면 부모 세션 트랜스크립트로 되짚는다.

    서브에이전트 파일은 <프로젝트>/<세션ID>/subagents/agent-*.jsonl 이고 모든 엔트리가
    isSidechain 이라 사용자 발화가 없다. 판정 기준은 그 에이전트를 띄운 부모 턴이다.
    """
    marker = os.sep + "subagents" + os.sep
    if path and marker in path:
        parent = path.split(marker)[0] + ".jsonl"
        if os.path.isfile(parent):
            return parent
    return path


def entry_text(obj) -> str:
    """user 엔트리에서 사용자 발화 텍스트를 뽑는다. 발화가 아니면 빈 문자열."""
    msg = obj.get("message") or {}
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return ""  # 도구 결과 캐리어 — 사용자 발화 아님
    texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return "\n".join(t for t in texts if t).strip()


def has_exit_plan_mode(obj) -> bool:
    """assistant 엔트리가 ExitPlanMode 호출인가 (= 하네스가 계획 승인을 받았다)."""
    if obj.get("type") != "assistant":
        return False
    content = (obj.get("message") or {}).get("content")
    if not isinstance(content, list):
        return False
    return any(
        isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "ExitPlanMode"
        for b in content
    )


def last_user_signal(transcript_path: str):
    """(kind, text) — kind 는 'text' | 'plan_approved' | 'unknown'.

    뒤에서부터 훑어 가장 최근의 사용자 발화를 찾는다. 그 전에 ExitPlanMode 를 만나면
    이번 턴은 계획 승인으로 시작된 턴이다 (사용자가 하네스에서 이미 승인했다).
    """
    path = resolve_transcript(transcript_path or "")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return "unknown", ""

    for line in reversed(lines):
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if has_exit_plan_mode(obj):
            return "plan_approved", ""
        if obj.get("type") != "user" or obj.get("isMeta") or obj.get("isSidechain"):
            continue
        text = entry_text(obj)
        if not text:
            continue
        if text.startswith(COMPACTION_PREFIX):
            return "unknown", ""
        # 슬래시 커맨드는 <command-name> 래퍼로 기록된다 — 벗겨서 원래 입력으로 되돌린다
        m = COMMAND_NAME_RE.search(text)
        if m:
            args = COMMAND_ARGS_RE.search(text)
            name = m.group(1)
            if not name.startswith("/"):
                name = "/" + name
            # 하네스 내장 UI 커맨드(/remote-control·/model 등)는 지시도 서술도 아니다 — 건너뛰고
            # 그 앞의 실제 발화로 판정한다. 2026-09-25: 파이프라인 도중 /remote-control 이
            # '마지막 발화'로 잡혀 neutral 판정 → 승인된 2단계 테스트 쓰기가 막혔다.
            if name.lstrip("/") in HARNESS_UI_COMMANDS:
                continue
            return "text", (name + " " + (args.group(1).strip() if args else "")).strip()
        # 붙여넣은 발화는 <pasted_content id=…> 로 감싸여 기록된다 — 래퍼가 아니라 사용자가 보낸 말이다.
        # 태그를 벗겨 판정한다. 2026-09-25: 이 메시지가 '<' 시작이라 건너뛰어져 그 앞의 /clear 가
        # 판정 대상이 됐고(neutral), 승인된 /tdd-pipeline 2단계의 테스트 쓰기가 막혔다.
        if PASTED_RE.search(text):
            text = PASTED_RE.sub(lambda mm: mm.group(1), text).strip()
            if text:
                return "text", text
        if text.startswith(WRAPPER_PREFIXES) or text.startswith("<"):
            continue
        return "text", text
    return "unknown", ""


# 승인 없이도 쓰기가 허용되는 경로 (메모리·scratchpad·프로젝트 문서 — 코드 아님)
ALLOWED_PREFIXES = (
    "/private/tmp/",
    "/tmp/",
    os.path.expanduser("~/.claude/"),
    os.path.expanduser("~/IdeaProjects/util/projects/"),
    os.path.expanduser("~/IdeaProjects/util/connection-info/"),
)

QUESTION_WARNING = (
    "⚠️ [question-guard] 방금 사용자 메시지는 **의문문**이다. 전역 규칙(코드 수정은 명시적 지시가 "
    "있을 때만): 의문문은 어떤 맥락·어감·직전 대화 흐름으로도 구현 승인으로 승격될 수 없다. "
    "이 턴에서는 **답변·분석만 하고 멈춘다**. 구현이 필요해 보이면 계획을 제시하고 "
    "\"진행할까요?\" 한 줄로 확인한 뒤 명령형 지시(\"진행해\", \"구현해줘\")를 기다린다. "
    "소스 파일 Edit/Write는 이 턴에서 차단된다."
)
NEUTRAL_WARNING = (
    "ℹ️ [question-guard] 이번 사용자 메시지에 **명령형 승인이 없다**(질문도 지시도 아닌 서술). "
    "승인 없이는 구현·수정을 시작하지 않는다 — 조사·분석·설명·계획 제시까지만 하고, 손댈 것이 "
    "있으면 무엇을 어떻게 바꿀지 제안한 뒤 \"진행할까요?\"로 확인한다. "
    "소스 파일 Edit/Write는 이 턴에서 차단된다."
)
MIXED_WARNING = (
    "ℹ️ [question-guard] 사용자 메시지에 승인과 질문이 함께 있다. 승인된 작업은 진행하되, "
    "**질문이 여는 결정 지점은 사용자 몫** — 선택지와 추천만 제시하고 그 결정을 스스로 확정하지 "
    "않는다 (2026-07-24 재발 방지 규칙)."
)
PROMPT_WARNINGS = {
    "question": QUESTION_WARNING,
    "neutral": NEUTRAL_WARNING,
    "mixed": MIXED_WARNING,
}

DENY_REASON = {
    "question": (
        "마지막 사용자 메시지가 **의문문**이다. 의문문은 구현 트리거가 아니다 — "
        "답변만 하고, 구현하려면 \"진행할까요?\"로 확인해 명령형 지시를 받은 뒤에 하라."
    ),
    "neutral": (
        "마지막 사용자 메시지에 **명령형 승인이 없다**(질문도 지시도 아닌 서술). "
        "\"진행해\"·\"고쳐줘\" 같은 지시를 받기 전에는 소스를 고치지 않는다 — "
        "무엇을 어떻게 바꿀지 제안하고 확인을 받아라."
    ),
}


def emit(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def is_user_utterance(prompt: str) -> bool:
    """이 프롬프트가 **사람이 친 말**인가.

    UserPromptSubmit 은 사용자 입력 말고도 하네스가 밀어넣는 것들에 대해서도 발동한다 —
    특히 **백그라운드 서브에이전트 완료 알림**이 그렇다. 알림 본문에는 에이전트 보고서가 통째로
    실려 있어 물음표·명령형이 섞이고, 그걸 그대로 classify 하면 사용자가 아무 말도 안 했는데
    "의문문 턴"이 만들어진다.

    그러면 이 훅은 **이미 승인된 작업을 중간에 끊는다.** 2026-08-08 이 사고가 실제로 났다:
    사용자가 tdd 파이프라인을 논스톱으로 지시했는데, 스켈레톤 에이전트 완료 알림이 의문문으로
    분류돼 "답변만 하고 멈춘다"가 걸렸고 파이프라인이 1단계에서 섰다.

    가드의 목적은 **사용자의 물음**을 승인으로 격상시키지 않는 것이다. 사용자가 말한 적이 없는
    턴은 애초에 판정 대상이 아니다 — 판정하지 않고 빠진다. 무단 구현이 열리는 것도 아니다:
    PreToolUse 쪽 last_user_signal 이 여전히 **직전 실제 사용자 발화**를 되짚어 판정한다.
    """
    p = (prompt or "").lstrip()
    if not p:
        return False
    if p.startswith(WRAPPER_PREFIXES) or p.startswith("<"):
        return False
    return not any(marker in p for marker in NON_UTTERANCE_MARKERS)


def handle_user_prompt_submit(data) -> None:
    prompt = data.get("prompt", "")
    if not is_user_utterance(prompt):
        return
    warning = PROMPT_WARNINGS.get(classify(prompt))
    if not warning:
        return
    emit({
        "suppressOutput": True,
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": warning,
        },
    })


def handle_pre_tool_use(data) -> None:
    tool_input = data.get("tool_input") or {}
    file_path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
    if not file_path or file_path.startswith(ALLOWED_PREFIXES) or "/scratchpad/" in file_path:
        return

    kind, text = last_user_signal(data.get("transcript_path", ""))
    if kind != "text":
        return  # 계획 승인 직후이거나 판정 근거를 못 찾음 → fail-open

    verdict = classify(text)
    if verdict in ("command", "mixed"):
        return

    emit({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "[question-guard] " + DENY_REASON[verdict] + " (대상: " + file_path + ")"
            ),
        },
    })


def main() -> None:
    data = json.loads(sys.stdin.read())
    event = data.get("hook_event_name", "")
    if event == "UserPromptSubmit" or ("prompt" in data and "tool_input" not in data):
        handle_user_prompt_submit(data)
    else:
        handle_pre_tool_use(data)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(0)  # fail-open — 가드 오류가 하네스를 깨지 않게
