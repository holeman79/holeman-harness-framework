# code-impl — 코드 예시

`SKILL.md`의 규칙에 대한 상세 코드 템플릿. **규칙 자체는 SKILL.md에 있고**, 구현이 까다롭거나 구체 패턴이 헷갈릴 때 해당 번호 섹션만 참조한다.

---

## 1. Service 분기 전면 금지 — @Component로 추출

BAD — Service가 early-return·조회-후-분기(`private fun` 헬퍼)를 직접 수행:
```kotlin
@Service
class LeadCommandService(...) {
    fun registerLeads(meetingText: String, today: LocalDate): List<Lead> {
        val newLeads = leadExtractor.extract(meetingText, today)
        if (newLeads.isEmpty()) return emptyList()                    // 분기 ①
        return transactionTemplate.execute { newLeads.map { upsert(it) } } ?: emptyList()
    }

    private fun upsert(newLead: NewLead): Lead {                      // 분기 ②를 헬퍼로 숨김 — 동일 위반
        val existing = leadRepository.findOneByCompanyOrNull(newLead.leadType, newLead.profile.company)
            ?: return leadRepository.save(newLead)
        existing.recordMeeting(newLead.analysis)
        return leadRepository.save(existing)
    }
}
```

GOOD — Service는 위임만, 분기는 `@Component`로 추출(재활용 가능):
```kotlin
// Service — if/when/private fun 없음.
// 트랜잭션: 기본은 클래스 단위 @Transactional이지만, 이 유스케이스는 느린 LLM 호출이 껴 있어
// § 1-2 예외로 TransactionTemplate 사용(호출은 TX 밖, 영속화만 TX 안).
@Service
class LeadCommandService(
    private val leadExtractor: LeadExtractor,
    private val leadUpserter: LeadUpserter,
    private val transactionTemplate: TransactionTemplate,
) {
    fun registerLeads(meetingText: String, today: LocalDate): List<Lead> {
        val newLeads = leadExtractor.extract(meetingText, today)
        return transactionTemplate.execute { leadUpserter.upsertAll(newLeads) }.orEmpty()
    }
}

// domain.lead.application.LeadUpserter (@Component) — 분기의 단일 지점
@Component
class LeadUpserter(private val leadRepository: LeadRepository) {
    fun upsertAll(newLeads: List<NewLead>): List<Lead> = newLeads.map { upsert(it) }

    private fun upsert(newLead: NewLead): Lead {
        val existing = leadRepository.findOneByCompanyOrNull(newLead.leadType, newLead.profile.company)
            ?: return leadRepository.save(newLead)
        existing.recordMeeting(newLead.analysis)
        return leadRepository.save(existing)
    }
}
```

- 빈 목록 early-return은 `map`이 자연 처리하므로 제거. nullable을 돌려주는 API 결과도 분기 대신 `.orEmpty()` 류로 흡수.
- 컴포넌트가 Repository 포트를 의존하는 것은 허용(§ 1-1 Validator와 동일 패턴). 컴포넌트 내부의 `private fun`은 정상(§ 2-1 최소 가시성).
- 기존 예시: `LeadUpserter`.

---

## 1-1. Validator로 사전 검증 분리

BAD — Service가 직접 조회하고 분기해서 던짐:
```kotlin
fun create(...) {
    val targetInfo = targetInfoQueryRepository.findOne(id)
    targetInfo.validateOwnership(Email(email))
    if (xroomQueryRepository.exists(id)) throw DuplicateException(...)
    return xroomCommandRepository.save(newXroom)
}
```

GOOD — Service는 조합만, 검증은 Validator에 위임:
```kotlin
fun create(...) {
    val newXroom = NewXroom(...)
    xroomValidator.validate(newXroom)
    return xroomCommandRepository.save(newXroom)
}
```

위치: `domain.xxx.domain.XxxValidator` (`@Component`), 시그니처 `fun validate(newXxx: NewXxx)`. 기존 예시: `SignUpValidator`, `CommentValidator`, `XroomValidator`.

---

## 1-2. @Transactional은 Service 경계에만

BAD — Repository에 트랜잭션:
```kotlin
@Repository
class HoldingCommandCoreRepository(private val dao: DomesticHoldingCommandDao) : HoldingCommandRepository {
    @Transactional  // ❌ Repository에 트랜잭션
    override fun replace(accountId: AccountId, holdings: List<Holding>, syncedAt: LocalDateTime) {
        dao.deleteByAccount(accountId)
        dao.insertAll(accountId, holdings, syncedAt)
    }
}
```

GOOD — Service에 트랜잭션:
```kotlin
@Service
class DomesticHoldingSyncService(...) {
    @Transactional
    fun syncOne(accountId: AccountId) {
        val accountHoldings = kiwoomAccountClient.fetchOne(accountId)
        holdingCommandRepository.replace(accountId, accountHoldings.holdingList, syncedAt)
        accountDepositRepository.save(accountId, AccountDeposit(...))
    }
}
```

DAO 내부의 `deleteWhere + insert`처럼 한 메서드 내 다단 SQL이라도 호출 측 Service의 트랜잭션이 propagation으로 커버한다.

**self-invocation 대응**: 같은 클래스에서 `this.method()`를 호출하면 AOP 프록시를 거치지 않아 그 메서드의 `@Transactional`이 무효가 된다. self-injection이나 `AopContext.currentProxy()` 같은 우회 트릭은 쓰지 말고 트랜잭션 범위 설계를 다시 본다 — ① 클래스 단위 `@Transactional`로 충분한지 확인, ② 트랜잭션 메서드를 별도 빈으로 분리, ③ 배치 진입점을 호출자 쪽으로 이동.

---

## 4-1. 일급 컬렉션 명명 — 단수→복수 매핑 표

| 단일 도메인 | 일급 컬렉션 | 컬렉션의 컬렉션 |
|---|---|---|
| `Holding` (보유 한 줄) | `Holdings` (한 계좌의 보유 일체) | `AccountHoldingsBook` (여러 계좌 분량) |
| `CandleChart` (한 종목 한 interval의 차트) | `CandleCharts` (여러 종목 차트 모음) | — |
| `Candle` (캔들 한 개) | `Candles` (한 차트의 캔들 시계열) | — |
| `Stock` | `Stocks` | — |
| `OverseasHolding` (한 줄) | `OverseasHoldings` (한 계좌 분량) | — |

- **BAD**: `CandleChartBook` ← `CandleChart`는 단수인데 `Book` 붙임 → 그냥 `CandleCharts`로 충분.
- **GOOD**: `AccountHoldingsBook` ← `AccountHoldings` 자체가 컬렉션이라 한 번 더 묶을 때 `Book`이 정당.
- 복수형이 어색하면(단어가 자체 복수형이 안 됨) `Catalog`/`Registry`/`Set` 등 사용 — 단순 복수가 가능하면 굳이 그런 단어 안 씀.

---

## 6-1. 도메인 시그니처에 Port 금지 — 데이터만

BAD — 도메인 메서드가 port를 받음:
```kotlin
class OverseasHoldings(val data: List<OverseasHolding>) {
    fun buildViews(quoteClient: QuoteClient, fxRateClient: FxRateClient): List<OverseasHoldingView> {
        val quotes = quoteClient.find(tickers)            // ❌ 도메인이 port 호출
        val fxRates = fxRateClient.find(foreignCurrencies) // ❌
        ...
    }
}
```

GOOD — Service가 port 호출 후 데이터를 도메인에 전달:
```kotlin
// 도메인 — 데이터만
class OverseasHoldings(val data: List<OverseasHolding>) {
    fun buildViews(quotes: List<MarketQuote>, foreignFxRates: List<FxRate>): List<OverseasHoldingView> { ... }
}

// Service — port 호출은 여기서
fun findViews(): List<OverseasHoldingView> {
    val overseasHoldings = repo.findAll()
    val quotes = quoteCacheRepository.find(overseasHoldings.tickers)
    val fxRates = fxRateCacheRepository.find(overseasHoldings.foreignCurrencies)
    return overseasHoldings.buildViews(quotes, fxRates)
}
```

**Plan/Result 데이터 객체에도 동일** — `applyTo(repo, repo2)` 같은 영속화 메서드를 두지 않는다:

BAD — Plan에 port를 받는 applyTo:
```kotlin
data class GroupDeletionPlan(
    val groupIdsToDelete: List<StockGroupId>,
    val childrenToReparent: List<StockGroupId>,
    val newParentIdForChildren: StockGroupId?,
) {
    fun applyTo(                                                       // ❌ Plan이 port를 받음
        groupRepository: StockGroupRepository,
        assignmentRepository: StockGroupAssignmentRepository,
    ) { ... }
}
```

GOOD — Plan은 데이터, Service가 호출:
```kotlin
data class GroupDeletionPlan(
    val groupIdsToDelete: List<StockGroupId>,
    val childrenToReparent: List<StockGroupId>,
    val newParentIdForChildren: StockGroupId?,
)

// Service
fun delete(id: StockGroupId, strategy: GroupDeleteStrategy) {
    val tree = stockGroupRepository.findTree()
    val plan = strategy.planFor(tree, tree.findOne(id))
    stockGroupRepository.updateParent(plan.childrenToReparent, plan.newParentIdForChildren)
    stockGroupAssignmentRepository.deleteByGroupIds(plan.groupIdsToDelete)
    stockGroupRepository.delete(plan.groupIdsToDelete)
}
```

---

## 13. 설정 파일 — 모듈별 배치

```
# BAD - boot 모듈에 모든 인프라 설정을 몰아넣음
boot/.../src/main/resources/application.yml
  → datasource, redis, jwt, file upload 설정이 모두 여기에

# GOOD - 각 인프라 모듈이 자신의 설정을 관리
infrastructure/storage/db-core/.../config/application-local.yml    → datasource
infrastructure/storage/redis-core/.../config/application-local.yml → redis
infrastructure/support/jwt-core/.../config/application-local.yml   → jwt
```
