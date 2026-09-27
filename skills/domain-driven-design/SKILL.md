---
name: domain-driven-design
description: "Kotlin + Spring Boot 백엔드에서 도메인을 모델링하고 경계를 그을 때 따르는 DDD(도메인 주도 설계) 가이드. 전략적 설계(Ubiquitous Language, Subdomain, Bounded Context, Context Mapping)와 전술적 모델링(Aggregate 경계·불변조건, Entity vs Value Object 구분, Repository 단위, Domain Service, Domain Event, Factory, Application Service)을 다룬다. '이걸 Entity로 둘지 VO로 둘지', '애그리거트 경계를 어디까지로 잡을지', '이 로직을 엔티티에 둘지 도메인 서비스로 뺄지', '트랜잭션을 어떻게 나눌지', '컨텍스트를 어떻게 분리하고 연동할지' 같은 모델링 판단이 필요할 때 반드시 이 스킬을 참조한다. 새 도메인/기능을 설계하거나, 비대해진 엔티티·서비스를 도메인 관점에서 재정리하거나, 마이크로서비스/모듈 경계를 고민할 때도 적용한다. VO·일급컬렉션을 코틀린으로 '어떻게 구현할지'는 code-impl이, 클래스를 '어느 모듈·패키지에 둘지'는 clean-architecture가 다룬다면, 이 스킬은 그 위에서 '무엇을 어떤 도메인 빌딩블록으로 모델링하고 경계를 어디에 그을지'를 다룬다."
---

# Domain-Driven Design (Kotlin + Spring Boot)

이 스킬은 비즈니스 도메인을 **어떤 빌딩블록으로 모델링하고, 경계를 어디에 그을지** 결정하는 가이드다. 코드를 짜기 전, "이 개념이 무엇이고 어디에 속하는가"를 먼저 정하는 단계에 쓴다.

DDD의 가치는 패턴 이름을 외우는 데 있지 않다. **도메인 전문가의 언어와 코드가 같은 모델을 가리키게 만들어**, 비즈니스 규칙이 코드 어디에 있는지 명확해지고 변경이 한곳으로 모이게 하는 데 있다. 모든 규칙은 이 목적을 위한 수단이다 — 규칙이 도메인을 더 또렷하게 하지 못하면 그 규칙을 의심하라.

## 다른 스킬과의 역할 분담

이 스킬은 단독으로 쓰지 않는다. 같은 생태계의 스킬들과 층위가 다르다:

- **이 스킬 (무엇을·어디까지)** — 개념을 Entity/VO/Aggregate/Domain Service 중 무엇으로 볼지, 애그리거트·컨텍스트 경계를 어디에 그을지.
- [[code-impl]] **(어떻게 짤지)** — VO·일급컬렉션·도메인 행위 부여를 코틀린으로 구현하는 규칙. 특히 거기 1번 규칙 "Service는 조합만 담당"은 이 스킬의 **Application Service** 개념과 정확히 같다.
- [[clean-architecture]] **(어디에 둘지)** — 결정된 빌딩블록을 어느 모듈·패키지에 배치할지.
- [[clean-code]] — 네이밍·함수 크기 등 일반 코드 품질.

판단이 모델링 층위면 이 스킬, 구현 층위면 code-impl, 배치 층위면 clean-architecture로 내려보낸다. 중복 서술 대신 서로를 참조한다.

## 표기 규약

- `{context}` — Bounded Context 이름 (예: `ordering`, `catalog`, `billing`)
- `{domain}` — 도메인/애그리거트 이름 (예: `order`, `member`, `payment`)
- `{group}` — 패키지 네임스페이스 (예: `com.acme.ordering`)

---

# Part 1. 전략적 설계 (큰 그림: 무엇을 나눌지)

전술적 패턴(Aggregate 등)으로 바로 뛰어들기 전에, **무엇을 모델링하고 어디에 선을 그을지**부터 정한다. 경계가 틀리면 아무리 깔끔한 엔티티를 짜도 잘못된 곳에 짠 것이다.

## 1.1 Ubiquitous Language (보편 언어)

한 컨텍스트 안에서 도메인 전문가·기획·개발이 **같은 용어로 같은 것을 가리킨다.** 그 용어가 그대로 클래스명·메서드명·이벤트명이 된다.

- 회의에서 "주문을 *확정*한다"고 말하면 코드에도 `order.confirm()`이 있어야 한다. `order.updateStatus(2)` 는 언어가 코드까지 내려오지 않은 신호다.
- 같은 단어라도 컨텍스트마다 뜻이 다르면 **다른 모델**이다. `ordering`의 "Product"(주문 시점 스냅샷)와 `catalog`의 "Product"(편집 가능한 상품 정보)는 같은 클래스로 묶지 않는다 → 이게 Bounded Context가 필요한 이유.
- 번역하지 말고 **용어를 그대로** 쓴다. 도메인 용어가 한국어 비즈니스 용어면 영어로 억지 번역하지 말고 합의된 영문 표기를 정해 일관되게 쓴다.

## 1.2 Subdomain (하위 도메인) — 문제 공간

비즈니스를 문제 영역으로 나눈 것. 어디에 힘을 쏟을지 결정하는 기준이다.

- **Core** — 경쟁 우위의 핵심. 직접·정성껏 모델링하고 가장 좋은 인력을 투입한다. DDD 전술 패턴을 가장 적극적으로 적용할 곳.
- **Supporting** — 필요하지만 차별화 요소는 아님. 적당히 견고하게.
- **Generic** — 이미 풀린 문제(인증, 결제 PG, 알림). 직접 만들지 말고 **사거나(SaaS) 가져다 쓴다.**

> 판단 기준: "이걸 우리가 남보다 잘해서 돈을 버는가?" → Core. "없으면 안 되지만 잘해도 티 안 나는가?" → Supporting. "남이 만든 걸 써도 되는가?" → Generic.

## 1.3 Bounded Context (경계 컨텍스트) — 해법 공간

**하나의 모델이 일관되게 통하는 명시적 경계.** 그 안에서 모든 용어는 정확히 한 가지 뜻을 가진다. 보통 하나의 마이크로서비스 또는 (모놀리식이면) 하나의 최상위 모듈/패키지 묶음에 대응한다.

- Subdomain(문제)과 Bounded Context(해법)는 이상적으로 1:1이지만 항상 그렇진 않다. 출발점은 "용어의 의미가 달라지는 지점"에서 선을 긋는 것.
- 한 컨텍스트 안의 모델은 외부 컨텍스트 모델을 직접 알지 않는다. 연동은 1.4의 매핑 패턴으로 명시적으로 한다.
- 헥사고날 멀티모듈에서 컨텍스트 경계를 잡는 법 → [[clean-architecture]].

## 1.4 Context Mapping (컨텍스트 매핑)

컨텍스트 사이 관계를 명시한다. **특히 다른 팀/외부 시스템 모델이 우리 핵심 도메인에 새어 들어오지 않게 하는 것**이 핵심이다. 대표적으로 외부 모델을 우리 언어로 번역하는 **Anticorruption Layer(ACL)** 가 가장 자주 쓰인다.

패턴 종류(Partnership, Shared Kernel, Customer/Supplier, Conformist, ACL, Open Host Service, Published Language, Separate Ways)와 각각의 선택 기준·코틀린 적용은 → `references/strategic-design.md`.

---

# Part 2. 전술적 모델링 (빌딩블록: 무엇으로 만들지)

전략으로 컨텍스트를 정했으면, 그 안의 개념들을 빌딩블록으로 모델링한다.

## 2.1 가장 먼저 던지는 질문: Entity냐 Value Object냐

이 구분이 전술 설계의 출발점이다. **"식별자로 추적해야 하는, 시간에 따라 변하는 무언가인가?"**

```
이 개념을…
├─ "그것이 무엇인지(값)"로만 구분하면 충분한가?
│   예: 돈 1000원은 어떤 1000원이든 같다, 이메일 주소, 좌표, 기간
│   → Value Object (식별자 없음, 불변, 값으로 동등성 비교)
│
└─ "같은 것이 시간이 지나며 상태가 변해도 동일한 그것인가"를 추적해야 하는가?
    예: 회원은 이름이 바뀌어도 같은 회원, 주문은 상태가 변해도 같은 주문
    → Entity (식별자 있음, 가변, ID로 동등성 비교)
```

- **고민되면 VO를 우선** 검토한다. VO는 불변·부작용 없음·자가검증이라 다루기 쉽고 버그가 적다. 원시값(String, Long, Int)을 그대로 들고 다니는 곳은 대부분 VO로 포장할 후보다.
- VO/Entity를 **코틀린으로 구현하는 법**(data class, init 검증, 원시값 포장, 일급 컬렉션)은 [[code-impl]]. 여기서는 "무엇을 VO로 볼지"만 판단한다.

VO·Entity 모델링 시 흔한 함정과 예제 → `references/tactical-patterns.md`.

## 2.2 Aggregate & Aggregate Root — 전술 설계의 심장

**Aggregate**는 함께 변경되어야 일관성이 유지되는 Entity/VO의 묶음이다. **Aggregate Root**는 그 묶음의 유일한 입구다. 외부는 루트만 참조하고, 내부 객체는 루트를 통해서만 만진다.

DDD에서 가장 실수가 많고 영향이 큰 결정이 **애그리거트 경계**다. 다음 4가지 규칙을 기준으로 잡는다 (Vaughn Vernon, *Effective Aggregate Design*):

1. **진짜 불변조건(invariant)을 트랜잭션 경계로 모델링한다.** "이 규칙은 반드시 즉시·원자적으로 지켜져야 한다"는 것만 한 애그리거트로 묶는다. "주문 총액은 항상 라인아이템 합과 같다" 같은 게 불변조건. 단지 "같이 보여서" 묶지 않는다.
2. **애그리거트는 작게 설계한다.** 기본형은 *루트 엔티티 1개 + 딸린 VO들*. 컬렉션을 무한정 안에 넣으면(예: 한 고객 안에 주문 1만 건) 로딩·동시성·락에서 무너진다. 의심되면 쪼갠다.
3. **다른 애그리거트는 ID(식별자)로 참조한다.** 객체 참조로 물지 않는다. `Order`가 `Customer` 객체를 직접 들지 말고 `CustomerId`를 든다. 이는 경계를 또렷하게 하고, 한 트랜잭션이 여러 애그리거트를 수정하려는 유혹을 끊는다.
4. **경계 밖은 결과적 일관성(eventual consistency)으로 맞춘다.** **한 트랜잭션에서는 하나의 애그리거트만 수정한다.** 다른 애그리거트를 바꿔야 하면 Domain Event를 발행해 비동기로 반영한다.

> 한 트랜잭션 = 하나의 애그리거트. 이 한 줄이 경계 설계의 리트머스다. "이 유스케이스에서 두 애그리거트를 같이 저장해야 한다"면, 경계가 틀렸거나 이벤트로 나눌 지점이다.

규칙별 상세 근거·안티패턴·코틀린 예제 → `references/tactical-patterns.md` (Aggregate 절).

## 2.3 Repository — 애그리거트당 하나

영속성에서 애그리거트를 **통째로** 저장·조회하는 컬렉션 같은 인터페이스. **Aggregate Root당 Repository 하나**다. 내부 객체용 Repository는 만들지 않는다(루트를 통해서만 접근하므로).

- 헥사고날에서 Repository 인터페이스는 **도메인 레이어의 포트**, 구현체는 **인프라 어댑터**다. 포트 인터페이스 규칙 → [[code-impl]], 배치 → [[clean-architecture]].
- Repository는 비즈니스 로직을 담지 않는다(저장/조회 + 도메인 변환만). 이것도 code-impl의 규칙과 일치.

## 2.4 Domain Service — 한 엔티티에 속하지 않는 도메인 로직

어떤 비즈니스 로직이 **특정 엔티티/VO 하나에 자연스럽게 안 붙고**, 여러 애그리거트를 가로지르거나 도메인 개념 자체가 "행위"일 때 Domain Service로 둔다.

- 예: 두 계좌 간 이체(어느 한 계좌의 메서드도 아님), 여러 정책을 조합한 가격 산정.
- **남용 주의**: 엔티티에 둘 수 있는 로직을 습관적으로 서비스로 빼면 도메인이 빈혈(anemic)해진다. "이 로직이 정말 어느 객체의 것도 아닌가?"를 먼저 묻는다. 기본은 엔티티/VO에 행위를 부여하는 것([[code-impl]]).
- Domain Service ≠ Application Service. 아래 2.7 참조.

## 2.5 Domain Event — 도메인에서 일어난 사실

도메인에서 일어난 **의미 있는 사건**을 과거형으로 표현한 객체(`OrderPlaced`, `PaymentCompleted`). 애그리거트·컨텍스트 간 결합을 끊고(2.2의 규칙 4), 결과적 일관성을 구현하는 수단이다.

- 이름은 **과거 시제**. 이벤트는 이미 일어난 사실이지 명령이 아니다.
- 이벤트에는 그 시점에 필요한 데이터(주로 ID와 핵심 값)를 담는다. 다른 애그리거트 객체 전체를 싣지 않는다.
- Spring에서는 `ApplicationEventPublisher` + `@TransactionalEventListener`(또는 메시지 브로커)로 구현. 예제 → `references/tactical-patterns.md`.

## 2.6 Factory — 복잡한 생성 캡슐화

애그리거트/VO 생성이 단순 생성자로 안 끝나고 **불변조건 검증·조립이 필요할 때** 팩토리로 감춘다. 코틀린에서는 보통 `companion object`의 정적 팩토리 메서드(`Order.place(...)`)로 둔다. 팩토리 메서드 컨벤션 → [[code-impl]].

## 2.7 Application Service — 유스케이스 조합 (= "Service는 조합만")

유스케이스 한 건을 **조율**한다: 트랜잭션 열기 → 애그리거트 로드 → 도메인 메서드 호출 → 저장 → (필요시) 이벤트 발행. **여기에는 비즈니스 로직이 없다.**

이것이 [[code-impl]]의 1번 규칙 **"Service는 조합만 담당"** 과 정확히 같은 것이다. 진짜 규칙은 Aggregate/Entity/VO/Domain Service에 있고, Application Service는 그것들을 엮을 뿐이다. Service 안에 `if/when` 분기·계산이 보이면 도메인 쪽으로 내려야 한다는 신호다.

```
Application Service  →  "무엇을 하는지"만 보임 (orchestration)
Domain (Aggregate/Entity/VO/Domain Service)  →  "어떻게 하는지" (business rules)
```

---

# Part 3. 헥사고날 구조에 얹기 (요약)

전술 빌딩블록이 [[clean-architecture]] 레이어에 어떻게 떨어지는지:

| DDD 빌딩블록 | 헥사고날 위치 |
|---|---|
| Aggregate, Entity, VO, Domain Service, Domain Event, Factory | domain (core) — 프레임워크 독립 |
| Repository **인터페이스(포트)**, 이벤트 발행 포트 | domain (port) |
| Application Service (유스케이스) | application |
| Repository **구현**, ACL 구현, 이벤트 발행 어댑터 | infrastructure |
| Controller (요청→유스케이스 호출) | boot |

정확한 모듈·패키지 명명과 배치 결정은 [[clean-architecture]]를 따른다. 이 표는 다리만 놓는다.

---

# 작업 순서 (새 도메인을 설계할 때)

1. **언어부터.** 도메인 용어를 모은다(Ubiquitous Language). 같은 단어가 다른 뜻으로 쓰이는 지점을 찾는다 → 컨텍스트 분리 후보.
2. **컨텍스트와 경계.** Subdomain(Core/Supporting/Generic)을 분류하고 Bounded Context를 긋는다. Core에 공을 들인다.
3. **불변조건 식별.** "반드시 즉시 지켜져야 하는 규칙"을 적는다 → 애그리거트 경계의 씨앗(2.2 규칙 1).
4. **애그리거트 설계.** 4규칙으로 경계를 잡는다. 작게, ID 참조로, 한 트랜잭션 한 애그리거트.
5. **빌딩블록 배정.** 각 개념을 Entity/VO/Domain Service/Event로 모델링한다(2.1~2.5).
6. **유스케이스 조립.** Application Service로 엮는다(2.7). 로직이 새어나오면 도메인으로 되돌린다.
7. **구현·배치는 위임.** 코딩은 [[code-impl]], 배치는 [[clean-architecture]], 테스트는 [[kotest-writing]].

막히거나 패턴이 헷갈리면 해당 절에서 가리킨 `references/` 문서를 Read한다.

---

# 참조 문서

- `references/strategic-design.md` — Bounded Context 식별 휴리스틱, Context Mapping 9가지 패턴별 선택 기준과 ACL 코틀린 예제.
- `references/tactical-patterns.md` — Entity/VO/Aggregate/Repository/Domain Service/Event/Factory 각각의 상세 규칙, 안티패턴, Kotlin + Spring 예제. Aggregate 4규칙 심화 포함.
