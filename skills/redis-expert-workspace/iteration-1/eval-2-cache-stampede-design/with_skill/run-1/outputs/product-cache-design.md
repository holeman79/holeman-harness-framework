# 상품 상세 API Redis 캐시 설계안

> **작성 목적**: 상품 상세 API에 Redis 캐시를 도입하면서 발생하는 세 가지 우려 사항 — Cache Stampede, Cache Penetration, DB-캐시 정합성 — 을 동시에 해소하는 설계를 기술한다.
>
> **합리적 가정**:
> - 상품 ID는 양의 정수 (예: `Long` 타입), 음수/문자열은 유효하지 않음
> - 상품 데이터는 수정 빈도가 낮은 편 (조회 : 수정 ≈ 100 : 1 이상)
> - 인기 상품 기준 단일 API 피크 QPS는 수천 ~ 수만 수준으로 가정 (hot key 범주)
> - DB 쿼리 평균 소요 시간 ≈ 10~50ms (무거운 쿼리에 해당, 스탬피드 위험 존재)
> - 존재하지 않는 상품 ID 요청이 전체 트래픽의 일정 비율(약 5~20%)을 차지한다고 가정
> - Redis는 단일 인스턴스 또는 Sentinel 구성 (Cluster로 확장 시 multi-key 명령 제약 별도 고려 필요)
> - 상품 데이터 객체 크기: 평균 1~5KB (big key 범주 아님)

---

## 목차

1. [전체 구조 한 눈에 보기](#1-전체-구조-한-눈에-보기)
2. [자료구조 선택](#2-자료구조-선택)
3. [키 네이밍 컨벤션](#3-키-네이밍-컨벤션)
4. [문제 1: Cache Stampede (캐시 스탬피드)](#4-문제-1-cache-stampede-캐시-스탬피드)
5. [문제 2: Cache Penetration (캐시 관통)](#5-문제-2-cache-penetration-캐시-관통)
6. [문제 3: DB-캐시 정합성](#6-문제-3-db-캐시-정합성)
7. [TTL 전략 종합](#7-ttl-전략-종합)
8. [운영 설정 체크리스트](#8-운영-설정-체크리스트)
9. [읽기 흐름 전체 의사코드](#9-읽기-흐름-전체-의사코드)
10. [안티패턴 자가 검진](#10-안티패턴-자가-검진)

---

## 1. 전체 구조 한 눈에 보기

```
[클라이언트]
    │
    ▼
[상품 상세 API]
    │
    ├─(1) 형식 검증 (ID < 1이면 즉시 400)
    │
    ├─(2) Bloom Filter 확인 (BF.EXISTS product:bloom {id})
    │       └─ 없으면 → 404 즉시 반환, DB 접근 없음
    │
    ├─(3) Redis GET product:detail:{id}
    │       ├─ HIT  → 반환
    │       └─ MISS
    │           ├─ 값이 "NULL"이면 → 404 반환 (Null Caching)
    │           └─ 실제 MISS
    │               │
    │               ├─(4) 분산 뮤텍스 시도 (SET lock:product:{id} NX PX {TTL})
    │               │     ├─ 획득 성공 → DB 조회 → 캐시 SET → 락 해제
    │               │     └─ 획득 실패 → 짧은 대기 후 재시도 (캐시 재확인)
    │               │
    │               └─ DB에도 없으면 → Null 캐싱 SET + Bloom Filter 비갱신
    │
    └─(5) 응답 반환

[상품 수정 API]
    │
    ├─(1) DB UPDATE
    ├─(2) 캐시 DEL product:detail:{id}
    └─(3) (선택) 지연 이중 삭제: 500ms 후 비동기 DEL 재시도
```

---

## 2. 자료구조 선택

| 용도 | 선택 | 이유 |
|---|---|---|
| 상품 상세 캐시 | `String` (직렬화 JSON/Protobuf) | 상품 전체를 한 번에 읽어 반환하는 단순 조회. Hash는 필드별 부분 접근이 필요할 때 쓰는데, 현재 요구사항은 전체 조회이므로 불필요한 복잡도가 생김 |
| 존재하지 않는 ID 표식 | `String` ("NULL" 값) | Null Caching — 짧은 TTL로 부재 사실을 캐싱. 블룸 필터의 2차 방어선 |
| 분산 뮤텍스 (스탬피드 방지) | `String` + SET NX PX | 원자적 CAS. 획득 여부가 boolean이므로 String이면 충분 |
| 유효 상품 ID 필터 | RedisBloom `BF` (or 앱 측 Bloom) | 존재하는 ID 전체를 오탐 없이 필터링. 삭제 지원이 필요하면 CuckooFilter(CF) 대안 검토 |

**Hash를 선택하지 않은 이유**: 상품 상세는 필드 5~6개를 묶어 전체 반환하는 패턴이다. Hash는 필드 개수만큼 HGET 왕복이 생기거나 HGETALL로 전체를 읽어야 한다. HGETALL은 String보다 오버헤드가 있고, 필드별 TTL이 필요하지도 않으므로 String으로 직렬화 저장이 적합하다.

---

## 3. 키 네이밍 컨벤션

```
product:detail:{productId}          # 상품 캐시 본체
product:detail:{productId}:null     # 존재하지 않는 상품 표식 (Null Caching)
lock:product:detail:{productId}     # 스탬피드 방지 뮤텍스
product:bloom                       # Bloom Filter (전체 유효 상품 ID 저장)
```

**규칙**:
- 콜론(`:`) 구분자 사용 — Redis 관례이자 GUI 도구(RedisInsight 등)의 트리 표시 기준
- 네임스페이스 앞에서 뒤로 갈수록 구체화 (`product` → `detail` → `{id}`)
- 락 키는 `lock:` 프리픽스로 데이터 키와 명확히 분리

---

## 4. 문제 1: Cache Stampede (캐시 스탬피드)

### 문제 정의

인기 상품의 캐시가 만료되는 순간, 수백~수천 요청이 동시에 Cache MISS를 감지하고 모두 DB로 쏟아지는 현상. DB 쿼리가 10~50ms 걸리는 동안 요청이 쌓이면 DB 부하가 임계치를 초과할 수 있다.

### 해결책: 키별 뮤텍스 (Mutex Lock)

Cache MISS 시 재계산 권한을 단 하나의 요청에만 부여한다. 나머지는 짧게 대기 후 캐시를 재확인한다.

#### Redis 명령 시퀀스

```bash
# 1. 캐시 조회
GET product:detail:42

# 2. MISS이면 락 획득 시도 (원자적 SET NX)
SET lock:product:detail:42 {uuid} NX PX 3000

# 3-A. 락 획득 성공 → DB 조회 후 캐시 적재
#  (DB 조회 후)
SET product:detail:42 {json} EX {ttl_with_jitter}

# 락 해제 — uuid 검증 필수 (Lua로 원자화)
EVAL "
  if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
  else
    return 0
  end
" 1 lock:product:detail:42 {uuid}

# 3-B. 락 획득 실패 → 50~100ms 대기 후 캐시 재확인 (최대 3회)
#  재확인 후에도 MISS이면 DB 직접 조회 (최후 fallback)
```

#### 설계 포인트

| 항목 | 설정값 | 이유 |
|---|---|---|
| 락 TTL (`PX`) | 3,000ms (DB 쿼리 소요 × 3배) | DB가 50ms 걸린다면 150ms면 충분하나 여유 마진 확보. 락 홀더가 죽어도 자동 해제 |
| 락 값 | 요청별 UUID | 자신이 획득한 락만 해제. 타인 락을 실수로 DEL하는 것을 방지 |
| 락 해제 | Lua 스크립트 | GET + DEL을 원자적으로 수행. 두 명령 사이 타이밍 이슈 방지 |
| 재시도 횟수 | 최대 3회, 간격 50~100ms | 무한 대기 금지. 3회 후에도 캐시 없으면 DB fallback |
| DB fallback | 허용 | 락 홀더 장애 시 서비스 중단 방지. DB 부하 증가는 감시 알림으로 탐지 |

#### 트래픽 규모별 보완 옵션

트래픽이 더욱 극단적으로 증가한다면(단일 상품 수만 QPS 이상), 다음 계층을 추가한다:

1. **로컬(인프로세스) 캐시**: JVM Caffeine 등 앱 메모리에 수백ms~수초 TTL로 1차 캐시. Redis 요청 자체를 대폭 줄임
2. **논리 만료(stale-while-revalidate)**: 물리 TTL을 매우 길게(또는 무기한) 두고, 캐시 값 내부에 `logicalExpireAt` 필드를 저장. 논리 만료 감지 시 stale 값을 그대로 반환하면서 비동기로 갱신 — MISS가 아예 없어 latency가 가장 안정적. 구현 복잡도가 있으므로 단순 뮤텍스로 감당이 안 될 때 채택

---

## 5. 문제 2: Cache Penetration (캐시 관통)

### 문제 정의

존재하지 않는 상품 ID로의 요청은 항상 Cache MISS → DB 조회 → DB에도 없음 → 캐시에 저장 없음 → 다음 요청도 DB 행. 악의적이지 않더라도 트래픽 비율이 크면 DB 부담이 된다.

### 해결책: 2단계 방어 (Bloom Filter + Null Caching)

```
요청 → [1단계: Bloom Filter] → [2단계: Null Caching] → DB 조회
```

#### 1단계: Bloom Filter (대용량 필터)

유효한 상품 ID 전체를 Bloom Filter에 적재. 필터에 없는 ID는 DB 조회 없이 즉시 404 반환.

```bash
# 상품 등록 시 필터에 추가
BF.ADD product:bloom {productId}

# API 진입 시 확인
BF.EXISTS product:bloom {productId}
# → 0이면 즉시 404 반환 (DB 미조회)
# → 1이면 다음 단계 진행 (오탐 가능성 ~1%, 통과되면 실제 캐시/DB 확인)
```

**Bloom Filter 설정 기준**:

| 파라미터 | 권장값 | 이유 |
|---|---|---|
| 초기 capacity | 전체 상품 수 × 2 | 재구축 주기 전에 가득 차지 않도록 여유 |
| 오탐율 | 0.01 (1%) | 1%의 유효하지 않은 ID가 DB까지 도달하는 것은 허용. 더 낮추면 메모리 증가 |
| 재구축 주기 | 일 1회 오프피크 시간대 | 대량 상품 삭제로 false positive가 누적되면 Cuckoo Filter 전환 또는 주기 재구축 |

**RedisBloom 모듈이 없을 때**: 앱 측 라이브러리(Guava BloomFilter 등)를 인스턴스 메모리에 유지하거나, 주기적으로 Redis String에 직렬화 저장하여 공유. 이 경우 다중 인스턴스 간 동기화 설계 필요.

#### 2단계: Null Caching (단건 부재 표식)

Bloom Filter를 통과했으나 DB에도 없는 경우, 짧은 TTL로 부재 사실을 캐싱.

```bash
# DB에도 없을 때 저장
SET product:detail:{id}:null "1" EX 60

# 다음 요청 시
GET product:detail:{id}:null
# → 값 있으면 즉시 404 반환
```

**왜 메인 캐시 키와 분리하는가**: 메인 키(`product:detail:{id}`)에 `"NULL"` 문자열을 넣는 방식도 있으나, 역직렬화 시 타입 분기가 필요하고 실수로 실제 데이터와 혼동할 수 있다. 별도 키를 사용하면 존재 여부 확인이 명확하고 TTL을 독립적으로 관리할 수 있다.

#### 형식 검증 (진입점)

Bloom Filter 전에 기본 유효성 검사로 분명한 쓰레기 요청을 차단:

```kotlin
// 예시
if (productId <= 0) throw BadRequestException("유효하지 않은 상품 ID")
```

---

## 6. 문제 3: DB-캐시 정합성

### 문제 정의

상품 정보가 수정될 때 캐시와 DB가 일시적으로 불일치할 수 있다. 이 불일치 윈도우를 최소화하고, 불일치가 발생하더라도 자가 치유되어야 한다.

### 해결책: Cache-Aside with DEL + 지연 이중 삭제

#### 기본 전략: Write 시 캐시 DEL (갱신이 아닌 삭제)

```bash
# 상품 수정 순서
# 1. DB UPDATE 실행
# 2. 캐시 삭제
DEL product:detail:42
# → 다음 읽기가 DB에서 최신 값을 가져와 캐시 재적재
```

**왜 SET(갱신)이 아니라 DEL(삭제)인가**: 동시 수정 요청이 2건 이상 발생할 때, 두 요청이 서로 다른 순서로 캐시를 SET하면 나중에 진 오래된 값이 캐시에 영구적으로 남는다(stale 고착). DEL은 다음 읽기 시 DB에서 최신 값을 채우므로 자가 치유된다.

#### 보강: 지연 이중 삭제 (Double Deletion)

DB 커밋 직후 읽기 요청이 구 값을 캐시에 다시 써 넣는 레이스 컨디션을 커버한다.

```
타임라인:
  T1: 읽기 A → Cache MISS → DB에서 구 값 읽기 시작 (아직 캐시 적재 전)
  T2: 쓰기 B → DB UPDATE → DEL product:detail:42
  T3: 읽기 A → 구 값을 캐시에 SET (stale 값 재적재!)
  T4: 500ms 후 → 비동기 DEL product:detail:42 (stale 청소)
```

```kotlin
// 수정 API 처리
fun updateProduct(productId: Long, request: UpdateProductRequest) {
    productRepository.update(productId, request)           // DB 갱신
    redisTemplate.delete("product:detail:$productId")     // 즉시 DEL
    
    // 지연 이중 삭제 (비동기, 500ms 후)
    executor.schedule({
        redisTemplate.delete("product:detail:$productId")
    }, 500, TimeUnit.MILLISECONDS)
}
```

**지연 시간 기준**: DB 읽기 소요 최대치(예: 100ms)보다 충분히 크게 설정. 500ms는 대부분의 환경에서 안전한 값이나 서비스 환경에 맞게 측정 후 조정.

#### 최후 방어선: TTL

삭제 로직에 버그가 있거나 삭제 명령 실패 시에도, TTL이 만료되면 캐시가 자가 갱신된다. 이것이 바로 "모든 캐시 키에는 TTL이 있어야 한다"는 원칙의 이유다.

#### DEL 실패 처리

```
캐시 DEL 실패 → 재시도 큐 (비동기 재시도, 최대 3회)
                 → 실패 로그 기록 + 알림
                 → TTL 만료 후 자가 치유 (최후 방어)
```

#### 정합성 수준 요약

| 방식 | 불일치 윈도우 | 복잡도 | 권장 상황 |
|---|---|---|---|
| TTL 안전망만 | TTL 전체(예: 10분) | 낮음 | 수정 빈도가 매우 낮고 stale 허용도가 높은 데이터 |
| DB 커밋 후 DEL | 수 ms (레이스 가능성) | 보통 | 대부분의 서비스 (기본 채택) |
| DEL + 지연 이중 삭제 | 지연 시간(500ms) 이내로 단축 | 보통 | 상품 상세처럼 수정 직후 확인이 중요한 경우 |
| CDC 기반 무효화 | 거의 0 | 높음 | 다수 서비스가 DB를 공유하거나, 앱 코드 밖에서 DB가 수정되는 경우 |

---

## 7. TTL 전략 종합

| 키 | TTL | Jitter | 이유 |
|---|---|---|---|
| `product:detail:{id}` | 10분 (600초) | ±60초 | 5~15분이 히트율과 stale 허용의 균형점. jitter로 동시 만료 분산 |
| `product:detail:{id}:null` | 60초 | 없음 | 부재 표식은 짧게. 상품이 실제로 생성되면 60초 내 자가 갱신 |
| `lock:product:detail:{id}` | 3,000ms | 없음 | DB 쿼리 소요의 ~3배. 과도하게 길면 장애 복구 지연 |

**TTL with Jitter 구현 예시 (Kotlin)**:

```kotlin
val BASE_TTL = 600L  // 10분 (초)
val JITTER_RANGE = 120L  // ±120초 범위

fun productCacheTtl(): Long {
    return BASE_TTL + ThreadLocalRandom.current().nextLong(-JITTER_RANGE / 2, JITTER_RANGE / 2)
}

// 사용
redisTemplate.opsForValue().set(
    "product:detail:$productId",
    serializedProduct,
    productCacheTtl(),
    TimeUnit.SECONDS
)
```

---

## 8. 운영 설정 체크리스트

```bash
# maxmemory 설정 (캐시 용도이므로 반드시 설정)
maxmemory 4gb
maxmemory-policy allkeys-lfu          # 인기 상품(hot key)이 뚜렷하므로 LFU 우선

# 비동기 삭제 활성화 (big key DEL 시 블로킹 방지)
lazyfree-lazy-expire yes
lazyfree-lazy-eviction yes
lazyfree-lazy-user-del yes            # DEL을 UNLINK처럼 동작

# Latency 모니터링
latency-monitor-threshold 100         # 100ms 이상 이벤트 기록
slowlog-log-slower-than 10000         # 10ms 이상 명령 기록

# Bloom Filter 초기화 (RedisBloom)
BF.RESERVE product:bloom 0.01 {capacity}   # 오탐율 1%, capacity=전체 상품 수 × 2
```

**모니터링 지표**:

```bash
# 캐시 히트율 확인 (주기적으로)
redis-cli INFO stats | grep -E "keyspace_hits|keyspace_misses"
# 히트율 = hits / (hits + misses) — 80% 이상 목표

# Hot key 탐지 (LFU 정책 활성화 후)
redis-cli --hotkeys

# 만료 상태
redis-cli INFO stats | grep expired_keys   # 스파이크 시 jitter 효과 확인
```

---

## 9. 읽기 흐름 전체 의사코드

```kotlin
fun getProductDetail(productId: Long): ProductDetail {
    // 1. 형식 검증
    if (productId <= 0) throw BadRequestException("유효하지 않은 상품 ID")

    // 2. Bloom Filter 확인 (Redis 모듈 사용 시)
    if (!bloomFilterExists(productId)) {
        throw ProductNotFoundException(productId)
    }

    // 3. Null Cache 확인
    val nullKey = "product:detail:$productId:null"
    if (redisTemplate.hasKey(nullKey)) {
        throw ProductNotFoundException(productId)
    }

    // 4. 메인 캐시 조회
    val cacheKey = "product:detail:$productId"
    val cached = redisTemplate.opsForValue().get(cacheKey)
    if (cached != null) {
        return deserialize(cached)
    }

    // 5. 스탬피드 방지 뮤텍스
    val lockKey = "lock:product:detail:$productId"
    val lockValue = UUID.randomUUID().toString()
    val lockAcquired = redisTemplate.opsForValue()
        .setIfAbsent(lockKey, lockValue, 3, TimeUnit.SECONDS)

    if (lockAcquired == true) {
        try {
            // 락 획득 → DB 조회
            val product = productRepository.findById(productId)

            if (product == null) {
                // 존재하지 않는 상품 → Null 캐싱
                redisTemplate.opsForValue().set(nullKey, "1", 60, TimeUnit.SECONDS)
                throw ProductNotFoundException(productId)
            }

            // 캐시 적재 (TTL with jitter)
            redisTemplate.opsForValue().set(cacheKey, serialize(product), productCacheTtl(), TimeUnit.SECONDS)
            return product
        } finally {
            releaseLockWithLua(lockKey, lockValue)  // Lua로 uuid 검증 후 DEL
        }
    } else {
        // 락 획득 실패 → 대기 후 재확인 (최대 3회)
        repeat(3) {
            Thread.sleep(ThreadLocalRandom.current().nextLong(50, 100))
            val retried = redisTemplate.opsForValue().get(cacheKey)
            if (retried != null) return deserialize(retried)
            if (redisTemplate.hasKey(nullKey)) throw ProductNotFoundException(productId)
        }

        // 최종 fallback: DB 직접 조회 (락 홀더 장애 대비)
        return productRepository.findById(productId)
            ?: throw ProductNotFoundException(productId)
    }
}
```

---

## 10. 안티패턴 자가 검진

이 설계가 다음 안티패턴을 회피하는지 확인한다.

| 안티패턴 | 이 설계에서의 해소 |
|---|---|
| TTL 없는 캐시 키 | 모든 키에 TTL 명시 (섹션 7) |
| 대량 키의 동시 만료 | TTL jitter 적용 (±120초) |
| 동시 재계산(스탬피드) | 뮤텍스 락 + 재시도 로직 |
| 없는 키로 DB 폭주 | Bloom Filter + Null Caching 2단계 방어 |
| 수정 후 stale 영구화 | DEL(SET 아님) + 지연 이중 삭제 + TTL 안전망 |
| 락 해제 시 타인 락 DEL | Lua 스크립트로 uuid 검증 후 DEL |
| hot key 방치 | LFU eviction + 로컬 캐시 추가 계층(필요 시) |
| check-then-act 원자성 파괴 | SET NX PX (원자적), 락 해제 Lua (원자적) |
| maxmemory 미설정 | `maxmemory 4gb` + `allkeys-lfu` 명시 |

---

## 변경 이력

| 날짜 | 내용 |
|---|---|
| 2026-06-11 | 초안 작성 — Stampede(뮤텍스), Penetration(BF+Null), 정합성(DEL+이중삭제) 설계 포함 |
