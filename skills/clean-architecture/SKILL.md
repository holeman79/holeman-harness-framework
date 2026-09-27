---
name: clean-architecture
description: "Kotlin + Spring Boot 백엔드를 멀티 모듈 헥사고날(포트-어댑터) 구조로 설계하기 위한 가이드. 모듈 분리 원칙(boot/domain/infrastructure/config), 모듈 간 의존 방향, 도메인별 패키지 컨벤션(application/domain/exception 및 port 하위 패키지), 어댑터 모듈의 패키지 미러링, 신규 프로젝트의 Gradle 멀티 모듈 셋업 단계, 새 기능을 추가할 때 클래스를 어느 모듈·어느 패키지에 둘지 결정하는 기준, Spring Batch 모듈의 Reader/Processor/Writer 가 무엇을 부를지를 다룬다. 신규 백엔드 프로젝트를 시작하거나, 기존 프로젝트에서 새 도메인/Service/Port/Adapter를 추가하거나, '어디에 둘지' 판단해야 할 때 반드시 이 스킬을 참조한다. code-impl이 '어떻게 짤지'를 다룬다면, 이 스킬은 '어떻게 모듈·패키지로 쪼개고 어디에 둘지'를 다룬다."
---


# Clean Architecture (Kotlin + Spring Boot 멀티 모듈 헥사고날)

이 스킬은 Kotlin + Spring Boot 백엔드를 **멀티 모듈 헥사고날(포트-어댑터) 구조**로 설계하기 위한 가이드다. 신규 프로젝트를 시작할 때든, 기존 프로젝트에 새 기능을 추가할 때든, "**어느 모듈·어느 패키지에 둘지**"의 답을 찾는 데 사용한다.

> 객체 설계 패턴(VO, 일급 컬렉션, 도메인 행위 부여 등)은 [[code-impl]]에서 다룬다. 이 스킬은 그 위 단계의 **모듈/레이어 경계**에 집중한다.

표기 규약:
- `{prefix}` — 프로젝트 약어 (예: 회사/서비스 약자, 보통 2~4자)
- `{group}` — 패키지 네임스페이스 (예: `com.acme.myservice`)
- `{domain}` — 비즈니스 도메인 이름 (예: `member`, `order`, `payment`)

---

## 1. 모듈 구조 (큰 그림)

```
{project-root}/
├── boot/                                # 실행 가능 Spring Boot 애플리케이션
│   ├── {prefix}-boot-web                # REST API 서버
│   └── {prefix}-boot-batch              # 배치 (필요 시)
│
├── domain/
│   └── {prefix}-domain-core             # 비즈니스 로직 (프레임워크 독립)
│
├── infrastructure/
│   ├── storage/                         # 영속화 어댑터
│   │   ├── {prefix}-db-core             # RDB (Exposed/JPA 등)
│   │   └── {prefix}-redis-core          # Redis (필요 시)
│   ├── client/                          # 외부 HTTP/REST API 클라이언트 (한 모듈 = 한 공급자)
│   │   ├── {prefix}-{vendor1}-client
│   │   └── {prefix}-{vendor2}-client
│   └── support/                         # 그 외 외부 시스템 어댑터 (한 모듈 = 한 시스템)
│       ├── {prefix}-jwt-core
│       ├── {prefix}-crypto-core
│       ├── {prefix}-sms-sender
│       ├── {prefix}-file-storage
│       └── {prefix}-payment-core
│
└── config/                              # 공통 설정 (필요 시)
    ├── {prefix}-config-yaml-importer
    └── {prefix}-config-logging
```

### 왜 이렇게 쪼개는가

| 분리 | 얻는 것 |
|------|---------|
| `boot` ↔ `domain` 분리 | 도메인이 Spring Web/Security/Boot 같은 무거운 의존성 없이도 컴파일/테스트 가능 |
| `boot` ↔ `infrastructure` 분리 (runtime-only) | Controller가 실수로 DAO/Entity를 import할 수 없음. 모듈 경계가 컴파일러로 강제됨 |
| 어댑터를 외부 시스템별로 잘게 분리 | 외부 시스템 교체(SMS 제공자 변경, 결제 PG 추가)가 한 모듈 안에서 닫힘 |
| `config` 분리 | 모든 모듈이 공유하는 yaml import/logging 설정을 중복 없이 재사용 |

### 모듈별 한 줄 정의

| 모듈 | 책임 | 허용되는 외부 의존 |
|------|------|---------------------|
| `boot/*-boot-web` | HTTP 입출력, 인증/인가, 예외 변환, 직렬화 | Spring Web/Security/Validation |
| `boot/*-boot-batch` | 배치 잡 정의(Reader/Processor/Writer) | Spring Batch |
| `domain/*-domain-core` | 도메인 모델, 비즈니스 규칙, 포트(인터페이스), Service 오케스트레이션 | ❌ Spring Boot Starter 금지. `spring-context`, `spring-tx`, `kotlin-logging` 정도까지만 |
| `infrastructure/storage/*` | 포트의 영속화 어댑터 (Entity/Table, DAO, Repository 구현) | Exposed/JPA, Spring Data Redis 등 |
| `infrastructure/client/*` | 포트의 외부 HTTP/REST API 어댑터 (공급자별 한 모듈) | WebClient/RestTemplate, 해당 SDK |
| `infrastructure/support/*` | 그 외 외부 시스템 어댑터 (JWT/SMS/Crypto/PG ...) | 해당 외부 라이브러리만 |
| `config/*` | YAML 로더, 로깅 등 횡단 설정 | 최소 |

**핵심 규칙**: `domain` 모듈은 `spring-boot-starter-*`를 의존하지 않는다. 그래야 도메인이 "프레임워크 없이도 살아남는" 상태가 유지된다.

### 배치 모듈 규칙 (`*-boot-batch`) — 배치 코드를 쓰거나 리뷰할 때 [references/batch.md](references/batch.md) 를 **반드시 Read**
- **Reader·Writer 는 domain 의 out-port 를 직접 부른다** — Service·UseCase 를 거치지 않고, Spring 기본 DB 리더(`JpaPagingItemReader`·`JdbcCursorItemReader` 등)로 DB 를 직접 읽지도 않는다(인프라는 `runtimeOnly` 라 컴파일도 안 된다).
- **비즈니스 규칙은 Processor 가 도메인 객체·도메인 컴포넌트(Calculator·Policy 등)를 불러 처리한다.** Processor·Writer 본문에 규칙을 직접 쓰지 않는다.
- **배치 모듈에 `@Service` 를 만들지 않는다.** 트랜잭션은 Spring Batch 청크가 연다.
- 대량 조회는 **키셋 out-port**(`findAfter(lastId, size)`), 저장은 **청크 일괄 out-port**(`saveAll(items)`) — 쿼리 형태는 [[db-access]].

---

## 2. 의존 방향

```
boot ──compile──▶ domain
boot ──runtime──▶ infrastructure          (어댑터 구현은 런타임에만 보임)
infrastructure ──compile──▶ domain         (포트 구현을 위해 인터페이스를 봄)
domain ──▶ (없음)                          (도메인은 어디에도 의존하지 않음)
```

### Gradle 의존 선언
boot 는 `implementation(domain-core)` + 어댑터 전부 `runtimeOnly`, infrastructure 는 `implementation(domain-core)`, domain 은 프로젝트 모듈 의존 없음(`spring-context`·`spring-tx`·로깅만). 선언 예는 [references/setup.md](references/setup.md).

**추가 규칙**:
- infrastructure 모듈끼리는 서로 의존하지 않는다. 두 어댑터가 같은 데이터를 다뤄야 하면, 도메인에 포트를 두고 양쪽이 그 포트를 의존한다
- `domain`은 외부 라이브러리 타입(Exposed `ResultRow`, Jackson `@JsonProperty`, JJWT `Claims` 등)을 절대 import하지 않는다

---

## 3. 도메인 모듈 내부 구조 (`*-domain-core`)

도메인별로 패키지를 먼저 나누고, 각 도메인 안에서 다시 layer로 나눈다.

```
{group}.domain.{domain}/
├── application/                     # Service (오케스트레이션 only)
│   ├── {Domain}CommandService.kt    # 쓰기 전용, 클래스 단위 @Transactional
│   ├── {Domain}QueryService.kt      # 읽기 전용, 클래스 단위 @Transactional(readOnly = true)
│   ※ Service 입출력 전용 DTO(구 application/command·result)는 만들지 않는다.
│     - 입력: Service 파라미터는 원시값/VO/도메인 타입으로 직접 받는다.
│       생성 요청은 domain/ 의 생성용 도메인 객체(New{Domain} 등)로 표현.
│       command 객체는 파라미터가 정말 많아 불가피할 때만 예외적으로 고려.
│     - 출력: 조회 조합 결과(교차 애그리거트 읽기 모델 포함)도 domain/ 에 두고,
│       Service는 domain 타입을 반환 → 화면 표현은 boot의 Response DTO가 담당.
├── domain/                          # 모델, 정책, 검증, Value Object, 도메인 컴포넌트
│   ├── {Domain}.kt                  # 애그리거트 루트
│   ├── New{Domain}.kt               # 생성용 도메인 객체
│   ├── {Domain}s.kt                 # 일급 컬렉션 (행위가 있을 때만)
│   ├── {Domain}Validator.kt         # @Component, 사전 검증
│   ├── {Domain}Upserter.kt          # @Component, Service에서 추출한 분기/도메인 서비스 (포트 의존 허용)
│   ├── port/                        # ⚠️ 포트(인터페이스). 어댑터가 구현
│   │   ├── {Domain}CommandRepository.kt
│   │   ├── {Domain}QueryRepository.kt
│   │   └── {ExternalSystem}.kt      # 영속화 외 외부 시스템 포트도 여기
│   └── {aggregate}/                 # 애그리거트가 2개 이상이면 애그리거트별 하위 패키지 (아래 "도메인 패키지가 비대해질 때")
│       ├── {Aggregate}.kt           # 그 애그리거트의 모델·정책·상태
│       └── port/                    # 그 애그리거트 전용 포트 — 루트 port/ 에는 공유 포트만 남긴다
└── exception/                       # 도메인 예외
    └── {Domain}NotFoundException.kt
```

### 어떤 클래스를 어디에 둘 것인가

| 클래스 종류 | 위치 |
|-------------|------|
| Command Service (쓰기 오케스트레이션) | `application/` 의 `{Domain}CommandService.kt` |
| Query Service (읽기 오케스트레이션) | `application/` 의 `{Domain}QueryService.kt` |
| Service 입력 | 파라미터(원시값/VO/도메인 타입)로 직접 — 입력 전용 DTO는 웬만하면 만들지 않는다 |
| Service 결과 (조회 조합/읽기 모델 포함) | `domain/` — 출력 전용 DTO 패키지를 만들지 않는다 |
| 애그리거트/엔티티 도메인 | `domain/` |
| Value Object | `domain/` (또는 하위 컨텍스트) |
| 생성용 객체 (`New{Domain}`) | `domain/` |
| 일급 컬렉션 (행위 있음) | `domain/` |
| Validator (`@Component`) | `domain/` |
| 도메인 정책/계산기 (`@Component`) | `domain/` |
| Service에서 추출한 분기 컴포넌트 (Upserter 류, `@Component`) | `domain/` — Domain Service. 포트 의존이 있어도 `application/`에 두지 않는다 ([[code-impl]] §1의 `LeadUpserter` 예시가 이 부류) |
| Port 인터페이스 | `domain/port/` — 단, 도메인 안에 하위 영역(애그리거트) 패키지가 있으면 **그 영역 전용 포트는 `{영역}/port/`**, 여러 영역이 함께 쓰는 공유 포트만 루트 `port/` |
| 도메인 예외 | `exception/` |

**도메인 패키지가 비대해질 때**: 새 도메인을 만들기 전에, 의미 있는 **하위 컨텍스트**로 분리할 수 있는지 먼저 검토한다. 예를 들어 결제 도메인이 잔액·지불·할인·이력 영역으로 나뉜다면 `payment/domain/{balance,approval,discount,history}/` 같이 한 도메인 안에서 응집을 유지한다.

**애그리거트 2개 이상 규칙**: 한 도메인(컨텍스트)에 애그리거트가 1개뿐이면 `domain/`을 평평하게 유지한다. 애그리거트가 **2개 이상이 되는 순간, 모든 애그리거트를 각자 하위 패키지로 내린다** — 한쪽만 내리는 비대칭(새 애그리거트만 하위 패키지, 기존 것은 루트에 방치)은 금지. 각 하위 패키지는 자기 모델·정책과 **전용 포트를 담는 `port/`** 를 갖는다.

- **루트에 남기는 것**: 여러 애그리거트가 함께 쓰는 공유 어휘(VO·enum·외부 게이트웨이 요청/응답 모델), 공유 포트, 두 애그리거트를 함께 만지는 조율자 컴포넌트뿐이다. 분류 기준은 실제 import 그래프 — **양쪽(또는 루트 공유물)에서 쓰이면 루트, 한쪽 전용이면 그 하위 패키지**.
- **하위 영역 간 의존은 단방향만**: 본질적으로 필요한 방향 하나만 허용하고 역방향 import는 금지한다. 단순 "상호 금지"가 아니라, 어느 방향이 본질적 의존인지 판정해 명시한다.
- 예 (care-market `payment`): `payment/domain/{payment,attempt}/` + 각자 `port/`. 대사(reconciliation)는 오취소 방지를 위해 결제 원장을 참조해야 하므로 `attempt → payment` 단방향 허용, `payment → attempt` 금지. `TossPaymentConfirmer`·`PaymentConfirmCompensator` 같은 두 애그리거트 조율자와 PG 어휘·`PaymentGateway` 공유 포트는 루트에 남는다. `payment/domain/payment/` 같은 이름 말더듬(stutter)은 수용한다 — 억지 대체 이름보다 자명함 우선.

### Service는 Command / Query로 분리한다 (필수)

한 도메인 `application/` 패키지에 읽기와 쓰기 메서드가 모두 있으면 **두 클래스로 쪼갠다**.

- `{Domain}CommandService` — 생성·수정·삭제 등 **쓰기 전용**. 클래스 단위 `@Transactional`
- `{Domain}QueryService` — 조회·검색 등 **읽기 전용**. 클래스 단위 `@Transactional(readOnly = true)`

**분리 신호**: 한 클래스에 클래스 단위 `@Transactional`을 걸고 일부 메서드만 `@Transactional(readOnly = true)`로 override하고 있다면, 그 시점에 쪼개라. 트랜잭션 의도가 메서드별로 갈리는 것 자체가 두 책임이 한 클래스에 섞여있다는 증거다.

**예외**: 한 도메인의 application에 읽기만 또는 쓰기만 존재할 때는 한 클래스로 둬도 된다. 단 클래스 이름에 의도를 박는다 — 읽기뿐이면 `{Domain}QueryService`, 쓰기뿐이면 `{Domain}CommandService`. `{Domain}Service` 같은 모호한 이름은 쓰지 않는다.

**선례 (이 레포)**: `OverseasHoldingCommandService` / `OverseasHoldingQueryService` — `holding`·`overseas` 등 신규 도메인은 모두 이 패턴.

> 트랜잭션 어노테이션 사용법(메서드 단위 vs 클래스 단위, self-invocation 회피 등)은 [[code-impl]] §트랜잭션 참조.

---

## 4. 어댑터 모듈 구조

### 4-1. 영속화 어댑터 (`*-db-core`, `*-redis-core`)

어댑터 모듈의 패키지는 **도메인 모듈의 패키지를 그대로 미러링**한다. 그래야 "{domain} 도메인의 영속화 코드는 어디 있나?"를 즉시 답할 수 있다.

도메인에 애그리거트 하위 패키지가 있으면(§3 "애그리거트 2개 이상 규칙") 어댑터도 같은 영역으로 나눈다: `{group}.domain.{domain}.{aggregate}.{repository,dao,entity}` — 예: `payment.attempt.dao.PaymentAttemptCommandDao`, `payment.payment.entity.PaymentEntity`. 영역이 레이어보다 바깥이다(응집 우선).

`{group}.domain.{domain}/{repository,dao,entity/table}` — 트리는 [references/structure.md](references/structure.md).

| 클래스 | 책임 |
|--------|------|
| Repository 구현체 | **포트 구현만**. read는 DAO 호출 후 `entity.toDomain()` 변환, write는 `Entity.fromDomain(domain)` 변환 후 DAO 호출. 비즈니스 로직, 조건 분기 금지 |
| DAO | 순수 DB 접근. **read**: Entity 또는 `List<Entity>` 반환. **write**: Entity 또는 `List<Entity>` 입력 (도메인 객체 직접 받지 않음 — 도메인 의존이 인프라 깊숙이 새는 것 방지) |
| Entity | DB row를 표현하는 데이터 클래스. `toDomain()` + `companion object` 의 `from(row: ResultRow)` (DB → Entity) + `fromDomain(domain)` (도메인 → Entity) 제공. 도메인↔DB 양방향 변환의 단일 책임 위치 |
| Table | 테이블 정의. **FK 제약조건은 사용하지 않는다** — PK와 필요한 INDEX만 |

**룰 요약**: 도메인 객체는 도메인 모듈 안에서만 자유롭게 흐른다. 인프라 모듈에 진입하는 즉시 Entity로 변환되고, 인프라 모듈을 떠나기 직전에 도메인 객체로 환원된다. DAO 시그니처에 도메인 객체가 등장하면 룰 위반 신호.

**클래스 명명 (전반 원칙)**: 클래스명에 `Port` / `Adapter` 라는 일반 패턴 단어는 쓰지 않는다.
- 도메인 포트는 **역할명**으로 (`*QueryRepository`, `*CommandRepository`, `SmsSender`, `PasswordEncryptor`, `*Client`)
- 어댑터 구현체는 **구현 기술/공급자 접두 + 역할명**으로 (`*CoreRepository`, `CoolSmsSender`, `BCryptPasswordEncryptor`)
- 같은 이름을 쓰면 import 충돌이 나므로 자연스럽게 어긋난다

### 4-2. 외부 HTTP/REST API 어댑터 (`*-{vendor}-client`)
공급자마다 한 모듈. 도메인 포트 `XxxClient`, 어댑터 `{Vendor}XxxCoreClient`. 상세는 [references/adapters.md](references/adapters.md).

### 4-3. 그 외 외부 시스템 어댑터 (`*-jwt-core`, `*-sms-sender`, ...)
한 모듈 = 한 외부 시스템 어댑터 + 그 모듈 전용 설정(`src/main/resources/config/`). 어댑터명은 기술/벤더 + 포트명(`CoolSmsSender`), `Adapter` 금지. 상세는 [references/adapters.md](references/adapters.md).

---

## 5. boot 모듈 구조 (`*-boot-web`)

패키지 트리(`config/`·`support/`·`domain.{domain}.api/{request,response}`)는 [references/structure.md](references/structure.md).

### Controller(Api) 규칙
- **Service만 의존**. Repository, Entity, DAO를 import하면 안 된다 (애초에 컴파일 타임에 보이지도 않아야 함 — §2의 runtimeOnly 규칙 덕분)
- 책임: 요청 파싱 → Service 호출 → 응답 변환. 로직 금지
- Request DTO에서 도메인 VO(`Email(...)` 등)를 직접 생성하지 않는다. Request/Command는 `String`을 받고, **도메인 모듈 안에서 VO로 변환**한다. VO 검증 실패가 web 예외 핸들러에 잘못 매핑되는 것을 막기 위함

### 목록/페이징 API 규칙 (2층 구조 — 첫 목록 API부터 적용)

목록 API 가 하나라도 생기면 [references/paging.md](references/paging.md) 를 **Read**. 요지: 컨트롤러마다 `@RequestParam(defaultValue=...)`·bare array 응답 금지 → domain `PageableSearchQuery`/`Page<T>` + boot `XxxSearchRequest`(Bean Validation) + envelope 응답.


---

## 6. 새 기능 추가 시 — 위치 결정 흐름

### Step 1. 어느 **도메인**인가?
- 기존 도메인 패키지에 들어맞으면 그곳에 둔다
- 새 도메인을 만드는 것은 마지막 선택. 기존 도메인의 **하위 컨텍스트**로 표현 가능한지 먼저 검토

### Step 2. 어느 **레이어**인가?

| 요구사항 | 위치 |
|---------|------|
| HTTP 엔드포인트가 필요하다 | `boot/*-boot-web` Api 추가 |
| 비즈니스 흐름을 묶는 Service 메서드 | `domain/.../application/` |
| 검증·계산·정책 같은 도메인 로직 | `domain/.../domain/` 의 도메인 객체 또는 `@Component` |
| 외부 시스템 호출(DB/Redis/SMS/...) 필요 | **domain 쪽 포트** 추가 → infrastructure 쪽 어댑터로 구현 |
| 배치 작업 | `boot/*-boot-batch` |

### Step 3. 외부 시스템이 필요하면 — Port-Adapter 패턴 적용

1. **포트 인터페이스를 도메인에 정의** — `domain.{domain}.domain.port.XxxRepository` (영속화가 아닌 외부 시스템도 동일)
   - 시그니처는 **도메인 타입**으로. 원시 타입/`ResultRow`/`Map` 금지
   - 단건은 non-null 반환, nullable이 필요하면 `OrNull` 접미사
2. **어댑터를 적절한 infrastructure 모듈에 구현**
   - RDB 영속화 → `*-db-core`
   - 캐시 → `*-redis-core`
   - 외부 HTTP/REST API(증권사·시세 등) → `infrastructure/client/*-{vendor}-client` (공급자별 한 모듈)
   - 그 외 외부 시스템(예: 이메일) → 새 `infrastructure/support/*-email-sender` 모듈을 만들고 boot의 `build.gradle.kts`에 `runtimeOnly`로 추가
3. Service는 포트만 의존한다. 어댑터 구현체를 직접 import하지 않는다 (DIP)

### Step 4. 검증 로직이 여러 저장소를 조회한다면 → Validator로 분리

Service의 Command 메서드에서 `if (...) throw ...` 또는 조회-후-분기가 2개 이상 있으면 `{Domain}Validator`(`@Component`)로 분리한다. ([[code-impl]] §1-1 참조)

### Step 5. 읽기와 쓰기가 같이 있으면 → Service를 Command/Query로 분리

`{Domain}CommandService` + `{Domain}QueryService` 두 클래스로 쪼개고, `@Transactional`은 클래스 단위로 일관되게 (Command=쓰기, Query=`readOnly = true`). 자세한 룰은 §3의 "Service는 Command/Query로 분리한다" 참조.

---

## 7. 신규 프로젝트 셋업 — 단계별
신규 프로젝트를 만들 때 [references/setup.md](references/setup.md) 를 **Read** — 골격 → 빈 모듈 → 수직 슬라이스 한 개 → 어댑터는 필요할 때.

---

## 8. 안티 패턴

| 안티 패턴 | 왜 문제인가 | 올바른 방향 |
|-----------|-------------|-------------|
| Controller가 DAO/Entity import | boot이 infrastructure를 컴파일 타임에 봄. 모듈 경계 무너짐 | Service → Port → Repository |
| Service가 다른 Service 호출 | 책임 경계 모호, 트랜잭션/순환 의존 위험 | Port와 도메인 컴포넌트만 의존 |
| 한 Service에 읽기+쓰기 메서드 혼재 (`{Domain}Service`에 `findAll()` + `create()` 등) | 트랜잭션 의도가 메서드별로 갈려 readOnly override가 생기고, 책임이 섞임 | `{Domain}CommandService` + `{Domain}QueryService`로 분리 |
| Repository 구현체에 if/분기 로직 | 비즈니스 로직이 어댑터 층에 새어 나옴 | DAO 호출 + `toDomain()`만 |
| `domain` 패키지에 `org.springframework.web.*` import | 도메인이 프레임워크에 종속됨 | DTO 변환은 boot/Controller 레벨에서 |
| Request DTO에서 도메인 VO 직접 생성 | VO 검증 실패가 boot 모듈에서 던져져 web 예외 핸들러가 도메인 의미를 모름 | Request/Command는 String, 도메인 모듈 안에서 VO 생성 |
| DDL에 FK 사용 | 운영 중 마이그레이션/샤딩/소프트 삭제 제약 | PK + 필요한 컬럼 INDEX만 |
| 새 외부 시스템을 boot 모듈 안에서 직접 호출 | 어댑터 격리 깨짐 | `infrastructure/support/*` 에 새 모듈 추가 |
| 새 도메인 폴더를 무분별하게 만듦 | 도메인 파편화, 응집도 하락 | 기존 도메인의 하위 컨텍스트로 표현 |
| 어댑터 모듈끼리 의존 | 어댑터 간 결합. 한쪽 교체 시 양쪽 영향 | 양쪽 모두 도메인 포트만 의존 |

---

## 9. 빠른 위치 결정 표 (Cheat Sheet)
클래스 종류 → 모듈·패키지 한 장 표는 [references/cheatsheet.md](references/cheatsheet.md). 위치가 헷갈리면 Read.

---

## 부록 — 적용 예시 (이 레포)
→ [references/setup.md](references/setup.md) 「부록」.