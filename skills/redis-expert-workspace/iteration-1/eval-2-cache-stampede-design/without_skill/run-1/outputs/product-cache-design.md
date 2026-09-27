# 상품 상세 API Redis 캐시 설계안

> **작성 목적:** 상품 상세 API에 Redis 캐시를 도입하면서 발생할 수 있는 세 가지 핵심 우려사항을 해소하는 전략과 구현 방안을 정의한다.
>
> **가정 (합리적 가정 명시)**
> - 상품 데이터는 최신성보다 가용성이 우선한다 (수정 후 수초~수십 초 지연 허용).
> - 트래픽 피크 시 인기 상품 1건의 QPS는 수천 RPS 이상으로 가정한다.
> - 없는 상품 ID 요청은 전체 요청의 5~20% 수준으로, 의도적 공격 또는 프런트 버그에서 발생할 수 있다.
> - 백엔드는 Spring Boot + Kotlin, 캐시 레이어는 Redis(Standalone 또는 Cluster) 기준이다.
> - 상품 수정은 어드민/백오피스 API를 통해 이루어지며, 수정 시점을 코드로 인지할 수 있다.

---

## 목차

1. [우려사항 요약 및 해소 전략 매핑](#1-우려사항-요약-및-해소-전략-매핑)
2. [우려 1 — Cache Stampede (캐시 만료 동시 요청 폭주)](#2-우려-1--cache-stampede)
3. [우려 2 — Cache Penetration (존재하지 않는 ID 요청)](#3-우려-2--cache-penetration)
4. [우려 3 — Cache Inconsistency (상품 수정 후 불일치)](#4-우려-3--cache-inconsistency)
5. [종합 키 설계 및 TTL 정책](#5-종합-키-설계-및-ttl-정책)
6. [구현 코드 스케치 (Kotlin + Spring Boot)](#6-구현-코드-스케치)
7. [운영 고려사항 및 모니터링](#7-운영-고려사항-및-모니터링)
8. [결정 트리 — 요청 흐름 전체 요약](#8-결정-트리--요청-흐름-전체-요약)

---

## 1. 우려사항 요약 및 해소 전략 매핑

| # | 우려사항 | 현상 | 적용 전략 |
|---|----------|------|-----------|
| 1 | **Cache Stampede** | 인기 상품 캐시 만료 순간 수천 RPS가 동시에 DB로 향함 | **분산 락(Mutex Lock) + 확률적 조기 재갱신(PER)** |
| 2 | **Cache Penetration** | 없는 상품 ID로 반복 요청 → DB 풀히트 | **Null 값 캐싱 + Bloom Filter** |
| 3 | **Cache Inconsistency** | 상품 수정 시 캐시와 DB 데이터 불일치 | **Write-Through(명시적 삭제/갱신) + 짧은 TTL 보험** |

---

## 2. 우려 1 — Cache Stampede

### 2.1 문제 상세

캐시 만료(TTL 도달) 직후 수많은 스레드·인스턴스가 동시에 캐시 미스를 감지하고 DB 조회를 시작한다. 결과:

- DB 커넥션 풀 고갈 → 타임아웃 연쇄 장애
- 동일 데이터를 여러 인스턴스가 중복으로 DB 조회 후 중복 캐시 세팅

### 2.2 해소 전략 A — 분산 뮤텍스 락 (Mutex Cache Lock)

**원리:** 캐시 미스 발생 시 오직 한 인스턴스만 DB를 조회하고, 나머지는 잠깐 대기 후 캐시 재조회.

```
[요청 수신]
    │
    ├─ 캐시 히트 → 즉시 반환
    │
    └─ 캐시 미스
         │
         ├─ Redis SET NX (분산 락 획득 성공)
         │       └─ DB 조회 → 캐시 세팅 → 락 해제 → 반환
         │
         └─ 락 획득 실패 (다른 인스턴스가 처리 중)
                 └─ 짧은 대기(50~100ms) 후 캐시 재조회 → 반환
```

**Redis 락 명령:**
```
SET lock:product:{id}  "1"  NX  PX  3000   # 3초 TTL, NX = 없을 때만
```

**주의사항:**
- 락 TTL은 DB 조회 최대 예상 시간보다 넉넉히 설정 (기본 3~5초)
- 락 해제는 반드시 Lua 스크립트로 원자적으로 수행 (GET → DEL 사이에 만료 + 재획득 race 방지)

```lua
-- 락 해제 Lua 스크립트
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
```

### 2.3 해소 전략 B — 확률적 조기 재갱신 (Probabilistic Early Recomputation, PER)

**원리:** 만료 *직전* 에 확률적으로 갱신을 미리 트리거하여 만료 시점에 다수 요청이 몰리는 현상 자체를 분산.

**알고리즘 (XFetch / Early Expiration):**

```
remaining_ttl = Redis TTL(key)
recompute_threshold = beta * delta * ln(rand())   # beta=1.0, delta=예상 DB 조회 시간(초)

if -recompute_threshold > remaining_ttl:
    # 만료 직전 구간 진입 → 이 스레드가 조기 갱신
    새 데이터 = DB 조회
    캐시 갱신 (새 TTL)
    return 새 데이터
else:
    return 캐시 값
```

- `beta` 는 조기 갱신 공격성 조절 파라미터 (1.0 이 기본값, 높을수록 더 일찍 갱신)
- `delta` 는 DB 재조회에 걸리는 시간 (측정값, 예: 0.05초)
- rand() 는 [0,1) 균등 분포 난수

**효과:** 캐시가 실제로 만료되기 전에 트래픽의 극히 일부가 미리 갱신을 수행하므로, 만료 순간의 동시 미스 급증을 막는다.

### 2.4 두 전략 비교 및 권장 조합

| 항목 | 분산 뮤텍스 락 | PER (조기 재갱신) |
|------|---------------|-----------------|
| 구현 복잡도 | 중간 (Lua 스크립트, 재시도 로직) | 낮음 (수학 공식 한 줄) |
| 레이턴시 영향 | 락 대기 시간 발생 가능 | 없음 (대기 없이 조기 갱신) |
| 효과 | 확실한 DB 보호 | 확률적 분산, 만료 자체를 흐릿하게 |
| 인기 상품 적합성 | 좋음 | 매우 좋음 |

**권장:** 두 전략을 레이어로 병용

1. **PER 먼저 적용** — 만료 직전 단계에서 조기 갱신으로 실제 동시 미스 자체를 줄임
2. **뮤텍스 락을 안전망으로** — 어쩌다 동시 미스가 발생해도 DB에 1개 요청만 통과

---

## 3. 우려 2 — Cache Penetration

### 3.1 문제 상세

존재하지 않는 상품 ID(예: `product:999999999`)로 요청이 계속 들어오면:

- 항상 캐시 미스 → 항상 DB 조회
- DB에서도 `null` 반환 → 캐시에 저장할 게 없으므로 다음 요청도 동일 경로
- 공격자가 이를 악용하면 DB DoS 가능

### 3.2 해소 전략 A — Null 값 캐싱 (Negative Caching)

**원리:** DB에서 `null`이 반환된 경우에도 "이 ID는 없다"는 정보를 짧은 TTL로 캐싱.

```
캐시 키:  product:{id}
캐시 값:  "__NULL__"  (또는 빈 JSON 구조체 { "exists": false })
TTL:      60초 ~ 5분 (상품 생성 가능성 고려, 너무 길면 신규 상품 인식 지연)
```

**구현 포인트:**
- 역직렬화 시 `"__NULL__"` 또는 `null` 플래그를 확인하여 404 반환
- 상품이 신규 생성된 경우 이 Null 캐시가 만료될 때까지 지연이 있을 수 있으므로, 상품 생성 시 해당 키 `DEL` 처리 권장

### 3.3 해소 전략 B — Bloom Filter

**원리:** "이 ID가 DB에 존재하는가?"를 확률적으로 빠르게 판단하는 비트 배열 자료구조. DB 조회 전에 먼저 필터를 통과시킨다.

```
[요청 수신: product:{id}]
    │
    ├─ Bloom Filter: "없음 확실" → 즉시 404 반환 (DB 조회 없음)
    │
    └─ Bloom Filter: "있을 수도 있음"
            │
            ├─ 캐시 히트 → 반환
            └─ 캐시 미스 → DB 조회 → (있으면 캐싱, 없으면 Null 캐싱)
```

**특성:**
- **False Negative 없음**: 실제 존재하는 ID를 "없다"고 판단하는 오류는 발생하지 않음
- **False Positive 있음**: 존재하지 않는 ID를 "있을 수도 있다"고 판단할 수 있음 (설계에 따라 1% 미만 허용)
- Redis에 `RedisBloom` 모듈 또는 Jedis/Lettuce 기반 Guava BloomFilter를 별도로 관리

**Bloom Filter 운영 방안:**
```
초기화: 전체 상품 ID를 로드하여 필터 빌드 (서버 기동 시 또는 배치)
업데이트:
  - 상품 생성 시 → BF.ADD product-bloom {new_id}
  - 상품 삭제 시 → Bloom Filter는 삭제 불가 → TTL 기반 재빌드 또는 Counting Bloom Filter 사용
재빌드 주기: 매일 새벽 저트래픽 시간대 재빌드 (삭제된 상품 정리)
```

### 3.4 두 전략 비교 및 권장 조합

| 항목 | Null 값 캐싱 | Bloom Filter |
|------|------------|--------------|
| 구현 난이도 | 낮음 | 중간 (모듈 설치 또는 관리 필요) |
| 메모리 사용 | 없는 ID 수만큼 증가 | 매우 낮음 (비트 배열, 1억 건 = ~120MB) |
| 공격 대응 | 중간 (처음 1번은 DB 통과) | 강함 (DB 조회 자체 차단) |
| 신규 상품 인식 | TTL 만료 전까지 지연 | BF.ADD로 즉시 반영 |

**권장 조합:**
- Bloom Filter를 1차 게이트키퍼로 배치하여 대부분의 없는 ID를 즉시 차단
- DB 조회 후에도 `null`이면 Null 캐싱으로 2차 방어 (Bloom False Positive 케이스 처리)

---

## 4. 우려 3 — Cache Inconsistency

### 4.1 문제 상세

상품 정보(가격, 재고 상태, 이름 등)가 어드민에서 수정되면 DB는 최신 값이나 캐시는 구값을 서빙하는 불일치 기간이 발생한다.

### 4.2 해소 전략 — Cache-Aside + 명시적 무효화 (Write-Through Invalidation)

**원리:** 상품 수정 API가 DB를 업데이트한 직후 해당 캐시 키를 삭제(Evict) 또는 새 값으로 즉시 갱신(Refresh).

#### 옵션 A: 캐시 삭제 (Evict on Write)

```
어드민 수정 API 호출
    └─ DB UPDATE product WHERE id = {id}
    └─ Redis DEL product:{id}           ← 즉시 삭제
    └─ (선택) Redis DEL lock:product:{id}  ← 진행 중인 락도 정리
```

- 다음 조회 요청이 들어올 때 캐시 미스 → DB 재조회 → 새 값으로 캐시 세팅
- 구현 간단, 일시적 캐시 미스 발생 (수정 직후 첫 1번만)

#### 옵션 B: 캐시 즉시 갱신 (Write-Through)

```
어드민 수정 API 호출
    └─ DB UPDATE product WHERE id = {id}
    └─ 새 데이터 조회 또는 수정 후 객체 구성
    └─ Redis SET product:{id} {새_데이터} EX {TTL}   ← 즉시 새 값으로 덮어씀
```

- 수정 직후 읽기도 최신 값 반환
- DB 트랜잭션과 캐시 갱신 간 원자성 문제 주의: DB 커밋 후 캐시 갱신 순서 보장

#### 옵션 C: 이벤트 기반 무효화 (비동기)

상품 수정 → DB 저장 → Kafka/Redis Pub-Sub 이벤트 발행 → 캐시 서비스가 구독하여 무효화

```
[Admin API]  →  DB  →  Kafka Topic: product.updated
                                    │
                              [캐시 Consumer]
                                    └─ Redis DEL product:{id}
```

- 비동기이므로 수 ms~수백 ms 지연 허용 필요
- 멀티 인스턴스 환경에서 모든 인스턴스의 로컬 캐시(L1)도 함께 무효화 가능

### 4.3 TTL 보험 정책

명시적 무효화가 실패하거나 누락되는 엣지 케이스(배포 순서 문제, 버그 등)를 대비하여 **TTL 자체를 보험으로** 설정:

```
상품 캐시 TTL = 10분 (인기 상품도 최대 10분이면 동기화 보장)
```

- 명시적 삭제가 100% 동작하면 TTL은 의미 없지만, 실패 시 최대 10분 이내 자동 해소

### 4.4 전략 선택 기준

| 시나리오 | 권장 전략 |
|----------|-----------|
| 가격 변동 (즉시 반영 중요) | 옵션 B (Write-Through) 또는 옵션 A + 짧은 TTL |
| 상품 설명 수정 (수 분 지연 허용) | 옵션 A (Evict) + TTL 10분 보험 |
| 멀티 인스턴스 + 로컬 캐시(L1) 병용 | 옵션 C (이벤트 기반) |
| 단순 구현 우선 | 옵션 A + TTL 10분 |

**본 설계의 기본 선택:** 옵션 A (Evict on Write) + TTL 10분 보험. 가격처럼 즉시성이 중요한 필드에 한해 옵션 B 적용.

---

## 5. 종합 키 설계 및 TTL 정책

### 5.1 키 네이밍 컨벤션

```
product:{product_id}              # 상품 상세 캐시
product:null:{product_id}         # Null 캐시 (존재하지 않는 ID)
lock:product:{product_id}         # Stampede 방지 뮤텍스 락
bf:product-ids                    # Bloom Filter 키 (RedisBloom 모듈)
```

> 환경 분리가 필요하다면 prefix로 `{env}:product:...` 사용.

### 5.2 TTL 정책 요약

| 키 | TTL | 근거 |
|----|-----|------|
| `product:{id}` (인기 상품) | 10분 | Stampede 위험 고려, PER로 조기 갱신 |
| `product:{id}` (일반 상품) | 30분 | 트래픽 낮아 Stampede 위험 낮음 |
| `product:null:{id}` | 2분 | 신규 상품 생성 후 빠른 인식, 공격 차단 균형 |
| `lock:product:{id}` | 5초 | DB 조회 최대 예상 시간 × 2 |

### 5.3 캐시 Value 직렬화 포맷

```json
{
  "id": 12345,
  "name": "무선 이어폰 Pro",
  "price": 49000,
  "status": "ON_SALE",
  "cachedAt": "2026-06-11T10:00:00Z"
}
```

- `cachedAt` 필드를 포함시키면 디버깅 및 만료 예측에 유용
- JSON 직렬화 권장 (가독성 + 언어 중립); 성능이 극히 중요하면 MessagePack/Protobuf 검토

---

## 6. 구현 코드 스케치

### 6.1 ProductCacheService (Kotlin)

```kotlin
@Service
class ProductCacheService(
    private val redisTemplate: StringRedisTemplate,
    private val productRepository: ProductRepository,
    private val objectMapper: ObjectMapper,
    private val bloomFilter: BloomFilter<Long>,          // Guava 또는 RedisBloom 래퍼
) {
    companion object {
        private const val CACHE_PREFIX = "product:"
        private const val NULL_CACHE_PREFIX = "product:null:"
        private const val LOCK_PREFIX = "lock:product:"
        private const val CACHE_TTL_MINUTES = 10L
        private const val NULL_CACHE_TTL_SECONDS = 120L
        private const val LOCK_TTL_MS = 5_000L
        private const val LOCK_RETRY_WAIT_MS = 80L
        private const val PER_BETA = 1.0
    }

    fun getProduct(productId: Long): ProductDetail? {
        // 1단계: Bloom Filter 체크
        if (!bloomFilter.mightContain(productId)) {
            return null  // 확실히 없는 ID → 즉시 404
        }

        val cacheKey = "$CACHE_PREFIX$productId"

        // 2단계: PER (확률적 조기 재갱신) 체크
        val remainingTtl = redisTemplate.getExpire(cacheKey, TimeUnit.SECONDS)
        val cachedValue = redisTemplate.opsForValue().get(cacheKey)

        if (cachedValue != null) {
            if (cachedValue == "__NULL__") return null

            val product = deserialize(cachedValue)

            // PER 로직: 만료 임박 구간에서 확률적 조기 갱신
            if (shouldEarlyRecompute(remainingTtl)) {
                refreshCacheAsync(productId, cacheKey)  // 비동기 갱신
            }
            return product
        }

        // 3단계: Null 캐시 체크
        val nullCacheKey = "$NULL_CACHE_PREFIX$productId"
        if (redisTemplate.hasKey(nullCacheKey)) {
            return null
        }

        // 4단계: 분산 락으로 DB 조회
        return fetchWithLock(productId, cacheKey, nullCacheKey)
    }

    private fun shouldEarlyRecompute(remainingTtl: Long): Boolean {
        if (remainingTtl < 0) return false
        val delta = 0.05  // DB 조회 예상 시간 (50ms)
        val threshold = -PER_BETA * delta * ln(Math.random())
        return threshold > remainingTtl
    }

    private fun fetchWithLock(
        productId: Long,
        cacheKey: String,
        nullCacheKey: String,
    ): ProductDetail? {
        val lockKey = "$LOCK_PREFIX$productId"
        val lockValue = UUID.randomUUID().toString()

        val lockAcquired = redisTemplate.opsForValue()
            .setIfAbsent(lockKey, lockValue, LOCK_TTL_MS, TimeUnit.MILLISECONDS)

        return if (lockAcquired == true) {
            try {
                val product = productRepository.findById(productId)
                if (product != null) {
                    redisTemplate.opsForValue().set(
                        cacheKey,
                        serialize(product),
                        CACHE_TTL_MINUTES,
                        TimeUnit.MINUTES,
                    )
                } else {
                    // Null 캐싱
                    redisTemplate.opsForValue().set(
                        nullCacheKey,
                        "1",
                        NULL_CACHE_TTL_SECONDS,
                        TimeUnit.SECONDS,
                    )
                }
                product
            } finally {
                releaseLock(lockKey, lockValue)
            }
        } else {
            // 락 획득 실패 → 잠깐 대기 후 캐시 재조회
            Thread.sleep(LOCK_RETRY_WAIT_MS)
            val retryValue = redisTemplate.opsForValue().get(cacheKey)
            if (retryValue != null && retryValue != "__NULL__") deserialize(retryValue) else null
        }
    }

    fun evictProduct(productId: Long) {
        redisTemplate.delete("$CACHE_PREFIX$productId")
        redisTemplate.delete("$NULL_CACHE_PREFIX$productId")
    }

    fun refreshProduct(productId: Long, product: ProductDetail) {
        val cacheKey = "$CACHE_PREFIX$productId"
        redisTemplate.opsForValue().set(
            cacheKey,
            serialize(product),
            CACHE_TTL_MINUTES,
            TimeUnit.MINUTES,
        )
        redisTemplate.delete("$NULL_CACHE_PREFIX$productId")
    }

    private fun releaseLock(lockKey: String, lockValue: String) {
        val script = """
            if redis.call("GET", KEYS[1]) == ARGV[1] then
                return redis.call("DEL", KEYS[1])
            else
                return 0
            end
        """.trimIndent()
        redisTemplate.execute(
            RedisScript.of(script, Long::class.java),
            listOf(lockKey),
            lockValue,
        )
    }

    private fun serialize(product: ProductDetail): String = objectMapper.writeValueAsString(product)
    private fun deserialize(value: String): ProductDetail = objectMapper.readValue(value, ProductDetail::class.java)

    @Async
    fun refreshCacheAsync(productId: Long, cacheKey: String) {
        productRepository.findById(productId)?.let { product ->
            redisTemplate.opsForValue().set(
                cacheKey,
                serialize(product),
                CACHE_TTL_MINUTES,
                TimeUnit.MINUTES,
            )
        }
    }
}
```

### 6.2 상품 수정 API에서 캐시 무효화 호출

```kotlin
@Service
@Transactional
class ProductCommandService(
    private val productRepository: ProductRepository,
    private val productCacheService: ProductCacheService,
    private val bloomFilter: BloomFilter<Long>,
) {
    fun updateProduct(productId: Long, command: UpdateProductCommand): ProductDetail {
        val product = productRepository.findById(productId)
            ?: throw ProductNotFoundException(productId)

        val updated = product.update(command)
        productRepository.save(updated)

        // 트랜잭션 커밋 후 캐시 무효화 (TransactionalEventListener 활용 가능)
        productCacheService.evictProduct(productId)

        return updated.toDetail()
    }

    fun createProduct(command: CreateProductCommand): ProductDetail {
        val product = productRepository.save(command.toDomain())

        // Bloom Filter에 신규 ID 추가
        bloomFilter.put(product.id)

        // Null 캐시 삭제 (혹시 이 ID로 이전에 404 캐싱된 경우)
        productCacheService.evictProduct(product.id)

        return product.toDetail()
    }
}
```

### 6.3 TransactionalEventListener로 캐시 무효화 순서 보장

```kotlin
@Component
class ProductCacheEvictionListener(
    private val productCacheService: ProductCacheService,
) {
    @TransactionalEventListener(phase = TransactionPhase.AFTER_COMMIT)
    fun onProductUpdated(event: ProductUpdatedEvent) {
        productCacheService.evictProduct(event.productId)
    }
}
```

> `AFTER_COMMIT`을 사용하면 DB 트랜잭션이 커밋된 이후에만 캐시가 삭제되므로, DB 롤백 시 캐시가 불필요하게 삭제되는 것을 방지한다.

---

## 7. 운영 고려사항 및 모니터링

### 7.1 모니터링 지표

| 지표 | 설명 | 이상 임계값 예시 |
|------|------|----------------|
| **Cache Hit Rate** | 전체 조회 중 캐시 히트 비율 | < 80% 시 알림 |
| **Cache Miss Rate** | 분당 캐시 미스 건수 | 급증 시 Stampede 의심 |
| **Lock Contention** | 분산 락 경합 횟수 | 급증 시 인기 상품 확인 |
| **Null Cache Rate** | Null 캐시 히트 비율 | 급증 시 Penetration 공격 의심 |
| **Redis Memory Usage** | 사용 메모리 | 80% 초과 시 알림 |
| **DB Query Latency** | DB 조회 응답 시간 | 급증 시 Stampede 영향 확인 |

### 7.2 장애 대응 시나리오

| 장애 | 증상 | 대응 |
|------|------|------|
| Redis 전체 다운 | 모든 요청이 DB로 | Circuit Breaker 적용, DB 커넥션 풀 확장, Rate Limit 활성화 |
| 특정 키 핫스팟 | 단일 Redis 노드 CPU 급증 | 키에 샤딩 suffix 추가 (`product:{id}:shard:{0~9}`) |
| Bloom Filter 재빌드 실패 | 없는 ID가 DB까지 도달 | Null 캐싱이 2차 방어 역할, 알림 발송 및 수동 재빌드 |

### 7.3 Redis 설정 권장값

```yaml
# redis.conf 또는 spring.data.redis
maxmemory-policy: allkeys-lru           # 메모리 초과 시 LRU 기준 삭제
maxmemory: 4gb                          # 전체 메모리의 60~70%
hz: 20                                  # 만료 키 정리 주기 (기본 10, 높이면 CPU 사용 증가)
lazyfree-lazy-eviction: yes             # 대용량 키 삭제 비동기 처리
```

---

## 8. 결정 트리 — 요청 흐름 전체 요약

```
상품 상세 조회 요청 (productId)
│
├─ [Bloom Filter] productId ∈ known IDs?
│       │
│       ├─ NO (확실히 없음) → 404 반환 (DB 조회 없음)
│       │
│       └─ YES (있을 수도 있음) ──────────────────────────────────┐
│                                                                  │
├─ [Null Cache] product:null:{id} 존재?                           │
│       │                                                          │
│       ├─ YES → 404 반환 (DB 조회 없음)                          │
│       │                                                          │
│       └─ NO ────────────────────────────────────────────────────┤
│                                                                  │
├─ [Redis Cache] product:{id} 존재?                               │
│       │                                                          │
│       ├─ YES (Cache Hit)                                         │
│       │       ├─ PER 조기 갱신 구간? → 비동기 DB 갱신 트리거   │
│       │       └─ 캐시 값 반환 ◀────────────────────────────────┘
│       │
│       └─ NO (Cache Miss)
│               │
│               ├─ [분산 락] SET NX lock:product:{id}
│               │       │
│               │       ├─ 락 획득 성공
│               │       │       └─ DB 조회
│               │       │               ├─ 데이터 있음 → 캐시 세팅 → 반환
│               │       │               └─ 데이터 없음 → Null 캐시 세팅 → 404
│               │       │
│               │       └─ 락 획득 실패 (다른 인스턴스 처리 중)
│               │               └─ 80ms 대기 → 캐시 재조회 → 반환
│               │
│               └─ [락 해제] Lua 스크립트로 원자적 해제
```

---

## 결론

세 가지 우려사항에 대한 해소 전략을 아래와 같이 확정한다.

| 우려사항 | 주 전략 | 보조 전략 |
|----------|---------|-----------|
| Cache Stampede | 분산 뮤텍스 락 (Redis SET NX) | PER 확률적 조기 재갱신 |
| Cache Penetration | Bloom Filter (1차 게이트키퍼) | Null 값 캐싱 (2차 방어) |
| Cache Inconsistency | Evict on Write (AFTER_COMMIT) | TTL 10분 보험 |

이 세 전략은 상호 보완적이며 독립적으로 적용 가능하다. 구현 우선순위는 **Evict on Write → Null 캐싱 → 분산 락 → Bloom Filter → PER** 순을 권장한다 (효과 대비 구현 비용 기준).
