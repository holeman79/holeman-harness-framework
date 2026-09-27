---
name: code-impl
description: "Kotlin 코드 구현 시 따라야 하는 OOP 원칙과 패턴 가이드. 도메인 객체 행위 부여, 원시값 포장(Value Object), 일급 컬렉션, 디미터 법칙, 포트 인터페이스 규칙, 팩토리 메서드를 포함한다(DB 접근·성능 규칙은 `db-access` 스킬). 코드를 작성하거나 수정할 때, 특히 도메인 모델, 서비스, 포트 인터페이스를 다룰 때 항상 참조해야 한다."
---

# 코드 구현 규칙 (Code Implementation Rules)

코드를 작성하거나 수정할 때 반드시 따라야 하는 OOP 원칙과 구현 패턴을 정의한다. **번호가 작을수록 우선순위가 높다.**

> 규칙은 이 문서만으로 적용 가능하다. 구체 코드 템플릿이 필요하면(구현이 까다롭거나 패턴이 헷갈릴 때) 같은 폴더의 `examples.md`에서 해당 번호 섹션을 Read한다.

---

## 0. ⚠️ 규정 없는 상황 = 임의 판단 금지 (선례 우선)

이 스킬·clean-architecture(·있으면 scaffold-backend)가 다루지 않는 상황(새 트랜잭션 방식, 캐싱, 비동기, 이벤트, 락 등 기술 패턴 선택)을 만나면, 일반 베스트 프랙티스 지식으로 빈틈을 메우지 않는다.

1. 레퍼런스 프로젝트(`~/.claude/rules/` 개인 층에 지정돼 있으면 그 저장소, 없으면 현재 저장소의 기존 코드)에서 같은 상황의 선례를 grep으로 찾는다.
2. 선례가 있으면 그대로 따른다.
3. 선례가 없으면 **구현을 멈추고 사용자에게 묻는다.** 성능·안전성 "추정"은 표준 이탈 사유가 되지 않는다 — 실측 근거가 있어도 도입 전에 먼저 논의한다.

> 배경: 각 조항이 생긴 사고는 [references/incidents.md](references/incidents.md) 에 모았다.

---

## 1. ⚠️ Service는 조합만 담당 — 비즈니스 로직 금지

Service 클래스는 비즈니스 로직을 직접 구현하지 않는다. 도메인 객체/컴포넌트를 **조합(orchestrate)**하는 역할만 한다.

- BAD: Service 안에서 파일 경로 생성, 썸네일 변환, 조건 분기 등 로직을 직접 수행
- GOOD: `processor.process()` → `NewPhoto.create()` → `repository.save()` 처럼 위임만
- **판단 기준**: Service 메서드를 읽었을 때 "무엇을 하는지"만 보여야 한다. "어떻게 하는지"가 보이면 도메인 컴포넌트(@Component)로 추출한다.
- **⚠️ 단, 포트를 순차 호출해 결과를 조립하는 것은 "조합"이다 — 로직이 아니다.** 포트를 여러 개 부르든, 결과를 일급 컬렉션으로 감싸든, 도메인의 `combineWith(...)`에 넘기든, **분기가 없으면 Service에 그대로 둔다.** 조회 조합을 `XxxFinder` 류 `@Component`로 빼지 않는다 — Service가 포트 위임만 하는 껍데기가 되고, 새 유스케이스마다 컴포넌트가 하나씩 늘어난다.
  - 별도 컴포넌트가 정당한 경우는 **분기·정책이 있을 때뿐**이다: 캐시 폴백, upsert 라우팅, 상태별 처리, 사전 검증(§1-1).
  - 기준 레퍼런스 meet-again: `CommentQueryService`는 **포트 4개·호출 6회·일급 컬렉션 5개 조립**을 Service 안에서 한다. 프로젝트 전체의 유일한 Finder인 `PointProductWithDiscountFinder`는 **캐시 폴백 분기**(`findAllFromCache() ?: loadAllFromDbAndCache()`)를 담고 있다 — 그게 기준선이다.
- **⚠️ 분기 전면 금지(엄격)**: Service 메서드에 `if`/`when`/분기성 `?:`/early-return이 **하나라도** 보이면 위반이다. 개수 기준 없음 — 1개도 안 된다.
  - 조회-후-분기를 담은 `private fun` 헬퍼(예: upsert의 "있으면 갱신, 없으면 신규 저장")도 Service 안에 두면 동일 위반. 헬퍼로 숨기는 게 아니라 **`@Component`로 추출**한다(예: `LeadUpserter`). 분기가 컴포넌트로 나가야 다른 유스케이스에서 재활용된다.
  - 추출한 컴포넌트가 Repository 포트를 의존하는 것은 허용 (§1-1 Validator와 동일 패턴).
  - **위치는 `domain/` 패키지** — 이 컴포넌트는 Domain Service라 `application/`(Service 전용)에 두지 않는다. Validator와 동일 배치 ([[clean-architecture]] §3 표 참조).
  - 빈 컬렉션 early-return(`if (list.isEmpty()) return emptyList()`) 금지 — `map`이 빈 목록을 자연 처리하게 둔다. nullable 결과는 `?: emptyList()` 대신 `.orEmpty()`로 흡수한다(분기 아님). ⚠️ **DAO 의 벌크 조회 가드는 예외이며 오히려 필수다 — `db-access` 스킬 §4 참조** (빈 목록을 포트에 그대로 넘기고 DAO 가 막는다).
- **⚠️ 포트 한 줄 위임을 `private fun` 으로 감싸지 않는다** — `private fun findX(a) = port.findX(a)` 처럼 본문이 포트 호출 하나뿐인 헬퍼는 이름이 호출 대상보다 새 정보를 주지 않는 **무의미한 간접층**이다. 호출부에서 포트를 직접 부른다.
  - 특히 **가드·분기·변환을 걷어내는 수정 뒤에 껍데기로 남은 헬퍼**를 같은 수정에서 인라인한다. 가드를 지우면 헬퍼가 존재할 이유도 같이 사라진다. 헬퍼 위에 "가드는 DAO 가 맡는다" 류 주석을 남기는 것도 금지 — 없어진 코드를 설명하는 주석이다(§17).
- Service는 포트와 도메인 컴포넌트만 의존, 다른 Service 참조 금지
- **Repository(포트 구현체)도 비즈니스 로직 금지** — DAO 호출 + `toDomain()` 변환만 담당. 조건 분기·데이터 가공·검증 로직 금지
- → 코드 예시: `examples.md` § 1

### 1-1. ⚠️ 생성/수정 전 검증은 Validator로 분리

Service의 Command 메서드에서 **여러 저장소를 조회해 수행하는 사전 검증**(중복 체크, 참조 엔티티 존재/소유권 확인, 상태 검증 등)은 Service에 두지 않고 **`XxxValidator` 도메인 컴포넌트**(`@Component`)로 분리한다.

- BAD: Service가 직접 `findOne`/`exists`로 조회하고 `if (...) throw`로 분기
- GOOD: `xxxValidator.validate(newXxx)` 한 줄로 위임
- **판단 기준**: Command 메서드에 `if (...) throw` 또는 조회-후-분기가 2개 이상이면 Validator로 분리 대상
- **⚠️ 적용 범위 주의**: 이 조항(과 "2개 이상" 기준)은 **사전 검증에만** 적용된다. 검증이 아닌 분기(upsert 라우팅, 상태별 처리 분기 등)는 § 1의 분기 전면 금지에 따라 **개수와 무관하게** Service에 둘 수 없다 — § 1-1을 근거로 "1개라서 괜찮다"고 통과시키지 말 것.
- → 코드 예시: `examples.md` § 1-1

### 1-2. ⚠️ `@Transactional`은 Service 경계에만 — Repository 금지

트랜잭션 경계는 **Application Service의 책임**이다. Repository(포트 구현체)나 DAO에는 `@Transactional`을 절대 붙이지 않는다.

- 이유: 트랜잭션은 "여러 DB 연산을 하나의 비즈니스 단위로 묶는 결정"이고 그 권한은 유스케이스를 조립하는 Service에 있다. Repository에 붙이면 경계가 인프라로 새고, 한 Service가 여러 Repository를 호출할 때 각자 별도 트랜잭션이 되어 정합성이 깨진다.
- 단순 쓰기 메서드: 메서드 단위 `@Transactional` / 읽기 전용 Service: 클래스 단위 `@Transactional(readOnly = true)` / Repository 구현체: 금지
- **self-invocation 주의**: 같은 클래스 내 `this.method()` 호출은 프록시를 안 거쳐 `@Transactional`이 무효 — 우회 트릭 금지, 대응 패턴은 `examples.md` § 1-2
- **⚠️ 기본은 선언적 방식**: 트랜잭션은 `@Transactional` 애노테이션으로 건다(CommandService 클래스 단위 — clean-architecture 스킬 참조. 기준 레퍼런스 meet-again은 전부 이 방식).
- **예외 — 느린 외부 호출이 끼는 유스케이스만 `TransactionTemplate` 허용**: LLM·외부 API 호출(수 초)이 같은 유스케이스 안에 있으면 클래스 단위 `@Transactional`이 그 호출까지 트랜잭션에 가둬 DB 커넥션을 수 초씩 점유한다 → 이 경우에 한해 호출은 트랜잭션 밖에 두고 **영속화 블록만** `transactionTemplate.execute { }`로 묶는다. 승인된 사례: LLM 추출을 끼운 명령 서비스. 이 상황 외에는 프로그래매틱 API 금지이며, 새 예외는 § 0에 따라 사용자 승인 필요.
- → 코드 예시: `examples.md` § 1-2

## 2. 도메인 객체에 행위 부여

외부에서 getter로 꺼내서 판단하지 말고, 객체 스스로 판단/행동하게 한다.

- BAD: `if (target.name == targetInfo.targetName && target.gender == targetInfo.targetGender)`
- GOOD: `target.matchesNameAndGender(name, gender)`

- **enum의 상수별 1:1 고정 매핑은 생성자 프로퍼티로**: `when(this)` 파생 함수 대신 `enum class OrganizationType(val headTitle: String) { DIVISION("본부장"), ... }`. 값이 상수 선언 옆에 붙고 신규 상수 시 값 제공이 컴파일로 강제된다. when 함수는 매핑이 파라미터/맥락에 따라 달라질 때만 (예: `Position.displayName(organizationType)`).

### 2-1. ⚠️ 최소 가시성 — 내부 전용 멤버는 private

클래스/`object`의 함수·프로퍼티가 **그 타입 내부에서만 호출**되면 `private`로 선언한다. 다른 타입(production 코드)이 실제로 호출하는 멤버만 public으로 노출한다.

- **판단 기준**: "이 멤버를 production 코드의 **다른 타입**이 호출하는가?" → 아니오면 `private`. 헬퍼/술어(`isXxx`, `calcXxx`, `expiresAt` 같은 보조 계산)는 특히 점검 — public 메서드가 내부에서만 쓰면 private.
- **설계 변경으로 외부 호출자가 사라지면 visibility도 같이 좁힌다** (관성으로 public 방치 금지). 리팩터링 직후 "이제 내부에서만 쓰는데 public인 것"을 한 번에 훑는다.
- **테스트만 호출하는 멤버**는 가급적 private 유지 + 동작을 public 진입점으로 검증한다 (테스트 위해 visibility 열지 말 것). 단 의도적으로 공개하는 정책 상수 등은 예외.
- **예외**: § 4 일급 컬렉션의 `val data`는 `private` 금지(해당 규칙이 우선).

## 3. 원시값 포장 (Value Object)

도메인에서 의미 있는 값은 Value Object로 감싼다. `init`에서 유효성 검증을 포함한다.

- 예: `Email(value)`, `FourDigit(value)`, `Year(value)`

## 4. 일급 컬렉션

**도메인 행위가 있는 경우에만** 컬렉션을 감싸는 도메인 객체를 만든다. 행위 없이 감싸기만 하면 안 된다.

- 멤버 변수명은 `val data`로 통일, `private` 금지
- DAO는 `List<Entity>` 반환 → Repository는 `List<DomainObject>` 반환 → Service에서 일급 컬렉션으로 감쌈
- `companion object` 팩토리 메서드로 생성 의도를 드러냄

### 4-1. 명명 규칙: 복수형 우선, "복수의 복수"일 때만 Book/Catalog/Registry

일급 컬렉션 이름은 단일 도메인 객체의 **단순 복수형**으로 만든다. `Book`/`Catalog`/`Registry`/`Ledger`는 **컬렉션의 컬렉션**일 때만 사용한다.

- GOOD: `Holding` → `Holdings`, `Candle` → `Candles`
- GOOD: `AccountHoldingsBook` (`AccountHoldings`가 이미 컬렉션이라 한 번 더 묶을 때만 `Book`)
- BAD: `CandleChartBook` (단수 `CandleChart`에 `Book` → 그냥 `CandleCharts`)
- 변수명도 타입을 따라간다 (`CandleCharts` 타입 → 변수 `charts`)
- → 전체 매핑 표: `examples.md` § 4-1

## 5. 디미터 법칙

직접 협력하는 객체에게만 메시지를 보낸다. `a.b.c.doSomething()` 체이닝 금지.

- BAD: `member.phoneNumber.middleNumber`
- GOOD: `Target.create(member)` 후 target 사용

## 6. 포트(Port) 인터페이스 규칙

- 파라미터/반환 타입은 **도메인 객체** 사용
- 일급 컬렉션은 포트 반환 타입으로 사용하지 않음 → `List<DomainObject>` 반환
- 단건 조회는 **non-null 반환**, 없으면 Repository 구현체에서 예외. nullable이 필요하면 `OrNull` 접미사
- BAD: Service에서 `?: throw EntityNotFoundException(...)` — GOOD: Repository 구현체에서 예외

### 6-1. ⚠️ 도메인 메서드 시그니처에 Port를 받지 마 — 데이터만

도메인 객체·일급 컬렉션·Plan/Result 같은 **데이터 캐리어**의 메서드 시그니처에 Repository/Client 같은 port를 매개변수로 받지 않는다. port 호출은 **Service의 책임**이고, 도메인 메서드는 이미 조회된 **데이터(List/Map/VO)**만 받는다.

- 이유: port를 도메인 시그니처에 끌어들이면 도메인이 인프라 호출의 시점·순서·트랜잭션 경계에 결합되고, 단위 테스트가 `mockk(repo)`를 들고 다녀야 하며 "데이터 결정"과 "영속화"가 도메인 안에서 섞인다.
- BAD: `overseasHoldings.buildViews(quoteClient, fxRateClient)` — 도메인이 port 호출
- GOOD: Service가 port로 데이터 수집 → `overseasHoldings.buildViews(quotes, fxRates)`
- **Plan/Result에도 동일**: `XxxPlan.applyTo(repo, repo2)` 금지. Plan은 순수 데이터만 보유, Service가 그 데이터로 repo를 직접 호출
- **위반 수정**: 도메인 시그니처를 데이터로 바꾸고 port 호출을 Service로 끌어올린다 ("repo로 데이터 수집 → domain.method(data) → repo로 영속화")
- → 코드 예시: `examples.md` § 6-1

## 7. 팩토리 메서드

복잡한 객체 생성은 `companion object`의 팩토리 메서드로 의도를 드러낸다. **반드시 자기 자신의 단일 인스턴스를 반환**. `List<T>` 반환은 팩토리가 아니라 일급 컬렉션의 책임이다.

## 8. DAO → Entity → Domain 변환

- QueryDao는 `List<XxxEntity>` 또는 `XxxEntity?` 반환
- Entity는 `toDomain()` 메서드와 `companion object`의 `from(row: ResultRow)` 팩토리 제공
- Repository 구현체에서 `entity.toDomain()` 호출

## 9. 하드코딩 지양

매직 넘버/스트링 금지. 상수로 추출하거나 파라미터로 주입받는다(OCP — 값을 클래스에 박으면 수정에 닫히지 못한다).

- **상수**: 거의 안 바뀌는 값 (전화번호 자릿수, 비밀번호 최소 길이)
- **파라미터**: 운영 중 변경 가능한 값 (만료일, 페이지 크기)
- **Bean Validation**: `message`/`regexp`도 하드코딩 금지 → `ValidationMessages`, `ValidationPatterns` 상수 사용
- **반환 타입**: `Pair`, `Triple`, `Map<Long, Int>` 금지 → 의도를 드러내는 도메인 객체 사용

## 10. Api(Controller) 규칙

- Api는 **Service만** 의존. Repository, 인프라 컴포넌트 직접 접근 금지
- 요청 파싱 → Service 호출 → 응답 반환만 담당

## 11. 메서드 네이밍

- 파라미터로 유추 가능한 조건은 메서드명에 반복하지 않는다 (`find`, `findOne`, `exists`, `delete`, `count` 등 모든 조회/존재/삭제/집계 메서드 동일)
  - 나쁜 예: `existsByTargetInfoId(targetInfoId: Long)`, `deleteByMemberId(memberId: Long)`
  - 좋은 예: `exists(targetInfoId: Long)`, `delete(memberId: Long)`
- 단건 조회: `findOne`, 복수 조회: `find`로 구분
- 같은 타입 파라미터로 **다른 조건**이 필요할 때만 `findByXxx`, `existsByXxx` 등 접미사 허용 (오버로드 구분 목적)

## 12. RESTful URL 설계

- URL은 **명사(리소스)**, 행위는 **HTTP 메서드**로 표현. URL에 동사 금지
- 리소스명은 **복수형**, **kebab-case** 사용
- 계층 관계는 URL 경로로 표현 (2단계까지만 중첩)
  - ⭐ **예외 — 소유 사슬(ownership chain)이 곧 조회 조건일 때는 그 사슬을 경로로 표현한다.**
    부모를 쿼리 파라미터로 내리면 「이 자식이 저 부모의 것인가」를 서비스의 `if` 로 확인하게 되고(§1 위반),
    그 검사만큼 질의가 는다. 경로에 담으면 **조회 조건 하나로 닫히고 404 판정이 한 곳**에 남는다.
    조건: ① 각 단계가 실제 소유 관계다(임의 필터가 아니다) ② 사슬이 끊기면 **단일 404**다(어느 고리인지 안 알린다)
    ③ 필터·정렬·페이징은 여전히 쿼리 파라미터다.
    선례: `GET /api/campaigns/{uid}/link-tabs/{seq}/modules/{moduleId}/tabs/{tabId}/goods`
    (musinsa-clone #12-b② · 2026-09-02 사용자 승인 · 리뷰 Q2). 이 예외를 쓰면 **그 근거를 KDoc 한 줄로 남긴다.**
- 필터링/정렬/페이징은 쿼리 파라미터로
- POST → 201 Created, GET → 200 OK, PATCH → 200 OK, DELETE → 200/204

## 13. 설정 파일 배치

각 인프라 모듈의 설정(`application-{profile}.yml`)은 **해당 모듈의 `src/main/resources/config/`**에 둔다. boot 모듈에 모든 설정을 몰아넣지 않는다.

- 프로필별(`local`/`test`/`prod`) 설정은 각 모듈의 `config/application-{profile}.yml`에 배치
- boot 모듈 `application.yml`엔 `spring.profiles.active`와 Spring 공통 설정(multipart 등)만
- 테스트 설정도 해당 모듈에 둔다
- → 디렉토리 예시: `examples.md` § 13

## 14. 로깅 규칙

### 14-1. AppLogger 사용

`org.slf4j.LoggerFactory` 직접 사용 금지. **프로젝트의 AppLogger**를 import하여 사용한다 (패키지는 프로젝트마다 다름 — 예: `com.example.app.logger`).

- `logger`는 top-level val 싱글톤이므로 별도 선언 없이 import만 하면 됨
- 람다 기반 API(`logger.info { }`, `logger.warn { }`, `logger.error { }`)로 메시지를 지연 평가

### 14-2. ⚠️ 로그 함부로 찍지 말 것

**에러 로그**와 **반드시 남겨야 하는 로그** 외에는 추가 금지.

- **추가해도 되는 로그**: `error`(예외 핸들링, 외부 시스템 호출 실패/타임아웃) / `warn`(retry, fallback, 데이터 불일치, 보안 이벤트) / 사용자가 명시 요청한 로그
- **추가 금지**: Service 정상 흐름의 audit `info`(create/update/delete 성공 로깅) / "참고용" 디버깅 `info`·`debug` / 리뷰에서 "로깅 부재" 지적받았다고 반사적으로 추가 (기준 외엔 push back)
- **판단 기준**: "이 로그가 없으면 운영에서 곤란해지는가?" 답이 NO면 추가하지 않는다

## 15. (db-access 스킬로 분리 — 번호는 다른 문서가 인용해 비워 둔다)

## 16. 객체 관계 — is-a와 has-a 구분

기존 객체 필드를 그대로 복사하지 않는다. 필드 3개 이상 복사하면 has-a(참조)를 사용한다.

- BAD: `PostSummary(id, title, content, likes, ...)` — Post 필드 전부 복사
- GOOD: `PostWithAuthor(val post: Post, val nickname: String)` — Post를 참조

## 17. ⚠️ 주석 최소주의 — 코드로 말하고, 주석은 최후 수단

좋은 코드는 코드만 보고도 이해된다(기준 레퍼런스: meet-again 서비스들은 주석 0줄). 주석은 **코드만 봐서는 절대 알 수 없는 정보**가 있을 때만, 가능하면 1줄로 단다.

- **기본값은 "주석 없음"**: 설명하고 싶은 게 생기면 먼저 이름·구조로 표현한다(개명, 메서드 추출, 상수화). 클래스/메서드 KDoc, `@param`/`@return`, 서술형 인라인 주석을 습관적으로 쓰지 않는다.
- **허용 (코드가 말할 수 없는 것만)**:
  - **WHY**: 비자명한 결정의 근거 — 외부 시스템 제약·계약(예: "Keycloak 24+는 미선언 속성을 버림"), 컨벤션 이탈 근거(TransactionTemplate §1-2 예외), 버그/성능 우회 근거, 도메인 계약 출처
  - **경고**: 잘못 쓰기 쉬운 함정·부팅 제약(예: self-invocation 시 `@Transactional` 무효, `@Lazy`가 지키는 순환 제약)
  - **공개 계약**: 외부 소비자가 있는 API·라이브러리의 사용 계약
- **금지**:
  - **코드 재진술**: 이름·시그니처가 이미 말하는 내용 (`fun findOrganizations()` 위의 "조직을 조회한다", "이 클래스는 X를 오케스트레이션한다")
  - **의무적 KDoc**: Service·Component에 흐름 요약(① → ② → ③) 서술 — 흐름은 본문 코드가 보여준다
  - **이력·변경 사유**: "리뷰 반영", "~에서 이동", 없어진 코드를 설명하는 주석 — 커밋 메시지/MR의 몫
  - **리뷰어 향 설명**: 변경의 정당화("~라서 이렇게 수정")
- **테스트**: 테스트명이 시나리오를 설명하므로 서술형 주석 금지. 프레임워크 함정 1줄만 허용.
- **판단 기준**: "이 주석을 지우면, 코드만 봐서는 알 수 없는 정보가 사라지는가?" — NO면 지운다. 리뷰에서 "문서화 부재" 지적을 반사적으로 수용하지 않는다. code-reviewer도 같은 기준으로 초과 주석을 위반으로 지적한다.

## 18. ⚠️ 클래스 네이밍 — 무의미한 제네릭 접미사 금지

`Result`/`Data`/`Info`/`Detail`/`Manager`/`Util`/`Helper` 같은 접미사로 도메인 개념을 뭉개지 않는다. 객체가 "무엇인지"를 이름이 직접 말해야 한다.

- BAD: `EmployeeProvisioningResult` — "프로비저닝의 결과"라는 포장지 이름
- GOOD: `EmployeeProvisioning` — 프로비저닝 실행 그 자체가 도메인 개념(REST 리소스 `POST /employee-provisionings`의 표현과 정렬)
- **REST 리소스와 정렬**: POST가 생성하는 리소스의 표현 클래스는 리소스명 그대로 (실행·주문·예약 같은 "행위의 명사화"도 리소스다)
- **허용되는 의미 접미사**: `XxxPlan`(적용 전 계산된 계획), `XxxOutcome`(개별 건의 귀결), `XxxProjection`(투영 산출물), API 계층의 `XxxRequest`/`XxxResponse` — 각각 고유 의미가 있을 때만
- **판단 기준**: 접미사를 떼도 뜻이 같으면 그 접미사는 소음이다 — 뗀 이름이 어색하면 개념 자체를 다시 명명한다

## 19. ⚠️ 래퍼류 타입의 구조 중복 — 두 번째 등장 시 공용 타입으로 승격

페이지/커서/결과 래퍼 같은 **범용 그릇 성격의 타입**(`XxxPage`, `XxxResult`, `XxxChunk` 류)을 새로 만들기 전, 같은 구조의 기존 타입이 이 프로젝트에 이미 있는지 grep으로 확인한다. 같은 구조 = 필드 이름을 가리면 서로 구별되지 않는 것 (원소 타입만 다르고 형태 동일).

- **첫 등장**: 유스케이스 전용 **구체 타입**으로 만든다 — 소비처가 1곳일 때 미리 제네릭화하지 않는다. 두 번째 소비처의 커서 타입·필드 요구를 모른 채 만든 공용 타입은 첫 소비처에 과적합된다 (사례: meet-again `CursorResult<T>`가 커서를 `Long`으로 고정해 ES `search_after`의 String 커서에 재사용 불가).
- **두 번째 등장**: 옆에 중복 타입을 추가하지 않는다. 기존 구체 타입과 함께 **제네릭 공용 타입으로 승격**하고(예: `IocSourcePage` + 신규 소비처 → `CursorPage<T>`), 도메인 공통 패키지(`domain/common` — [[clean-architecture]] 기준)로 옮긴 뒤 양쪽이 사용한다.
- 승격 없이 두 번째 같은 구조 타입을 추가하는 것은 위반이다. 리뷰(code-reviewer)에서도 새 래퍼류 타입이 보이면 기존 타입과의 구조 중복 여부를 대조한다.
