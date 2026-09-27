# 게임 리더보드 Redis 설계안

**작성일**: 2026-06-11  
**대상 독자**: 백엔드 엔지니어링 팀

---

## 1. 요구사항 정리 및 전제 조건

### 기능 요구사항

| # | 기능 | 설명 |
|---|---|---|
| R1 | 상위 100명 랭킹 조회 | 점수 내림차순, 동점 시 먼저 달성한 유저가 우위 |
| R2 | 특정 유저 순위 조회 | 단건, 1-based 순위 반환 |
| R3 | 특정 유저 주변 ±10명 조회 | 해당 유저 포함 최대 21명 |

### 합리적 가정 (명세서에 없는 항목)

| 항목 | 가정 값 | 근거 |
|---|---|---|
| 유저 수 | 100만 (1,000,000) | 명세 기준 |
| 점수 갱신 빈도 | 초당 1,000~5,000회 | 액티브 게임 기준 현실적 추정 |
| 랭킹 조회 QPS | 초당 10,000회 | 읽기가 쓰기보다 5~10배 많은 일반적 패턴 |
| 점수 범위 | 0 ~ 10,000,000 (int) | 게임 점수 상한 가정 |
| 점수 달성 시각 기록 단위 | 초 (Unix timestamp) | 밀리초 불필요, 설명은 아래 비트 예산 절 참조 |
| TTL | 없음 (시즌 종료 시 키 교체) | 리더보드는 시즌 단위로 관리 |
| 배포 환경 | Redis Sentinel (단일 인스턴스 + HA) | 100만 멤버 ZSET ≈ 150~200MB로 단일 인스턴스에 충분히 수용. Cluster 불필요 |

---

## 2. 자료구조 선택: Sorted Set

### 선택 이유

리더보드의 핵심 액세스 패턴은 **score 기반 정렬 + 순위 범위 조회**다. Redis Sorted Set은 이를 위해 설계된 유일한 자료구조로, 아래 세 연산이 모두 O(log N) 이내다.

- `ZADD`: 점수 갱신 O(log N)
- `ZREVRANK`: 단일 유저 순위 조회 O(log N)
- `ZRANGE ... REV`: 범위 랭킹 조회 O(log N + M)

### 탈락 대안

| 대안 | 탈락 이유 |
|---|---|
| Hash + 정렬 | 정렬을 Redis 밖(애플리케이션)에서 해야 함. 100만 건 매번 정렬 불가 |
| String × 100만 키 | 순위 범위 조회 불가. SCAN + 전수 비교 = O(N) 블로킹 |
| List | 삽입/삭제 시 O(N). 점수 갱신마다 위치를 새로 찾아야 함 |
| Bitmap / HLL | 순위 정보 보존 불가 |

---

## 3. 동점 처리 설계 — 합성 Score

### 문제

Redis Sorted Set의 score는 `double`(IEEE 754 배정밀도)이며, 동점 멤버는 **사전순(lex)**으로 정렬된다. "먼저 달성한 유저가 더 높은 순위" 요건을 자연수 score만으로는 충족할 수 없다.

### 해법: 시간 보수를 소수부로 합성

```
composite_score = game_score + (1 - timestamp / MAX_TS)
```

구체적으로:

```
MAX_TS  = 2_000_000_000  (2033년 이후 게임에선 상향 조정)
composite_score = game_score + (1.0 - unix_timestamp_seconds / MAX_TS)
```

**예시**:
- 유저 A: 점수 5000, 달성 시각 1_718_000_000 → `5000 + (1 - 1718000000/2000000000)` = `5000 + 0.141` = **5000.141**
- 유저 B: 점수 5000, 달성 시각 1_718_050_000 → `5000 + (1 - 1718050000/2000000000)` = `5000 + 0.1409...` = **5000.1409**
- A의 score > B의 score → A가 더 높은 순위 ✓ (먼저 달성했으므로)

### 비트 예산 검증

`double`은 가수부 52비트 → 정수 2^53 ≈ 9 × 10^15까지 오차 없음.

- game_score 상한: 10,000,000 (10^7)
- 소수부: `1 - ts/MAX_TS` 는 항상 `(0, 1)` 구간
- double은 정수부 10^7과 소수부 6자리 이상을 동시에 정확하게 표현 가능 → **비트 예산 충분**

### 점수 갱신 시 주의

유저의 점수가 갱신될 때는 그 시점의 새 timestamp를 함께 재계산해 ZADD한다. `ZADD ... GT` 옵션을 사용해 점수가 실제로 오른 경우에만 갱신한다.

```redis
ZADD game:lb:s1 GT <new_composite_score> user:42
```

---

## 4. 키 설계

### 네이밍 컨벤션

```
{서비스}:{도메인}:{식별자}
```

| 키 | 타입 | 설명 |
|---|---|---|
| `game:lb:{season}` | Sorted Set | 리더보드 본체. season = 시즌 ID (예: `s1`, `2026q2`) |

**예**: `game:lb:s1`

### 단일 키 vs 샤딩 여부 판단

100만 멤버 × 멤버당 ~150B(score 8B + 멤버 문자열 + 내부 구조 오버헤드) ≈ **150~200MB**. 단일 Redis 인스턴스 메모리(통상 수~수십 GB) 내에 충분히 수용된다. **단일 키로 운영 가능하며, Cluster 샤딩 불필요.**

단, 미래에 유저 수가 수천만 명을 넘거나 Cluster 환경으로 이전할 경우 `game:lb:{season}:{shard_id}` 방식으로 shard 분할이 필요하다(7절 참조).

### 인코딩 확인

100만 멤버는 `zset-max-listpack-entries` 기본값(128)을 크게 초과하므로 **skiplist + hashtable** 인코딩으로 동작한다. listpack 최적화는 이 규모에서 적용되지 않으며, 이는 정상이다.

---

## 5. 명령어 레시피

### 5.1 점수 갱신 (Write Path)

```redis
-- composite_score 계산은 애플리케이션에서 수행
-- game_score = 5000, unix_timestamp = 1718000000
-- composite_score = 5000 + (1.0 - 1718000000 / 2000000000) = 5000.141

ZADD game:lb:s1 GT 5000.141 user:42
```

- `GT` 옵션: 새 score가 기존보다 클 때만 갱신. 점수가 낮아지는 경우(버그·취소 등) 방어.
- `NX` 옵션: 유저가 처음 점수를 기록하는 경우엔 `GT` 대신 `NX`를 사용해 최초 등록 처리 가능. 또는 초기값 0으로 미리 등록한다면 `GT`만 사용.

### 5.2 R1: 상위 100명 랭킹 조회

```redis
ZRANGE game:lb:s1 0 99 REV WITHSCORES
```

- `REV`: 점수 내림차순 (높은 점수 = 낮은 index)
- `WITHSCORES`: 점수도 함께 반환
- 복잡도: **O(log N + 100)** — N=100만이어도 수 μs

애플리케이션에서 composite_score를 역산해 표시용 game_score를 얻는다:

```kotlin
fun compositeToGameScore(composite: Double): Int = composite.toInt()
fun compositeToTimestamp(composite: Double, maxTs: Long): Long {
    val fraction = composite - composite.toLong()
    return ((1.0 - fraction) * maxTs).toLong()
}
```

### 5.3 R2: 특정 유저 순위 조회

```redis
ZREVRANK game:lb:s1 user:42
-- Redis 7.2+: WITHSCORE 옵션으로 순위와 점수 한 번에
ZREVRANK game:lb:s1 user:42 WITHSCORE
```

- 반환값: 0-based 인덱스. 애플리케이션에서 `rank = result + 1`로 1-based 변환
- 반환값이 `nil`이면 리더보드에 등재되지 않은 유저
- 복잡도: **O(log N)**

### 5.4 R3: 특정 유저 주변 ±10명 조회

두 단계 연산. Redis 왕복을 최소화하기 위해 **Pipeline**으로 묶는다.

```redis
-- Step 1: 유저 순위 조회 (0-based)
ZREVRANK game:lb:s1 user:42
-- 결과: rank (예: 150)

-- Step 2: 같은 Pipeline 내 — rank 결과 확인 후 범위 조회
-- start = max(0, rank - 10), end = rank + 10
ZRANGE game:lb:s1 140 160 REV WITHSCORES
```

경계 처리:

```kotlin
fun neighborRange(rank: Int, window: Int = 10, total: Int): Pair<Int, Int> {
    val start = maxOf(0, rank - window)
    val end   = minOf(total - 1, rank + window)
    return start to end
}
```

- 복잡도: **O(log N + 21)** (Step 2)
- ZREVRANK 결과가 `nil`이면 "랭킹 없음" 처리 후 조회 생략

---

## 6. 메모리 추정

### 멤버당 바이트

| 항목 | 크기 |
|---|---|
| score (double) | 8B |
| 멤버 문자열 (`user:42`, 최대 `user:1000000` ≈ 12자) | ~20B |
| skiplist node 오버헤드 | ~64B |
| hashtable entry | ~32B |
| **소계** | **~124B** |

### 전체 추정

```
1,000,000 멤버 × 124B ≈ 124MB
+ 키 메타데이터, 인코딩 오버헤드 여유 20%
≈ 150MB
```

**단일 Redis 인스턴스에서 운영 가능.**  
인스턴스 maxmemory 설정 시 리더보드 외 다른 키 공간도 고려해 총 메모리의 60~70%로 설정 권장.

### MEMORY USAGE로 실측

```redis
MEMORY USAGE game:lb:s1 SAMPLES 0
```

프로덕션 투입 전 스테이징에서 실측해 추정과 비교할 것.

---

## 7. 성능 고려사항

### 7.1 명령 복잡도 요약

| 연산 | 명령 | 복잡도 | 100만 멤버에서 예상 latency |
|---|---|---|---|
| 점수 갱신 | `ZADD GT` | O(log N) | < 1ms |
| 상위 100 조회 | `ZRANGE ... REV` | O(log N + 100) | < 1ms |
| 단건 순위 조회 | `ZREVRANK` | O(log N) | < 1ms |
| 주변 ±10 조회 | `ZREVRANK` + `ZRANGE` | O(log N) × 2 | < 2ms (pipeline) |

### 7.2 Hot Key 대응

리더보드 키 `game:lb:s1` 하나에 **초당 10,000+ 읽기**가 집중될 수 있다. 이는 전형적인 hot key 시나리오다.

**1단계 (권장): 로컬 캐시**
- 상위 100명 조회(R1)는 초 단위 TTL의 인프로세스 캐시로 흡수. 정확도보다 처리량이 중요한 타임라인에 적합.
- R2·R3(개인 순위)는 유저별 캐시 필요 → 캐시 비용 대비 효과 미미. Redis 직접 조회 권장.

**2단계: 읽기 Replica 분산**
- Redis Sentinel 구성에서 읽기 전용 replica에 R1·R3를 라우팅.
- 복제 지연(수 ms) 허용 여부 사전 결정 필요.

**3단계 (필요 시): 키 복제**
- `game:lb:s1:copy:0` ~ `game:lb:s1:copy:N`에 동일 데이터 N벌. 읽기 시 랜덤 선택.
- 쓰기가 N배 증가하고 정합성 관리가 복잡해지므로, 1·2단계 적용 후에도 병목이면 검토.

### 7.3 주변 ±10 조회 최적화 (Pipeline)

R3는 필연적으로 두 번의 Redis 왕복이 필요하다. 애플리케이션에서 반드시 **Pipeline**으로 묶어 RTT를 1회로 줄인다.

```kotlin
// Spring Data Redis 예시
val results = redisTemplate.executePipelined {
    val ops = it as RedisOperations<String, String>
    ops.opsForZSet().reverseRank("game:lb:s1", "user:42")
    // rank 결과는 pipeline callback 종료 후 results[0]에서 꺼내 ZRANGE 추가 호출
    null
}
// rank가 확정되면 ZRANGE 단건 호출 (추가 왕복 1회)
```

두 명령이 순서 의존성(rank → ZRANGE 범위 계산)을 가지므로 완전 1왕복은 불가능하다. 대신 Lua 스크립트로 단일 원자 호출도 가능하나, 스크립트 실행 중 서버 전체가 블록되므로 단순 pipeline을 권장한다.

### 7.4 쓰기 처리량

초당 5,000 ZADD는 단일 Redis 스레드에서 충분히 처리 가능하다(Redis는 초당 수십만 명령 처리). 단, 향후 10배 이상 성장이 예상되면 시즌/리그별 키 분리로 쓰기도 자연 분산된다.

---

## 8. 운영 고려사항

### 8.1 TTL 전략

리더보드 키에 TTL을 설정하지 않는다. 시즌 종료 시 다음 중 하나를 선택한다.

- **키 교체**: 신규 시즌 시작 시 `game:lb:s2` 신규 생성. 이전 시즌 키는 집계 완료 후 `UNLINK game:lb:s1`으로 비동기 삭제.
- **아카이빙**: 종료된 리더보드는 별도 RDB 스냅샷으로 보관 후 삭제.

`DEL` 대신 반드시 `UNLINK`를 사용한다. 100만 멤버 삭제는 `DEL`로 하면 서버를 수십~수백 ms 블로킹할 수 있다.

### 8.2 Persistence

리더보드 데이터는 "잃으면 아픈 데이터"에 해당한다. 복구 불가 시 재계산 비용이 크다.

권장 설정:
```
appendonly yes
appendfsync everysec
aof-use-rdb-preamble yes   # hybrid — 복구 속도 확보
save 900 1                 # RDB 백업도 병행
```

백업(BGSAVE)은 replica에서 수행해 master fork 지연 회피.

### 8.3 Persistence 없이 운영하는 경우

게임 점수 원본이 RDBMS 등 별도 저장소에 있고 Redis는 순수 집계 캐시로 쓰는 경우, persistence 없이 운영 가능하다. Redis 재시작/장애 시 원본 DB에서 ZADD 배치 재적재 로직을 미리 구현해 둔다.

### 8.4 maxmemory 설정

```
maxmemory 2gb              # 리더보드 150MB + 기타 키 + 여유분
maxmemory-policy noeviction  # 리더보드는 캐시가 아닌 데이터 — 임의 eviction 금지
```

### 8.5 모니터링 지표

| 지표 | 확인 방법 | 이상 신호 |
|---|---|---|
| 리더보드 키 메모리 | `MEMORY USAGE game:lb:s1` | 예상치(~150MB)의 2배 이상 |
| 느린 명령 | `SLOWLOG GET 20` | ZADD·ZRANGE가 10ms 이상 |
| 복제 지연 | `INFO replication`의 `lag` 필드 | 1초 이상 |
| 메모리 단편화 | `INFO memory`의 `mem_fragmentation_ratio` | 1.5 이상 또는 1 미만 |
| 히트율 | `INFO stats`의 `keyspace_hits/misses` | miss 급증 |

---

## 9. Cluster 확장 시나리오 (참고)

현재 스펙(100만 유저)에서는 불필요하지만, 유저가 수천만 명으로 성장하면 단일 키가 빅 키 임계(수 GB)를 넘을 수 있다. 이 때 Cluster + 샤딩 전략:

```
game:lb:{season}:{shard_id}   # shard_id = user_id % N (N = 샤드 수)
```

샤딩 시 주의사항:
- 상위 100명 조회는 각 샤드의 상위 100명을 모아 애플리케이션에서 머지 정렬 필요 (fan-out).
- 단일 유저 순위는 "자신의 샤드 내 순위 + 상위 샤드들의 멤버 수 합산" 방식으로 근사 계산.
- Cluster에서 멀티키 연산 불가 제약 고려.

---

## 10. 구현 체크리스트

- [ ] composite_score 계산 로직 단위 테스트 (동점 경계, double 정밀도 검증)
- [ ] ZADD `GT` 옵션 적용 확인 (점수 감소 방어)
- [ ] ZREVRANK `nil` 반환 처리 (미등록 유저 예외 처리)
- [ ] R3 주변 조회 경계 처리 (rank=0, rank=끝 등)
- [ ] Pipeline 적용 (R3)
- [ ] `MEMORY USAGE game:lb:s1`으로 스테이징 실측
- [ ] `UNLINK`로 안전한 키 삭제 확인
- [ ] AOF + RDB hybrid persistence 설정
- [ ] `maxmemory` + `noeviction` 설정
- [ ] SLOWLOG 임계값 설정 (`slowlog-log-slower-than 5000`)
- [ ] 시즌 교체 절차 runbook 작성

---

## 11. 요약

| 항목 | 결정 |
|---|---|
| 자료구조 | Sorted Set (`game:lb:{season}`) |
| 동점 처리 | `composite = game_score + (1 - ts/MAX_TS)`, 소수부로 시간 역순 인코딩 |
| 상위 100 | `ZRANGE ... 0 99 REV WITHSCORES` O(log N + 100) |
| 단건 순위 | `ZREVRANK` O(log N), 0-based → +1 변환 |
| 주변 ±10 | `ZREVRANK` + `ZRANGE` Pipeline, 경계 clamp 처리 |
| 메모리 | ~150MB (100만 멤버 기준) |
| Hot Key 대응 | 인프로세스 캐시(R1) + 읽기 replica(필요 시) |
| 토폴로지 | Redis Sentinel (HA, Cluster 불필요) |
| Persistence | AOF everysec + RDB hybrid |
| 시즌 교체 | 키 교체 방식, 구 시즌 `UNLINK` |
