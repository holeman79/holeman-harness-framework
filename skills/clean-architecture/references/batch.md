# 배치 모듈 (`*-boot-batch`) 상세

SKILL.md §1 「배치 모듈 규칙」의 상세다. 규칙 요약은 SKILL.md 가 정본이고, 이 파일은 구조·예시·근거를 담는다.

## 1. 한 장 요약

```
boot-batch  (job.domain.{domain})
 ├─ {Domain}JobConfig            Job·Step 조립, chunk(size)
 ├─ {Target}ItemReader    ──▶  domain port  {Target}QueryRepository.findAfter(lastId, size)
 ├─ {Domain}ItemProcessor ──▶  domain       {Domain}.xxx() / {Domain}Calculator / {Domain}Policy
 └─ {Result}ItemWriter    ──▶  domain port  {Result}CommandRepository.saveAll(items)

infrastructure/storage/*-db-core
 ├─ {Target}QueryCoreRepository    implements {Target}QueryRepository   (키셋 SQL)
 └─ {Result}CommandCoreRepository  implements {Result}CommandRepository (배치 insert/update)
```

- 배치 모듈이 컴파일 시점에 보는 것은 `domain-core` 뿐이다(인프라는 `runtimeOnly`, SKILL.md §2).
- Service(`application/`)·UseCase 는 이 경로에 없다. 배치 흐름의 조립은 JobConfig 가, 규칙은 도메인이 맡는다.

## 2. 구성 요소별 규칙

| 구성 요소 | 부르는 것 | 하지 않는 것 |
|---|---|---|
| Reader | 조회 out-port 의 키셋 메서드. 마지막 키를 필드로 들고 버퍼가 비면 다음 페이지를 읽는다. 소진되면 `null` | Service·UseCase 호출, Spring 기본 DB 리더, 전체 목록을 한 번에 읽는 `ListItemReader`(대량일 때) |
| Processor | 도메인 객체의 메서드 또는 도메인 컴포넌트(`@Component`, `domain/` 패키지) | 규칙·계산을 Processor 본문에 직접 작성, 건별 포트 조회(N+1 — 필요하면 Reader 가 조인해 읽기 모델로 가져온다) |
| Writer | 쓰기 out-port 의 **일괄** 메서드에 청크를 통째로 넘김 | 아이템마다 포트·Service 호출(쿼리 N번) |
| JobConfig | Job·Step·chunk 크기·재시작 설정 조립 | 비즈니스 분기 |
| Tasklet | 한 번만 도는 단순 작업이면 out-port 나 도메인 컴포넌트를 직접 호출 | — |

- **트랜잭션**: 청크마다 Spring Batch 가 트랜잭션 하나를 연다. 포트 구현체에 `@Transactional` 이 있어도 전파 방식 REQUIRED 면 청크 트랜잭션에 합류한다. `REQUIRES_NEW` 는 청크 롤백과 따로 커밋되므로 쓰지 않는다.
- **재시작**: Reader 가 `ItemStream` 을 구현해 `update(ExecutionContext)` 에 마지막 키를 저장하면 실패 지점부터 다시 돈다.
- **처리하면 대상에서 빠지는 잡**(상태 PENDING→DONE 등)은 키 대신 "매번 첫 페이지를 다시 읽기"로도 된다 — 오프셋 밀림이 없다.

## 3. 포트 설계

- 조회 포트는 배치 전용 메서드를 둔다: `findAfter(lastId: Long, size: Int): List<{Target}>`. 반환 타입은 도메인 객체 또는 배치가 읽는 컬럼만 담은 읽기 모델(`{Target}Candidate` 등, [[db-access]] 「소비자가 읽는 컬럼만」).
- 쓰기 포트는 일괄 메서드를 둔다: `saveAll(items: List<{Result}>)`. 구현체는 JDBC 배치·Exposed `batchInsert` 등으로 쿼리 수를 청크당 1~몇 번으로 묶는다.
- 포트 이름·위치는 SKILL.md §3·§4 규칙을 그대로 따른다(`domain/port/`, `*QueryRepository`/`*CommandRepository`, 구현체 `*CoreRepository`).

## 4. 예시 (Kotlin)

```kotlin
// boot-batch
class SettlementTargetItemReader(
    private val targetQueryRepository: SettlementTargetQueryRepository,
    private val pageSize: Int,
) : ItemStreamReader<SettlementTarget> {
    private var lastId = 0L
    private var buffer: ArrayDeque<SettlementTarget> = ArrayDeque()

    override fun read(): SettlementTarget? {
        if (buffer.isEmpty()) {
            buffer = ArrayDeque(targetQueryRepository.findAfter(lastId, pageSize))
        }
        return buffer.removeFirstOrNull()?.also { lastId = it.id }
    }

    override fun open(context: ExecutionContext) { lastId = context.getLong(LAST_ID, 0L) }
    override fun update(context: ExecutionContext) { context.putLong(LAST_ID, lastId) }

    companion object { private const val LAST_ID = "settlementTarget.lastId" }
}

class SettlementItemProcessor(
    private val settlementPolicy: SettlementPolicy,
) : ItemProcessor<SettlementTarget, Settlement> {
    override fun process(target: SettlementTarget): Settlement = target.settle(settlementPolicy)
}

class SettlementItemWriter(
    private val settlementCommandRepository: SettlementCommandRepository,
) : ItemWriter<Settlement> {
    override fun write(chunk: Chunk<out Settlement>) = settlementCommandRepository.saveAll(chunk.items)
}
```

## 5. 근거 — 왜 이 조합인가 (2026-09-24~25 조사)

- 헥사고날 + Spring Batch 를 다룬 블로그·발표·책·공식 권고는 **0건**이었다. 근거는 공개 GitHub 저장소뿐이다(검색어 조합 기준 표본, 모두 별 30개 이하).
- 두 차례 조사한 헥사고날형 저장소 중 가장 흔한 조합이 이것이었다 — Reader·Writer 모두 out-port **8개**(import 직접 확인), 둘 다 UseCase 5개, Reader 는 DB 직접 · Writer 는 도메인 경유 6개.
  - [fbrlTeam/fbrl-backend](https://github.com/fbrlTeam/fbrl-backend/tree/main/src/main/java/com/fbrl/adapter/in/batch) — `LoadAllAccountsPort` / `AccountBalanceCalculator`·`InterestPolicy` / `SaveEodSnapshotPort` (이 문서 구조의 원형)
  - [TIBHannover/orkg-backend](https://github.com/TIBHannover/orkg-backend/blob/master/data-import/data-import-core-services/src/main/kotlin/org/orkg/dataimport/domain/configuration/steps/ImportPaperCSVStepConfiguration.kt) — `RepositoryItemReader`·`RepositoryItemWriter` 가 out-port 를 감쌈 (연구기관 운영 멀티모듈)
  - [jpablodrexler/jp-photo-manager](https://github.com/jpablodrexler/jp-photo-manager/tree/main/JPPhotoManagerWeb/backend/src/main/java/com/jpablodrexler/photomanager/infrastructure/batch), [shin-je-woo/MiniPay](https://github.com/shin-je-woo/MiniPay/tree/main/minipay-settlement/src/main/java/com/minipay/settlement/job/settlement), [alainbindele/NotificamyScripts](https://github.com/alainbindele/NotificamyScripts/tree/main/src/main/java/com/notifyme/infrastructure/adapter/inbound/batch), [zbnerd/probabilistic-valuation-engine](https://github.com/zbnerd/probabilistic-valuation-engine/tree/master/module-infra/src/main/kotlin/maple/expectation/infrastructure/batch), [Link-MIND/TOASTER-Sever-V2](https://github.com/Link-MIND/TOASTER-Sever-V2/blob/develop/toaster-batch/src/main/java/com/app/toaster/job/BurnToastJobConfig.java), [8llow8llowMe/bosspickseoul](https://github.com/8llow8llowMe/bosspickseoul/tree/develop/backend/service/batch-service/src/main/java/com/followfollowme/bosspickseoul/domainlayer/dataingestion/adapter/in/batch)
- 대량 처리 성능 글(카카오페이 Reader·Writer 성능, cheese10yun Writer 벌크)은 계층형 구조 기준이지만 교훈은 같다 — 오프셋 페이징·건별 쓰기를 피한다. 이 규칙은 그 성능을 포트 구현체(키셋 SQL·배치 insert) 안에서 얻는다.
- 버린 대안: 「Reader 만 Spring DB 리더로 직접 읽기」는 흔하지만 `runtimeOnly` 경계를 깬다. 「Reader·Writer 모두 Service/UseCase」는 청크 일괄 처리가 Service 시그니처에 새어 나오고 건별 호출로 흐르기 쉽다.
