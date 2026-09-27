# 신규 프로젝트 셋업·Gradle 의존 선언·적용 예시

clean-architecture SKILL.md 에서 옮긴 상세다. 규칙 요약은 SKILL.md 가 정본이다.

## §2 Gradle 의존 선언 패턴

### Gradle 의존 선언 패턴 (Kotlin DSL)

**boot 모듈** — 도메인은 `implementation`, 어댑터는 `runtimeOnly`. 어댑터를 컴파일 타임에 가리는 것이 핵심이다.
```
implementation(project(":domain:{prefix}-domain-core"))
runtimeOnly(project(":infrastructure:storage:{prefix}-db-core"))
runtimeOnly(project(":infrastructure:storage:{prefix}-redis-core"))
runtimeOnly(project(":infrastructure:client:{prefix}-{vendor}-client"))
runtimeOnly(project(":infrastructure:support:{prefix}-jwt-core"))
// ... 그 외 어댑터들도 모두 runtimeOnly
```

**infrastructure 모듈** — 도메인은 `implementation`.
```
implementation(project(":domain:{prefix}-domain-core"))
```

**domain 모듈** — 다른 프로젝트 모듈을 의존하지 않는다. Spring 의존도 최소화.
```
implementation("org.springframework:spring-context")
implementation("org.springframework:spring-tx")
implementation("io.github.oshai:kotlin-logging-jvm:...")
```


## §7 신규 프로젝트 셋업 — 단계별


### Step 1. 루트 프로젝트 + Gradle 멀티 모듈 골격

`settings.gradle.kts`:
```
rootProject.name = "{project-name}"

include(
    "boot:{prefix}-boot-web",
    "domain:{prefix}-domain-core",
    "infrastructure:storage:{prefix}-db-core",
    "config:{prefix}-config-yaml-importer",
)
```

루트 `build.gradle.kts`에 `subprojects { ... }` 블록을 두고 Kotlin/Spring Boot 플러그인, Java 21, Kotlin 컴파일 옵션, 공통 의존(`spring-boot-starter`, `kotlin-stdlib-jdk8`)을 일괄 적용한다.

### Step 2. 빈 모듈 생성

각 모듈 디렉토리에 `build.gradle.kts`와 `src/main/kotlin`, `src/main/resources`를 만든다. 의존성은 §2의 패턴을 따른다.

### Step 3. 첫 도메인 추가 (수직 슬라이스 한 개)

처음부터 모든 레이어/모듈을 만들지 말고, **하나의 도메인을 끝까지 관통**해보고 시작한다.

예: `health` 또는 가장 단순한 도메인 하나를 골라
1. `domain/{prefix}-domain-core` 에 `{group}.domain.{domain}.domain.{Domain}` + `port.{Domain}Repository`
2. `domain/{prefix}-domain-core` 에 `application.{Domain}Service`
3. `infrastructure/storage/{prefix}-db-core` 에 `{Domain}Entity`/`Table`/`Dao`/`{Domain}CoreRepository`
4. `boot/{prefix}-boot-web` 에 `domain.{domain}.api.{Domain}Api` + Request/Response DTO

이 사이클을 한 번 돌리고 나면 이후 도메인은 같은 패턴을 복제하면 된다.

### Step 4. 어댑터 모듈은 **필요할 때** 추가

처음부터 SMS/JWT/Redis/PG를 다 세팅하지 않는다. 인증이 필요해진 시점에 `*-jwt-core`, SMS가 필요한 시점에 `*-sms-sender`를 새 모듈로 추가한다.


## 부록 — 적용 예시


이 레포(`stock-portfolio`)가 위 가이드의 적용 예다. `{prefix}=sp`, `{group}=com.example.sp` 로 치환한 결과:

- `boot/sp-boot-web`
- `domain/sp-domain-core`
- `infrastructure/storage/sp-db-core`
- `infrastructure/client/{sp-kiwoom-client, sp-yahoo-finance-client}` — 외부 REST API 공급자별 한 모듈
- `config/{sp-config-logging, sp-config-yaml-importer}`

도메인 예: `account`, `stock`, `holding`, `overseas`, `snapshot`, `common`. 도메인 내부 패키지 컨벤션은 `{domain}/{domain,domain.port,application}` 3-layer를 따른다.

명명 적용 예:
- 도메인 포트(영속화): `OverseasHoldingQueryRepository`, `HoldingSnapshotCommandRepository` → 어댑터: `OverseasHoldingQueryCoreRepository` 등
- 도메인 포트(외부 HTTP): `KiwoomAccountClient`(국내 계좌), `OverseasQuoteClient`(해외 시세), `FxRateClient`(환율) → 어댑터: `KiwoomAccountCoreClient`, `YahooFinanceQuoteClient`, `YahooFinanceFxClient`

새 프로젝트를 시작할 때는 이 디렉토리 구조를 그대로 베껴 `sp-` 부분만 새 `{prefix}`로 치환하고 시작하면 된다.


