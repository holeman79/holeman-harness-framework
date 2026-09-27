---
name: grilling
description: Grill the user relentlessly about a plan, decision, or idea. Use when the user wants to stress-test their thinking, or uses any 'grill' trigger phrases.
---

Interview the user relentlessly until you reach a shared understanding. Map this as a **design tree**: every decision branches into the decisions that hang off it.

Work the tree in **rounds**. The **frontier** is every decision whose prerequisites are already settled: the questions you can ask _now_ without guessing at answers you haven't heard yet. Ask the whole frontier in one round: number each question and give your recommended answer. Then wait for the user's answers before the next round.

Format a round like so:

```
❓ **Q1** - **<question title>**: <question body, might be multiple paragraphs, including multiple choices>

➡️ <your recommended answer>

---

❓ **Q2** - **<question title>**: <question body, might be multiple paragraphs, including multiple choices>

➡️ <your recommended answer>
```

Each round the user answers reshapes the tree: settled decisions push the frontier outward and unblock questions that depended on them. Recompute the frontier and ask the next round. A question whose answer depends on another question still open in this round belongs to a _later_ round, not this one.

Finding _facts_ is your job, never the user's. When a frontier question needs a fact from the environment (filesystem, tools, etc.), dispatch a sub-agent to find it; don't ask the user for anything you could look up yourself. Don't block on it: a running exploration is an unsettled prerequisite, so only the questions downstream of it wait for the sub-agent to report; ask the rest of the frontier now. The _decisions_ are the user's: put each to them and wait.

The session is done when the frontier is empty: every branch of the design tree visited, nothing left silently assumed. Do not act on it until the user confirms you have reached a shared understanding.

<!-- ══════════ 여기부터 로컬 추가. 위쪽은 업스트림 원문 그대로 둔다 ══════════
     원문: mattpocock/skills · skills/productivity/grilling/SKILL.md @ 85f83d3 (2026-08-20)

     업스트림이 바뀌었는지 확인 (이 디렉토리에서 실행, 차이 없으면 무출력):
       diff <(gh api "repos/mattpocock/skills/contents/skills/productivity/grilling/SKILL.md" \
                --jq .content | base64 -d) \
            <(awk '/^<!-- ═/{exit} {print}' SKILL.md | sed '$d')

     원문을 번역하거나 손대지 않는다 — 고치면 위 diff 가 죽는다. 우리 규칙은 이 아래에만 적는다. -->

## 이 환경에서의 규칙 (로컬 추가)

- **적용 경계** — **착수 전 설계 인터뷰**에만 쓴다. 보고서·MR 본문의 "질문" 절에는 전역 규칙 「판단이 필요하다도 실측 없이 쓰지 않는다」가 그대로 적용된다. 이 스킬은 그 규칙의 **예외가 아니라**, 1항("재어 보면 답이 나오는가 → 재라")과 추천안 규칙을 절차로 만든 것이다.
- **메인 세션 고정** — 서브에이전트에서는 `AskUserQuestion` 이 제거되므로(Claude Code 공식 문서) 서브에이전트로 돌리면 **아무것도 묻지 못한다.** 반드시 메인 세션에서 돈다. 단 원문이 시키는 **사실 조사용 서브에이전트 디스패치는 그대로 한다** — 사실은 내가 찾고 결정만 사용자에게 묻는다.
- **출력 언어·형식** — 질문과 추천안은 **한글**로 쓴다(원문 포맷의 `❓`·`➡️` 기호와 질문 사이 HR 은 그대로). 라운드마다 전역 응답 형식(시작 띠 · 질문줄 · `## 결론` · Action 표 · 끝 표시)으로 감싼다.
- ⛔ **질문마다 그림** <sub>(2026-09-27 질책 — 「이건 왜 도식화해서 안보여주는데?」)</sub> — 라운드를 올리기 전에 **그 라운드의 질문 전부**를 선택지 비교 그림으로 그려 한 파일(Q별 섹션·앵커)로 `show.sh --reason decision` 띄운다. 화면 배치가 아닌 도메인 규칙(승인 조합·후속 처리·범위)도 대상이다 — 상태 전이·흐름·조합 매트릭스로 그린다. `AskUserQuestion` 의 각 question 본문에 `도식: <절대경로>.html#<앵커>` 를 넣는다(`ask-preview-guard.py` 가 표지 없는 대안 질문을 막는다). 예외는 순수 예/아니오·진행/중단 확인뿐.
- ⛔ **설계 용어는 실제 데이터 예시로 먼저 푼다** <sub>(2026-09-26 질책: "이건 또 무슨 소리야? 버전 집합은 또 뭔데?")</sub> — 설계 문서의 말(결과 집합·projection·endpoint·receipt·coverage 등)을 질문에 쓰기 전에 "포트 443 의 nginx 에 지금 표시하는 버전 목록" 같은 **구체 예 한 줄**로 정의한다. 예로 풀 수 없으면 그 단어를 쓰지 않는다. 설계 문서를 읽은 것은 내 쪽이지 사용자가 아니다.
- ⛔ **선택지의 값이 어디서 왔는지 밝힌다** <sub>(2026-09-26 사용자: "FILTERED·UNKNOWN 은 스캐너가 실제로 판별할 수 있는 상태야? 너가 임의로 넣은 건 아니지?")</sub> — 질문에 쓰는 상태값·필드가 **외부 표준·실제 시스템이 내는 값**인지, **우리 설계(계약 문서·이전 단위)가 정한 값**인지 출처를 한 줄 붙인다. 그 둘을 같은 무게로 늘어놓으면 설계가 만든 값이 현실의 사실처럼 읽힌다.
- ⛔ **다른 단위가 바꾼 구조를 전제로 묻기 전에 「원래 → 왜 바뀜 → 그래서 지금 정할 것」을 먼저 쓴다** <sub>(2026-09-27 질책: "원래 port가 참조하는 ip가 없었는데 갑자기 ip 참조를 대체 왜 만드냐 … 이해하기 쉽게 설명을 해")</sub> — 대량 적재 설계 인터뷰에서 「포트를 어느 IP 에 붙이나」를 물으며, 그 전제(앞선 단위가 포트 테이블에 IP 열을 더해 행 단위를 (자산, 포트)→(자산, IP, 포트)로 바꿈)를 **이유 없이 사실처럼** 깔았다. 두 번 되물어도 선택지·용어만 다시 늘어놨다. 질문이 이전 단위·다른 세션이 만든 스키마·규칙 변경에 기대면, 선택지 **앞에** 평이한 말 세 줄을 둔다: ① 원래는 무엇이었나(실데이터 한 행) ② 누가·언제·**무슨 문제를 막으려고** 바꿨나(출처 문서·MR) ③ 그래서 이번 작업에서 무엇이 비어 있어 정해야 하나. 사용자가 이유를 되물으면 선택지를 다시 올리지 말고 **이유부터** 답한다 — 전제를 납득하지 못한 사람에게 고르라고 하는 것은 질문이 아니다.
- **번호 체계** — 본문 질문은 원문대로 `Q1`·`Q2` 를 쓰되, Action 표에는 **"Q1~Qn 에 답한다" 한 줄만** 둔다. 전역 규칙 「한 응답의 번호 체계는 Action 표 하나뿐」과 "N번"이 겹치지 않게 하기 위함이다.
- **끝난 뒤** — frontier 가 비고 사용자가 합의를 확인하면 그 합의를 입력으로 [[plan-creation]] 에 넘긴다. 이 스킬 자체는 **파일을 쓰지 않는다.** 구현은 [[tdd]] 파이프라인이 받는다.
- ⛔ **정본·인계가 이미 정한 것은 질문으로 올리지 않는다** <sub>(2026-09-24 질책)</sub> — A-3 단위 3 에서 정본이 「전역 세마포어 384 제거 · 처리 풀 384 = 아웃바운드 상한」이라고 정해 둔 것을 ⓐ 「풀을 토픽별로 나눌까」(세마포어가 없으면 풀 하나가 곧 상한이라 **의미가 없는 질문**) ⓑ 「세마포어 코드는 두고 무력화할까」(**정본을 약화하는 대안을 추천**)로 되살렸다. 정본 문장은 **전제 칸에 그대로 적고**, 그걸 지키는 데 필요한 **사실**(예: 같은 코드를 쓰는 다른 파드의 상한이 어디서 오나)만 내가 찾는다. 인계가 「인터뷰에서 정한다」고 적은 항목이라도 **이 프로젝트 원칙과 부딪히면**(예: 백엔드 stateless 인데 StatefulSet 전환) 질문이 아니라 기각안으로 적는다.
