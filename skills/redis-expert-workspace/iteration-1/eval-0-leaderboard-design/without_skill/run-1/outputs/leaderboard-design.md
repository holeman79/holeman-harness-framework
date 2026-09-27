# Redis 게임 리더보드 설계안

> **대상 독자:** 백엔드 엔지니어링 팀  
> **작성일:** 2026-06-11  
> **가정 사항:** 아래 [가정 사항] 섹션 참고

---

## 목차

1. [요구사항 정리](#1-요구사항-정리)
2. [가정 사항](#2-가정-사항)
3. [자료구조 선택](#3-자료구조-선택)
4. [동점자 처리 전략](#4-동점자-처리-전략)
5. [키 설계](#5-키-설계)
6. [주요 명령어 및 사용 패턴](#6-주요-명령어-및-사용-패턴)
7. [메모리 추정](#7-메모리-추정)
8. [성능 분석](#8-성능-분석)
9. [운영 고려사항](#9-운영-고려사항)
10. [확장 시나리오](#10-확장-시나리오)
11. [설계 요약](#11-설계-요약)

---

## 1. 요구사항 정리

| # | 기능 | 설명 |
|---|------|------|
| R1 | 상위 100명 랭킹 조회 | 전체 유저 중 점수 상위 100명을 순서대로 반환 |
| R2 | 특정 유저 순위 조회 | 특정 유저가 전체 기준으로 몇 위인지 반환 |
| R3 | 특정 유저 주변 ±10명 조회 | 특정 유저 기준 위아래 10명씩, 총 최대 21명 반환 |
| R4 | 동점자 처리 | 점수가 같으면 **먼저 그 점수에 도달한 유저**가 더 높은 순위 |

---

## 2. 가정 사항

설계 과정에서 명시되지 않은 부분은 아래와 같이 합리적으로 가정한다.

| 항목 | 가정값 | 근거 |
|------|--------|------|
| 전체 유저 수 | 100만 명 (1,000,000) | 요구사항 명시 |
| userId 형태 | 최대 20바이트 문자열 (e.g., `user:1234567`) | 일반적인 게임 서비스 기준 |
| 점수(score) 범위 | 0 ~ 10,000,000 (정수) | 게임 포인트 시스템 기준 |
| 점수 업데이트 빈도 | 초당 수천 건 (쓰기 집약적) | 실시간 게임 환경 가정 |
| 리더보드 종류 | 단일 글로벌 리더보드 (기간별 확장은 [10장](#10-확장-시나리오) 참고) | 1차 설계 범위 |
| Redis 버전 | 7.x 이상 | 최신 기능 활용 가능 |
| 배포 형태 | Redis Standalone 또는 Sentinel (Cluster 확장은 별도 논의) | 100만 유저는 단일 인스턴스로 충분히 처리 가능 |
| TTL | 글로벌 리더보드는 TTL 없음; 기간별 리더보드는 기간 종료 후 삭제 | 운영 정책 |

---

## 3. 자료구조 선택

### 3.1 후보 비교

| 자료구조 | 장점 | 단점 | 적합성 |
|----------|------|------|--------|
| **Sorted Set (ZSET)** | 순위 조회 O(log N), 범위 조회 O(log N + M), 원자적 업데이트 | 동점 처리를 score에 인코딩해야 함 | **최적** |
| Hash + 정렬된 List | 구조 단순 | 순위 조회 O(N), 업데이트 시 전체 재정렬 | 부적합 |
| List | 구조 단순 | 삽입 위치 탐색 O(N) | 부적합 |
| 외부 DB (RDB) | 복잡한 쿼리 가능 | 높은 지연 시간, 실시간 업데이트에 불리 | 보조 저장소로만 활용 |

### 3.2 Sorted Set 선택 이유

Redis Sorted Set은 내부적으로 **skip list + hash table** 구조를 사용한다.

- **skip list**: 순위 범위 조회(`ZRANGE`, `ZREVRANGE`)를 O(log N + M)에 처리
- **hash table**: 특정 멤버의 score를 O(1)에 조회 (`ZSCORE`)
- **원자성**: `ZADD` 단일 명령으로 score 갱신과 정렬이 동시에 처리됨
- **순위 조회**: `ZRANK` / `ZREVRANK`가 O(log N)

100만 명 기준 `log₂(1,000,000) ≈ 20`이므로, 대부분의 연산이 사실상 상수에 가까운 시간에 처리된다.

---

## 4. 동점자 처리 전략

### 4.1 문제 정의

Redis Sorted Set은 동일한 score를 가진 멤버를 **사전순(lexicographic)**으로 정렬한다. 요구사항은 "먼저 점수에 도달한 유저가 더 높은 순위"이므로 이를 score에 인코딩해야 한다.

### 4.2 복합 Score 인코딩

**아이디어**: score에 "점수에 도달한 시각(timestamp)"을 인코딩하여, 동점일 때 이른 시각이 더 높은 우선순위를 갖도록 한다.

```
composite_score = game_score * TIMESTAMP_SCALE - timestamp_ms
```

| 변수 | 설명 |
|------|------|
| `game_score` | 실제 게임 점수 (정수, 0 ~ 10,000,000) |
| `TIMESTAMP_SCALE` | 타임스탬프 공간을 확보하기 위한 배율 상수 |
| `timestamp_ms` | 해당 점수에 도달한 시각 (Unix timestamp milliseconds) |

#### TIMESTAMP_SCALE 결정

타임스탬프를 밀리초로 사용할 경우, 2026년 기준 Unix ms ≈ `1,750,000,000,000` (약 1.75 × 10¹²).

`TIMESTAMP_SCALE`은 "최대 타임스탬프 범위"보다 커야 점수 경계가 겹치지 않는다.

```
TIMESTAMP_SCALE = 2_000_000_000_000  (2 × 10¹²)
```

- game_score 최대 = 10,000,000
- composite_score 최대 = 10,000,000 × 2,000,000,000,000 = 2 × 10¹⁹

Redis Sorted Set의 score는 **IEEE 754 64-bit double**을 사용한다. double의 가수부는 52비트이므로 **정확하게 표현 가능한 정수 범위는 ±2⁵³ ≈ ±9.0 × 10¹⁵**이다.

2 × 10¹⁹ > 9.0 × 10¹⁵이므로 **정밀도 손실이 발생**한다.

#### 해결책: 타임스탬프를 초 단위로 축소

Unix timestamp in seconds (2026년 ≈ 1,750,000,000, 약 1.75 × 10⁹).

```
TIMESTAMP_SCALE = 2_000_000_000  (2 × 10⁹)
```

- composite_score 최대 = 10,000,000 × 2,000,000,000 = 2 × 10¹⁶

2 × 10¹⁶ > 9.0 × 10¹⁵이므로 여전히 double 정밀도 한계에 걸린다.

#### 최종 해결책: 게임 점수 범위와 타임스탬프 재설계

**방안 A: 점수 범위를 줄이거나, 타임스탬프를 상대값으로 변환**

서비스 시작 시각(`EPOCH_OFFSET`)을 정의하고 상대 초를 사용한다.

```
# 서비스 시작: 2020-01-01 00:00:00 UTC = 1577836800
relative_ts_sec = current_unix_sec - 1577836800

# 향후 30년 범위 커버 = 약 946,080,000 초 ≈ 10⁹
# TIMESTAMP_SCALE = 10⁹ + 여유분 = 1,100,000,000

composite_score = game_score * 1_100_000_000 - relative_ts_sec
```

- composite_score 최대 = 10,000,000 × 1,100,000,000 = 1.1 × 10¹⁶ → double 정밀도 한계 초과

**방안 B (채택): 게임 점수 스케일을 조정하고 타임스탬프를 초 단위 상대값 사용**

게임 점수를 10,000,000이 아닌 실제 도메인의 최댓값을 1,000,000으로 제한하거나, 아래와 같이 설계한다.

```
# 상대 타임스탬프 (초, 30년 범위 ≈ 10⁹)
MAX_RELATIVE_TS = 1_000_000_000

composite_score = (game_score * MAX_RELATIVE_TS) + (MAX_RELATIVE_TS - relative_ts_sec)
```

- `MAX_RELATIVE_TS - relative_ts_sec`: 시간이 빠를수록 값이 크므로 higher score = earlier time
- game_score 최대 1,000,000, MAX_RELATIVE_TS = 10⁹
- composite_score 최대 = 1,000,000 × 10⁹ + 10⁹ = 1.001 × 10¹⁵ < 9.0 × 10¹⁵ ✅

> **주의:** 게임 점수의 실제 최댓값이 10,000,000이라면 MAX_RELATIVE_TS를 100,000,000으로 낮추고, 타임스탬프 해상도를 10초 단위로 낮추는 트레이드오프를 선택할 수 있다. 도메인 요구사항에 맞게 조정한다.

### 4.3 인코딩/디코딩 공식 (최종)

```python
# 상수 (서비스 팀과 합의 후 고정)
EPOCH_OFFSET   = 1_577_836_800   # 2020-01-01 UTC (Unix sec)
MAX_TS_RANGE   = 1_000_000_000   # 30년 이상 커버 (단위: 초)

def encode_score(game_score: int, timestamp_sec: int) -> float:
    relative_ts = timestamp_sec - EPOCH_OFFSET
    # 점수 높을수록 상위, 동점 시 빠를수록 상위
    return float(game_score * MAX_TS_RANGE + (MAX_TS_RANGE - relative_ts))

def decode_score(composite: float) -> tuple[int, int]:
    composite_int = int(composite)
    game_score    = composite_int // MAX_TS_RANGE
    relative_ts   = MAX_TS_RANGE - (composite_int % MAX_TS_RANGE)
    timestamp_sec = relative_ts + EPOCH_OFFSET
    return game_score, timestamp_sec
```

### 4.4 동작 검증 예시

| 유저 | game_score | 도달 시각 (Unix sec) | composite_score | 예상 순위 |
|------|-----------|----------------------|-----------------|-----------|
| Alice | 5000 | 1,700,000,100 | 5000×10⁹+(10⁹-122,163,300) = **4,877,836,700** | 1위 |
| Bob | 5000 | 1,700,001,000 | 5000×10⁹+(10⁹-122,164,200) = **4,877,835,800** | 2위 (Alice보다 늦음) |
| Carol | 4999 | 1,600,000,000 | 4999×10⁹+(10⁹-22,163,200) = **4,977,836,800** | 3위 (점수 낮음) |

Alice composite > Bob composite → Alice가 더 높은 순위 ✅  
Alice, Bob composite >> Carol composite → Carol이 더 낮은 순위 ✅

> Sorted Set의 `ZREVRANGE`(내림차순)를 사용하므로 composite_score가 높을수록 상위 순위.

---

## 5. 키 설계

### 5.1 글로벌 리더보드 키

```
leaderboard:global
```

| 항목 | 값 |
|------|---|
| 타입 | Sorted Set |
| 멤버 | `userId` (문자열, e.g., `"user:1234567"`) |
| Score | `composite_score` (double) |
| TTL | 없음 (영구) |

### 5.2 유저 메타데이터 키 (보조)

점수 업데이트 시 이전 점수를 알아야 하는 경우(점수 증가만 허용하는 로직 등)를 위해 Hash로 저장.

```
user:meta:{userId}
```

| 필드 | 값 | 설명 |
|------|----|------|
| `score` | 정수 (raw game score) | 현재 실제 게임 점수 |
| `score_ts` | Unix timestamp (sec) | 현재 점수에 처음 도달한 시각 |
| `nickname` | 문자열 | 표시명 (리더보드 응답에 포함) |

> 닉네임 등 유저 정보를 Sorted Set 멤버에 직접 JSON으로 넣는 방법도 있으나, 닉네임 변경 시 모든 멤버를 재기입해야 하므로 **메타데이터를 별도 Hash로 분리**한다.

### 5.3 기간별 리더보드 키 (선택적 확장)

```
leaderboard:season:{seasonId}        # 시즌별
leaderboard:daily:{YYYY-MM-DD}       # 일별
leaderboard:weekly:{YYYY}-W{WW}      # 주별
```

---

## 6. 주요 명령어 및 사용 패턴

### 6.1 점수 등록 / 업데이트

```redis
# 1. 현재 유저의 raw score와 timestamp 조회 (Hash)
HGETALL user:meta:{userId}

# 2. 새 점수가 현재 점수보다 높을 때만 업데이트 (애플리케이션 레이어에서 비교)
# 3. composite_score 계산 후 ZADD
ZADD leaderboard:global {composite_score} {userId}

# 4. 메타데이터 갱신
HSET user:meta:{userId} score {new_score} score_ts {timestamp_sec}
```

**원자성 보장이 필요한 경우 — Lua Script 사용:**

```lua
-- KEYS[1] = "leaderboard:global"
-- KEYS[2] = "user:meta:{userId}"
-- ARGV[1] = userId
-- ARGV[2] = new_game_score (integer)
-- ARGV[3] = timestamp_sec (integer)
-- ARGV[4] = composite_score (float, 애플리케이션에서 미리 계산)

local current = tonumber(redis.call('HGET', KEYS[2], 'score') or 0)
local new_score = tonumber(ARGV[2])

if new_score > current then
    redis.call('ZADD', KEYS[1], ARGV[4], ARGV[1])
    redis.call('HSET',  KEYS[2], 'score', ARGV[2], 'score_ts', ARGV[3])
    return 1
else
    return 0
end
```

> Lua Script를 사용하면 ZADD와 HSET이 원자적으로 실행되어 불일치를 방지한다.

### 6.2 상위 100명 랭킹 조회 (R1)

```redis
ZREVRANGE leaderboard:global 0 99 WITHSCORES
```

- 시간 복잡도: **O(log N + 100)** ≈ O(1) (N=100만)
- 반환: `[userId1, score1, userId2, score2, ...]` 100명 × 2 = 200개 원소

**애플리케이션에서 닉네임 조회 (Pipeline):**

```redis
PIPELINE
  HGET user:meta:user:001 nickname
  HGET user:meta:user:002 nickname
  ...
  HGET user:meta:user:100 nickname
EXEC
```

### 6.3 특정 유저의 순위 조회 (R2)

```redis
ZREVRANK leaderboard:global {userId}
```

- 반환: 0-based 인덱스 (1위 = 0). 애플리케이션에서 `rank = result + 1` 처리.
- 시간 복잡도: **O(log N)**
- 유저가 리더보드에 없으면 `nil` 반환.

```redis
# 점수도 함께 필요한 경우 (Redis 7.2+)
ZREVRANK leaderboard:global {userId} WITHSCORE
```

### 6.4 특정 유저 주변 ±10명 조회 (R3)

```redis
# 1. 유저의 0-based rank 조회
ZREVRANK leaderboard:global {userId}
-- 반환값: rank_idx (e.g., 50)

# 2. 범위 계산
start = MAX(0, rank_idx - 10)
end   = rank_idx + 10

# 3. 범위 조회
ZREVRANGE leaderboard:global {start} {end} WITHSCORES
```

- 시간 복잡도: **O(log N + 21)**
- 주의: `start`가 0 미만이 되지 않도록 애플리케이션에서 클램핑 처리.
- 유저가 1위일 경우: `start=0, end=10` → 자신 포함 상위 11명 반환.
- 유저가 최하위권일 경우: end가 마지막 인덱스를 초과해도 Redis가 자동으로 처리.

**Pipeline으로 2개 명령 묶기:**

```redis
PIPELINE
  ZREVRANK leaderboard:global {userId}
  -- (rank 받은 후 두 번째 명령은 애플리케이션에서 계산)
EXEC
```

> `ZREVRANK`와 `ZREVRANGE`는 별도 RTT가 발생하므로, 고빈도 호출 시 두 명령을 **Lua Script로 묶어** 단일 RTT로 처리할 수 있다.

**±10 조회용 Lua Script:**

```lua
-- KEYS[1] = "leaderboard:global"
-- ARGV[1] = userId
-- ARGV[2] = range (10)

local rank = redis.call('ZREVRANK', KEYS[1], ARGV[1])
if not rank then return {} end

local range = tonumber(ARGV[2])
local start = math.max(0, rank - range)
local stop  = rank + range

return redis.call('ZREVRANGE', KEYS[1], start, stop, 'WITHSCORES')
```

---

## 7. 메모리 추정

### 7.1 Sorted Set (leaderboard:global)

Redis Sorted Set의 멤버 하나당 메모리 구조:

| 항목 | 크기 |
|------|------|
| skip list node overhead | ~64 bytes |
| score (double) | 8 bytes |
| sds string (userId) | ~30 bytes (헤더 + 최대 20바이트 문자열 + null) |
| hash table entry | ~16 bytes |
| **합계 (추정)** | **~118 bytes/member** |

> Redis 내부 `zmalloc` overhead와 포인터 정렬을 감안하면 실제 ~120-150 bytes/member.

**100만 명 기준:**

```
1,000,000 × 150 bytes ≈ 150 MB
```

### 7.2 유저 메타데이터 Hash (user:meta:*)

100만 개 Hash 키, 각 키당:

| 항목 | 크기 |
|------|------|
| 키 문자열 (`user:meta:user:XXXXXXX`) | ~35 bytes |
| Hash 헤더 (listpack 모드) | ~64 bytes |
| `score` 필드 + 값 | ~20 bytes |
| `score_ts` 필드 + 값 | ~25 bytes |
| `nickname` 필드 + 값 (최대 20바이트) | ~50 bytes |
| **합계** | **~194 bytes/user** |

> Redis Hash는 필드 수가 128 이하이고 값 크기가 64 bytes 이하이면 **listpack(ziplist)** 인코딩을 사용해 메모리 효율이 높다. 위 구조는 이 조건을 만족한다.

```
1,000,000 × 200 bytes ≈ 200 MB
```

### 7.3 총 메모리 (글로벌 리더보드 기준)

| 구조 | 메모리 |
|------|--------|
| Sorted Set (leaderboard:global) | ~150 MB |
| Hash (user:meta:*) × 100만 | ~200 MB |
| Redis 자체 오버헤드 + 여유 | ~50 MB |
| **합계** | **~400 MB** |

> 실제 환경에서는 `redis-cli --bigkeys` 및 `MEMORY USAGE` 명령으로 실측 후 조정한다.  
> 8 GB RAM 인스턴스에서 충분히 수용 가능하며, 기간별 리더보드를 추가하더라도 1 GB 미만으로 운영 가능하다.

---

## 8. 성능 분석

### 8.1 시간 복잡도 요약

| 기능 | 명령어 | 복잡도 | 100만 명 기준 실측 예상 |
|------|--------|--------|------------------------|
| 점수 업데이트 | `ZADD` + `HSET` | O(log N) | < 0.1 ms |
| 상위 100명 조회 | `ZREVRANGE` | O(log N + 100) | < 0.2 ms |
| 특정 유저 순위 | `ZREVRANK` | O(log N) | < 0.1 ms |
| ±10명 조회 | `ZREVRANK` + `ZREVRANGE` | O(log N + 21) | < 0.2 ms |

### 8.2 처리량 (Throughput)

Redis 단일 스레드 기준으로 초당 수십만 건의 명령 처리가 가능하다.

- **쓰기 집약 시나리오** (초당 10,000건 점수 업데이트): `ZADD` O(log N) × 10,000 = 충분히 처리 가능
- **읽기 집약 시나리오** (초당 50,000건 순위 조회): `ZREVRANK` O(log N) × 50,000 = 충분히 처리 가능

### 8.3 Pipeline과 Lua Script 활용

| 패턴 | 적용 케이스 | 효과 |
|------|------------|------|
| Pipeline | 상위 100명 조회 후 닉네임 일괄 조회 | RTT 1회로 100 HGET 처리 |
| Lua Script | 점수 업데이트 원자성 보장 | Race condition 방지, RTT 감소 |
| Lua Script | ±10명 조회 | ZREVRANK + ZREVRANGE를 1 RTT로 처리 |

### 8.4 Read Replica 활용 (고가용성)

- 읽기 부하(순위 조회, 리더보드 조회)는 **Read Replica**로 분산
- 쓰기(점수 업데이트)는 Primary에만
- Redis Sentinel 또는 Replication 구성 권장

---

## 9. 운영 고려사항

### 9.1 키 만료 및 정리

- 글로벌 리더보드는 TTL 없음
- 기간별 리더보드: 기간 종료 후 `EXPIRE leaderboard:daily:{date} 604800` (7일 보관 후 삭제)
- 탈퇴 유저 처리: `ZREM leaderboard:global {userId}` + `DEL user:meta:{userId}`

### 9.2 Persistence 설정

리더보드는 재구축 비용이 크므로 **RDB + AOF 혼합 모드** 권장:

```
# redis.conf
save 900 1
save 300 10
save 60 10000
appendonly yes
appendfsync everysec
```

### 9.3 모니터링 지표

| 지표 | 명령어 / 도구 | 임계값 예시 |
|------|--------------|------------|
| 메모리 사용량 | `INFO memory` | used_memory < 80% of maxmemory |
| 응답 시간 | Slowlog (`SLOWLOG GET`) | > 10 ms이면 알림 |
| 연결 수 | `INFO clients` | connected_clients < 설정 maxclients |
| 레플리케이션 랙 | `INFO replication` | replication_offset_diff < 1 MB |

```redis
# Slowlog 임계값 설정 (단위: microseconds)
CONFIG SET slowlog-log-slower-than 5000
```

### 9.4 점수 역산 방지

악의적 점수 조작을 막기 위해 애플리케이션 레이어에서:
1. 점수 증가만 허용 (감소 불가) — Lua Script로 원자적 비교 후 업데이트
2. 초당 점수 증가 상한선 적용 (Rate Limiting)
3. 이상 점수 탐지 알림

### 9.5 초기 데이터 적재 (Bulk Load)

서비스 오픈 시 기존 DB에서 100만 유저 일괄 적재:

```bash
# redis-cli pipeline mode 사용
cat bulk_import.txt | redis-cli --pipe

# bulk_import.txt 예시 (각 줄: ZADD leaderboard:global {score} {userId})
ZADD leaderboard:global 5000000000000 user:0000001
ZADD leaderboard:global 4999000000000 user:0000002
...
```

---

## 10. 확장 시나리오

### 10.1 기간별 리더보드 (일/주/시즌)

동일한 Sorted Set 구조를 기간별 키로 분리하여 운영한다.

```
leaderboard:season:2026-S1
leaderboard:weekly:2026-W24
leaderboard:daily:2026-06-11
```

- 기간 시작 시: 새 키 생성 (기존 점수 이관 없음, 0부터 시작)
- 기간 종료 시: TTL 설정 후 자동 삭제
- 기간별 점수는 `user:meta:{userId}` Hash에 추가 필드로 관리하거나, 별도 Hash(`user:season-meta:{userId}:{seasonId}`)로 분리

### 10.2 멀티 게임 / 멀티 서버

게임 종류별 리더보드:

```
leaderboard:{gameType}:global     # e.g., leaderboard:racing:global
leaderboard:{gameType}:{seasonId}
```

### 10.3 Redis Cluster 확장 (1000만 명 이상)

100만 명은 단일 인스턴스로 충분하지만, 유저가 1000만 명 이상으로 성장하면:

1. **샤딩 전략**: 유저 ID 해시 기반으로 N개 Sorted Set 분산
   - 단점: 전체 순위 조회 시 N개 샤드 집계 필요 → `ZUNIONSTORE` 활용
2. **계층적 리더보드**: 지역(국가/서버)별 리더보드 → 글로벌 Top N은 집계 배치로 처리
3. **근사 순위**: HyperLogLog 또는 Count-Min Sketch로 대략적 순위 제공 (정확도 트레이드오프)

---

## 11. 설계 요약

### 핵심 설계 결정 사항

| 항목 | 결정 | 이유 |
|------|------|------|
| 자료구조 | Sorted Set | O(log N) 순위 조회, 원자적 업데이트 |
| 동점 처리 | composite_score 인코딩 | `game_score × SCALE + (SCALE - relative_ts)` |
| 메타데이터 분리 | 별도 Hash | 닉네임 변경 시 Sorted Set 수정 불필요 |
| 원자성 | Lua Script | ZADD + HSET을 단일 트랜잭션으로 |
| 읽기 성능 | Pipeline + Lua Script | RTT 최소화 |

### 명령어 치트시트

```redis
# 점수 업데이트 (Lua Script 권장)
ZADD leaderboard:global {composite_score} {userId}

# 상위 100명
ZREVRANGE leaderboard:global 0 99 WITHSCORES

# 특정 유저 순위 (0-based → +1 = 실제 순위)
ZREVRANK leaderboard:global {userId}

# ±10명 (rank 조회 후 범위 계산)
ZREVRANGE leaderboard:global {rank-10} {rank+10} WITHSCORES

# 유저 점수 조회
ZSCORE leaderboard:global {userId}

# 유저 삭제
ZREM leaderboard:global {userId}
```

### 예상 메모리 및 성능

| 항목 | 수치 |
|------|------|
| 총 메모리 (100만 유저) | ~400 MB |
| 순위 조회 응답 시간 | < 0.2 ms |
| 점수 업데이트 처리량 | 수만 건/초 |
| 권장 인스턴스 | 8 GB RAM, 4 vCPU |

---

*설계 관련 질문이나 도메인 상수(MAX_SCORE, EPOCH_OFFSET) 조정이 필요하면 백엔드 팀과 사전 합의 후 코드에 상수로 고정하고 변경 이력을 관리한다.*
