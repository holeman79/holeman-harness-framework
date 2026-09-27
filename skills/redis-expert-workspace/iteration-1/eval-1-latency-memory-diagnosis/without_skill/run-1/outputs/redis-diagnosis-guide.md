# Redis 운영 장애 진단 가이드: 메모리 증가 & Latency Spike

> **대상 독자:** Redis를 운영하는 백엔드/인프라 엔지니어  
> **적용 환경 가정:** Redis 6.x 이상, 단일 인스턴스 또는 Sentinel/Cluster 환경, `redis-cli` 접근 가능  
> **작성 기준일:** 2026-06-11

---

## 목차

1. [진단 전 준비](#1-진단-전-준비)
2. [빠른 현황 파악 (First Look)](#2-빠른-현황-파악-first-look)
3. [메모리 증가 진단](#3-메모리-증가-진단)
   - 3.1 원인별 진단 트리
   - 3.2 원인별 해결 방법
4. [Latency Spike 진단](#4-latency-spike-진단)
   - 4.1 원인별 진단 트리
   - 4.2 원인별 해결 방법
5. [설정 권고값 요약](#5-설정-권고값-요약)
6. [예방적 모니터링 체크리스트](#6-예방적-모니터링-체크리스트)

---

## 1. 진단 전 준비

### 1.1 접속 및 기본 정보 확인

```bash
# Redis CLI 접속 (비밀번호 있는 경우)
redis-cli -h <HOST> -p <PORT> -a <PASSWORD>

# 또는 AUTH 명령 사용
redis-cli -h <HOST> -p <PORT>
> AUTH <PASSWORD>

# Redis 버전 및 기본 정보 확인
> INFO server | grep -E "redis_version|os|arch_bits|tcp_port|uptime"
```

### 1.2 현재 상태 스냅샷 저장 (나중에 비교용)

```bash
# 전체 INFO 출력을 파일로 저장
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> INFO all > redis-info-$(date +%Y%m%d-%H%M%S).txt

# 슬로우 로그 전체 저장
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> SLOWLOG GET 128 > slowlog-$(date +%Y%m%d-%H%M%S).txt
```

---

## 2. 빠른 현황 파악 (First Look)

아래 명령 하나로 핵심 지표를 한눈에 확인한다.

```bash
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> INFO all
```

확인 우선순위 항목:

| 섹션 | 항목 | 정상 기준 | 이상 신호 |
|------|------|-----------|-----------|
| `memory` | `used_memory_human` | 설정된 `maxmemory` 대비 80% 이하 | 지속 상승 |
| `memory` | `mem_fragmentation_ratio` | 1.0 ~ 1.5 | < 1.0 (스왑 사용) 또는 > 1.5 (단편화) |
| `memory` | `rdb_last_bgsave_status` | ok | err |
| `stats` | `instantaneous_ops_per_sec` | 워크로드별 상이 | 급격한 변동 |
| `stats` | `rejected_connections` | 0 | 0 이상이면 즉시 조사 |
| `stats` | `evicted_keys` | 0 또는 통제된 증가 | 예상 외 급증 |
| `stats` | `keyspace_hits` / `keyspace_misses` | hit rate > 90% | miss rate 상승 |
| `clients` | `connected_clients` | 애플리케이션 pool 설정값 이내 | 급격한 증가 |
| `clients` | `blocked_clients` | 0 | 0 이상이면 BLPOP/BRPOP 병목 의심 |
| `latencystats` | (있는 경우) | — | 높은 p99 |

---

## 3. 메모리 증가 진단

### 3.1 원인별 진단 트리

```
메모리 꾸준한 증가
├── A. 키 TTL 없음 / 만료되지 않는 키 누적
├── B. 메모리 단편화 (fragmentation)
├── C. 데이터 구조의 비효율적 인코딩 (encoding 전환 임계값 초과)
├── D. Client Output Buffer 누적
├── E. Lua 스크립트 캐시 누적
└── F. maxmemory 정책 부재 또는 잘못된 eviction 정책
```

#### 진단 A: 키 TTL 없음 / 키 누적

```bash
# 전체 키 수 확인
> DBSIZE

# Keyspace 통계 (DB별 키 수, 만료 키 수)
> INFO keyspace
# 출력 예: db0:keys=1500000,expires=1200,avg_ttl=3600000
# expires 비율이 매우 낮으면 TTL 없는 키가 대다수

# 특정 패턴의 키 수 샘플링 (KEYS 절대 사용 금지 — SCAN 사용)
> SCAN 0 MATCH "session:*" COUNT 1000
# cursor가 0으로 돌아올 때까지 반복

# 키별 메모리 사용량 상위 확인 (Redis 4.0+)
> MEMORY USAGE <key>

# 대용량 키 찾기 — redis-cli --bigkeys 사용 (낮은 트래픽 시간대에 실행)
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> --bigkeys

# 특정 키의 TTL 확인
> TTL <key>
# -1 = TTL 없음, -2 = 키 없음
```

#### 진단 B: 메모리 단편화

```bash
> INFO memory | grep -E "used_memory:|mem_fragmentation_ratio|allocator_frag_ratio|allocator_rss_ratio"

# mem_fragmentation_ratio 해석:
# 1.0~1.5 = 정상
# > 1.5    = 단편화 심각 (delete/expire가 많이 발생한 후 자주 나타남)
# < 1.0    = OS 스왑 사용 중 (심각)

# Active Defragmentation 상태 확인 (Redis 4.0+)
> CONFIG GET activedefrag
> INFO memory | grep active_defrag
```

#### 진단 C: 데이터 구조 인코딩 비효율

```bash
# 특정 키의 인코딩 확인
> OBJECT ENCODING <key>
# hash: ziplist(정상/소) → hashtable(전환됨)
# zset: ziplist(정상/소) → skiplist(전환됨)
# list: quicklist
# set:  intset(정수만) → hashtable

# 인코딩 전환 임계값 확인
> CONFIG GET hash-max-ziplist-entries
> CONFIG GET hash-max-ziplist-value
> CONFIG GET zset-max-ziplist-entries
> CONFIG GET zset-max-ziplist-value
> CONFIG GET set-max-intset-entries
```

#### 진단 D: Client Output Buffer 누적

```bash
> INFO clients | grep -E "client_recent_max_output_buffer|blocked_clients"

> CLIENT LIST
# omem(output buffer memory) 값이 높은 클라이언트 확인
# 특히 Pub/Sub 구독자, 느린 소비자 주의

> CONFIG GET client-output-buffer-limit
# 출력 예: normal 0 0 0 / slave 268435456 67108864 60 / pubsub 33554432 8388608 60
```

#### 진단 E: Lua 스크립트 캐시

```bash
> INFO memory | grep used_memory_scripts
# 스크립트 캐시가 수 MB 이상이면 누적된 스크립트 의심

> SCRIPT FLUSH  # (주의: 점진적 플러시는 Redis 7.0+ ASYNC/SYNC 옵션 사용)
# 실행 전 반드시 운영 영향도 확인
```

#### 진단 F: Eviction 정책 확인

```bash
> CONFIG GET maxmemory
> CONFIG GET maxmemory-policy
# noeviction = 메모리 꽉 차면 쓰기 오류 (기본값, 위험)
# allkeys-lru = 전체 키 LRU (캐시 용도 권장)
# volatile-lru = TTL 있는 키만 LRU

> INFO stats | grep evicted_keys
# evicted_keys가 0이고 메모리가 계속 증가하면 maxmemory 미설정 또는 noeviction 확인
```

---

### 3.2 원인별 해결 방법

#### 해결 A: 키 TTL 없음 / 키 누적

**원인:** 애플리케이션에서 TTL을 설정하지 않고 SET한 키가 계속 쌓임.

```bash
# 운영 중인 키에 TTL 적용 (단, 한 번에 대량 실행 금지)
> EXPIRE <key> <seconds>
> EXPIREAT <key> <unix-timestamp>

# 대량 키에 TTL 일괄 적용 — Lua로 원자적 처리
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> --scan --pattern "session:*" | \
  xargs -I {} redis-cli -h <HOST> -p <PORT> -a <PASSWORD> EXPIRE {} 86400

# 애플리케이션 코드 수정 — SET 시 EX 옵션 함께 사용
SET key value EX 3600      # 1시간 TTL
SET key value PX 3600000   # 밀리초 단위
SETEX key 3600 value       # 구 방식 (SET EX와 동일)
```

**예방:** 애플리케이션 레이어에서 TTL 없는 SET을 코드 리뷰 항목으로 추가. Redis Keyspace Notification(`notify-keyspace-events Ex`)으로 만료 이벤트 모니터링.

---

#### 해결 B: 메모리 단편화

**원인:** 삭제/만료가 반복되면서 메모리 할당자(jemalloc)가 파편화된 메모리 블록을 효율적으로 반환하지 못함.

```bash
# 방법 1: Active Defragmentation 활성화 (Redis 4.0+, 권장)
> CONFIG SET activedefrag yes
> CONFIG SET active-defrag-ignore-bytes 100mb  # 단편화 100MB 초과 시 시작
> CONFIG SET active-defrag-enabled yes
> CONFIG SET active-defrag-threshold-lower 10   # 단편화율 10% 이상 시 시작
> CONFIG SET active-defrag-threshold-upper 100  # 단편화율 100% = 최대 CPU 사용
> CONFIG SET active-defrag-cycle-min 1          # CPU 최소 1% 사용
> CONFIG SET active-defrag-cycle-max 25         # CPU 최대 25% 사용

# 설정 영구 반영 (redis.conf)
activedefrag yes
active-defrag-ignore-bytes 100mb
active-defrag-threshold-lower 10

# 방법 2: Redis 재시작 (다운타임 발생 — Sentinel/Cluster 환경에서 롤링 재시작)
# 재시작 전 RDB/AOF 백업 필수
> BGSAVE
> BGREWRITEAOF

# 방법 3: DEBUG SLEEP + 트래픽 감소 후 FLUSHDB는 캐시 전용 인스턴스에서만 사용
```

---

#### 해결 C: 데이터 구조 인코딩 비효율

**원인:** `hash-max-ziplist-entries` 등 임계값을 초과하면 ziplist → hashtable로 전환되어 메모리 사용이 급증.

```bash
# Hash를 ziplist로 유지하는 임계값 조정 (메모리 절약)
> CONFIG SET hash-max-ziplist-entries 128   # 기본 128
> CONFIG SET hash-max-ziplist-value 64      # 기본 64 bytes

# ZSet
> CONFIG SET zset-max-ziplist-entries 128
> CONFIG SET zset-max-ziplist-value 64

# 단, 임계값을 너무 높이면 조회 성능 저하 (ziplist는 O(n) 탐색)
# 권장: entries 128~512, value 64~128 이내로 조정
```

**설계 패턴 — Hash 샤딩으로 ziplist 유지:**

큰 Hash 하나(수천 개 필드) 대신 여러 개의 작은 Hash로 분산:

```
# 기존: HSET user:<id> field value  → 필드 수천 개 → hashtable 전환
# 개선: HSET user:<id%100> field value  → 각 Hash가 100개 이하 → ziplist 유지
```

---

#### 해결 D: Client Output Buffer 누적

**원인:** 느린 소비자(Pub/Sub subscriber, Replica lag)로 인해 서버 측 버퍼가 계속 증가.

```bash
# 클라이언트 강제 종료
> CLIENT KILL ID <client-id>
> CLIENT KILL ADDR <ip:port>

# Pub/Sub 소비자 속도 개선 또는 slow consumer 제거
# Output buffer limit 조정 (hard limit 도달 시 클라이언트 자동 종료)
> CONFIG SET client-output-buffer-limit "normal 0 0 0 slave 268435456 67108864 60 pubsub 33554432 8388608 60"
# pubsub: hard 32MB, soft 8MB를 60초 초과 시 종료

# 애플리케이션 측: 메시지 소비 속도 향상 (consumer parallelism 증가)
```

---

#### 해결 E: Lua 스크립트 캐시 누적

**원인:** `EVAL` 호출 시마다 스크립트가 SHA1 해시로 캐싱되는데, 동적으로 생성된 스크립트가 매번 다른 경우 캐시가 무한 증가.

```bash
# 스크립트 캐시 비우기
> SCRIPT FLUSH           # 동기 (Redis < 7.0)
> SCRIPT FLUSH ASYNC     # 비동기 (Redis 7.0+)
> SCRIPT FLUSH SYNC      # 동기 (Redis 7.0+)

# 스크립트 수 확인
> INFO memory | grep used_memory_scripts_human
```

**예방:** 스크립트 내용을 고정하고 `EVALSHA`를 사용하거나, Redis 7.0+의 Functions(`FUNCTION LOAD`) 사용 권장. 동적 파라미터는 스크립트 외부로 분리.

---

#### 해결 F: Eviction 정책 설정

```bash
# maxmemory 설정 (총 RAM의 75% 이하 권장, OS와 Redis 내부 오버헤드 고려)
> CONFIG SET maxmemory 8gb

# Eviction 정책 선택
# 캐시 용도 (TTL 없는 키도 evict 허용):
> CONFIG SET maxmemory-policy allkeys-lru

# 세션/임시 데이터 (TTL 있는 키만 evict):
> CONFIG SET maxmemory-policy volatile-lru

# 절대 evict 금지 (주 DB 역할, 꽉 차면 쓰기 오류):
> CONFIG SET maxmemory-policy noeviction

# 영구 저장
# redis.conf:
# maxmemory 8gb
# maxmemory-policy allkeys-lru
```

---

## 4. Latency Spike 진단

### 4.1 원인별 진단 트리

```
Latency Spike (수백 ms)
├── A. Big Key — 단일 키의 크기가 매우 크거나, 컬렉션 요소 수가 수만 개
├── B. Slow Command — O(n) 명령어 (KEYS, SMEMBERS, LRANGE, HGETALL 등)
├── C. Fork Latency — RDB/AOF bgsave/bgrewriteaof로 인한 CoW 부하
├── D. AOF fsync — appendfsync everysec/always 설정에서의 I/O 대기
├── E. Swap 사용 — 물리 메모리 부족으로 OS 스왑 발생
├── F. 네트워크/연결 문제 — 연결 수 급증, TCP 백로그, 패킷 드롭
├── G. OS 설정 문제 — THP(Transparent Huge Pages), CPU 주파수 조정
└── H. Cluster/Replica Replication Lag
```

### 4.2 Latency 진단 명령어

#### 내장 Latency Monitoring 활성화 (Redis 2.8.13+)

```bash
# Latency 모니터링 활성화
> CONFIG SET latency-monitor-threshold 100   # 100ms 이상 이벤트 기록

# 최근 Latency 이벤트 확인
> LATENCY LATEST
# 출력 예:
# 1) 1) "command"       ← 이벤트 이름
#    2) (integer) 1718015040  ← 마지막 발생 timestamp
#    3) (integer) 320    ← 마지막 latency (ms)
#    4) (integer) 892    ← 최대 latency (ms)

# Latency 히스토리 확인
> LATENCY HISTORY command

# Latency 그래프 (ASCII)
> LATENCY GRAPH command

# 이벤트 목록 확인
> LATENCY RESET   # 리셋 (주의: 히스토리 삭제됨)
```

#### Slow Log 분석

```bash
# Slow Log 임계값 설정 (기본 10000 마이크로초 = 10ms)
> CONFIG SET slowlog-log-slower-than 10000   # 10ms 이상 명령 기록
> CONFIG SET slowlog-max-len 256             # 최대 256개 기록

# Slow Log 조회
> SLOWLOG GET 20    # 최근 20개
# 출력 예:
# 1) 1) (integer) 42          ← ID
#    2) (integer) 1718015040  ← timestamp
#    3) (integer) 356789      ← 실행 시간 (마이크로초)
#    4) 1) "SMEMBERS"         ← 명령어
#       2) "big_set_key"

> SLOWLOG LEN    # 누적 slow log 수
> SLOWLOG RESET  # 리셋
```

#### 실시간 명령어 모니터링 (주의: 운영 환경 신중히 사용)

```bash
# MONITOR — 모든 명령 실시간 출력 (운영 환경에서 성능 영향 있으므로 단시간만 사용)
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> MONITOR 2>&1 | head -500

# 특정 명령 패턴 필터링
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> MONITOR | grep -E "SMEMBERS|KEYS|LRANGE|HGETALL"

# --latency 모드 — 평균 latency 측정
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> --latency

# --latency-history — 15초 간격 latency 히스토리
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> --latency-history

# --latency-dist — 히트맵 형태 분포 출력
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> --latency-dist
```

---

### 4.2 원인별 해결 방법

#### 해결 A: Big Key

**진단:**

```bash
# redis-cli --bigkeys (샘플링 기반, 낮은 트래픽 시간대 실행)
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> --bigkeys

# 특정 키의 크기 확인
> STRLEN <string_key>              # String 바이트 수
> LLEN <list_key>                  # List 원소 수
> HLEN <hash_key>                  # Hash 필드 수
> SCARD <set_key>                  # Set 원소 수
> ZCARD <zset_key>                 # ZSet 원소 수
> MEMORY USAGE <key>               # 실제 메모리 사용량 (bytes)
> MEMORY USAGE <key> SAMPLES 5    # 컬렉션은 샘플 수 지정
```

**해결:**

```bash
# Big Collection 분할 — 예: 큰 Hash를 샤딩
# 기존: HSET bigmap field value (필드 수십만 개)
# 개선: HSET bigmap:shard:{field % 1000} field value

# 점진적 삭제 — DEL은 블로킹, UNLINK 사용 (Redis 4.0+, 비동기 삭제)
> UNLINK <big_key>

# 큰 컬렉션 점진적 삭제 (블로킹 최소화)
# Hash 점진적 삭제 예시
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> << 'EOF'
local cursor = 0
repeat
  local result = redis.call('HSCAN', KEYS[1], cursor, 'COUNT', 100)
  cursor = result[1]
  local fields = result[2]
  if #fields > 0 then
    redis.call('HDEL', KEYS[1], unpack(fields))
  end
until cursor == '0'
EOF

# 또는 redis-cli로 배치 삭제
> HSCAN bigmap 0 COUNT 100
# 반환된 필드를 HDEL로 100개씩 삭제, cursor 0이 될 때까지 반복
```

---

#### 해결 B: Slow Command

**진단:**

```bash
# Slow Log로 문제 명령어 확인 (위 참조)
> SLOWLOG GET 50

# 특히 주의해야 할 O(n) 명령어:
# KEYS pattern   → SCAN으로 대체
# SMEMBERS key   → SSCAN으로 대체
# LRANGE 0 -1    → LRANGE 0 <limit> 또는 SSCAN
# HGETALL        → HSCAN 또는 개별 HGET
# SORT (without LIMIT) → SORT key LIMIT offset count
# SUNION/SINTER (큰 Set) → 점진적 처리
```

**해결:**

```bash
# KEYS → SCAN으로 마이그레이션
# 기존 (절대 사용 금지):
> KEYS user:*

# 올바른 방법:
redis-cli -h <HOST> -p <PORT> -a <PASSWORD> --scan --pattern "user:*"
# 또는 애플리케이션에서:
# cursor = 0
# repeat:
#   cursor, keys = SCAN cursor MATCH "user:*" COUNT 1000
# until cursor == 0

# SMEMBERS → SSCAN
> SSCAN bigset 0 COUNT 200   # 200개씩 반복 처리

# HGETALL → HSCAN
> HSCAN bighash 0 COUNT 200
```

---

#### 해결 C: Fork Latency (RDB/AOF Rewrite)

**진단:**

```bash
> INFO persistence
# rdb_last_bgsave_time_sec — 마지막 bgsave 소요 시간
# aof_rewrite_in_progress  — AOF rewrite 진행 중 여부
# aof_last_rewrite_time_sec — 마지막 AOF rewrite 소요 시간

> INFO stats | grep fork
# latest_fork_usec — 마지막 fork() 소요 시간 (마이크로초)
# 10,000 μs(10ms) 이상이면 문제

> LATENCY LATEST | grep fork
```

**원인 및 해결:**

fork() 시 CoW(Copy-on-Write)로 인해 메모리 쓰기 부하가 클수록 latency가 증가.

```bash
# 1. RDB 저장 빈도 조정 (너무 자주 bgsave 하지 않도록)
> CONFIG GET save
# 기본: save 3600 1 / save 300 100 / save 60 10000
# 캐시 전용이면 RDB 비활성화
> CONFIG SET save ""

# 2. AOF + BGSAVE 동시 실행 방지
> CONFIG SET no-appendfsync-on-rewrite yes
# AOF rewrite 중 appendfsync 잠시 중단 (데이터 유실 위험 소폭 증가)

# 3. AOF rewrite 트리거 조건 완화
> CONFIG GET auto-aof-rewrite-percentage
> CONFIG GET auto-aof-rewrite-min-size
# 기본: 100% 증가 시, 최소 64mb → 200%, 512mb로 완화 고려
> CONFIG SET auto-aof-rewrite-percentage 200
> CONFIG SET auto-aof-rewrite-min-size 512mb

# 4. 메모리 여유 확보 — CoW 페이지 수 최소화
# 쓰기 집약적 워크로드에서는 메모리 사용률을 60~70%로 유지

# 5. Replica로 RDB 저장 오프로드
# Master에서 RDB/AOF 비활성화, Replica에서만 persistence 활성화
```

**OS 설정:**

```bash
# THP(Transparent Huge Pages) 비활성화 — fork CoW에서 THP는 latency 급증 원인
sudo bash -c 'echo never > /sys/kernel/mm/transparent_hugepage/enabled'
sudo bash -c 'echo never > /sys/kernel/mm/transparent_hugepage/defrag'

# 영구 설정 (/etc/rc.local 또는 systemd unit)
echo 'echo never > /sys/kernel/mm/transparent_hugepage/enabled' >> /etc/rc.local

# 현재 설정 확인
cat /sys/kernel/mm/transparent_hugepage/enabled
# 출력 예: always madvise [never]  ← [never]가 활성화된 값
```

---

#### 해결 D: AOF fsync 지연

**진단:**

```bash
> INFO persistence | grep -E "aof_enabled|aof_fsync|aof_delayed_fsync"
# aof_delayed_fsync 값이 0 이상이면 fsync가 지연되고 있음

> LATENCY LATEST | grep aof
```

**해결:**

```bash
# appendfsync 설정 확인
> CONFIG GET appendfsync
# always   = 매 쓰기마다 fsync → 가장 안전하지만 가장 느림
# everysec = 1초에 한 번 fsync → 균형 (권장)
# no       = OS에 맡김 → 가장 빠르지만 데이터 유실 위험

# everysec으로 변경 (기본값이기도 함)
> CONFIG SET appendfsync everysec

# AOF 자체를 비활성화하고 RDB만 사용 (캐시 목적이면)
> CONFIG SET appendonly no

# no-appendfsync-on-rewrite 활성화 (AOF rewrite 중 fsync 임시 중단)
> CONFIG SET no-appendfsync-on-rewrite yes

# SSD 사용 권장 (HDD에서 fsync latency 대폭 개선)
# disk I/O 확인
iostat -x 1 5
```

---

#### 해결 E: Swap 사용

**진단:**

```bash
> INFO memory | grep -E "used_memory|mem_fragmentation_ratio|maxmemory"
# mem_fragmentation_ratio < 1.0 → OS 스왑 사용 중

# OS 레벨에서 Redis 프로세스의 swap 확인
redis_pid=$(pgrep redis-server)
cat /proc/${redis_pid}/smaps | grep -A 1 "Swap:" | grep -v "^--" | awk '{sum += $2} END {print sum " kB swap used"}'

# 또는
cat /proc/${redis_pid}/status | grep -i swap

# 전체 시스템 swap 사용량
free -h
vmstat 1 5
```

**해결:**

```bash
# 즉각 조치: swappiness 낮추기
sudo sysctl vm.swappiness=1   # 즉시 적용 (0은 완전 비활성화이지만 OOM 위험)
# 영구 설정: /etc/sysctl.conf에 vm.swappiness=1 추가

# Redis 메모리 줄이기 (maxmemory 설정 + eviction 정책)
> CONFIG SET maxmemory 6gb
> CONFIG SET maxmemory-policy allkeys-lru

# 불필요한 키 정리 후 메모리 반환 강제
> MEMORY PURGE   # Redis 4.0+, allocator에 메모리 반환 요청

# 장기적: 서버 메모리 증설 또는 데이터 샤딩
```

---

#### 해결 F: 네트워크/연결 문제

**진단:**

```bash
> INFO clients
# connected_clients — 현재 연결 수
# client_recent_max_input_buffer  — 최근 최대 입력 버퍼
# client_recent_max_output_buffer — 최근 최대 출력 버퍼

> INFO stats | grep -E "total_connections_received|rejected_connections|instantaneous_ops"

# TCP 연결 상태 확인 (OS 레벨)
ss -tn sport = :6379 | awk 'NR>1 {print $1}' | sort | uniq -c | sort -rn
# CLOSE_WAIT, TIME_WAIT 과다 여부 확인

# TCP 백로그 확인
cat /proc/sys/net/core/somaxconn   # 기본 128, Redis는 511 권장
> CONFIG GET tcp-backlog
```

**해결:**

```bash
# TCP 백로그 증가
> CONFIG SET tcp-backlog 511
# OS 레벨도 함께 조정
sudo sysctl -w net.core.somaxconn=65535
sudo sysctl -w net.ipv4.tcp_max_syn_backlog=65535

# 연결 수 제한 설정
> CONFIG SET maxclients 10000

# 연결 타임아웃 설정 (유휴 연결 정리)
> CONFIG SET timeout 300      # 300초 유휴 연결 종료
> CONFIG SET tcp-keepalive 60 # TCP keepalive 60초

# 애플리케이션 측: Connection Pool 설정 검토
# - pool size를 Redis maxclients의 1/3 이하로 유지
# - 연결 재사용 (persistent connection)
# - connection pool validation (testOnBorrow)
```

---

#### 해결 G: OS 설정 문제 (THP, CPU Frequency Scaling)

**진단 및 해결:**

```bash
# 1. THP(Transparent Huge Pages) 확인 및 비활성화 (C항에서도 언급)
cat /sys/kernel/mm/transparent_hugepage/enabled
# [always] 또는 [madvise]이면 비활성화 필요
sudo bash -c 'echo never > /sys/kernel/mm/transparent_hugepage/enabled'
sudo bash -c 'echo never > /sys/kernel/mm/transparent_hugepage/defrag'

# 2. CPU 주파수 조절(power saving) 비활성화
cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
# powersave 또는 ondemand 이면 performance로 변경
sudo cpupower frequency-set --governor performance
# 또는
echo performance | sudo tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor

# 3. NUMA 설정 (멀티 소켓 서버)
numactl --show
# Redis는 단일 NUMA 노드에 바인딩 권장
numactl --cpunodebind=0 --membind=0 redis-server /etc/redis/redis.conf

# 4. Redis가 경고 메시지를 출력하는지 확인
# Redis 시작 시 로그에서 WARNING 확인
grep -i "WARNING\|THP\|overcommit" /var/log/redis/redis.log | tail -20

# 5. vm.overcommit_memory 설정
cat /proc/sys/vm/overcommit_memory
# 0 = 휴리스틱, 1 = 항상 허용 (Redis 권장), 2 = 제한
sudo sysctl -w vm.overcommit_memory=1
# /etc/sysctl.conf에 vm.overcommit_memory=1 추가
```

---

#### 해결 H: Replication Lag

**진단:**

```bash
> INFO replication
# role: master/slave
# connected_slaves — 연결된 replica 수
# slave0: ip=...,port=...,state=online,offset=...,lag=0
# master_repl_offset vs slave_repl_offset 차이 확인
# repl_backlog_size — 백로그 버퍼 크기

# Replica에서 확인
> INFO replication | grep -E "master_link_status|master_last_io_seconds_ago|slave_repl_offset"
# master_link_status: down이면 연결 끊김
```

**해결:**

```bash
# Replication 백로그 크기 증가 (순간적인 네트워크 단절 복구용)
> CONFIG SET repl-backlog-size 256mb  # 기본 1mb → 256mb

# Replica timeout 조정
> CONFIG SET repl-timeout 60   # 기본 60초

# Master의 쓰기 부하 감소 (Replica로 읽기 분산)
# 애플리케이션에서 읽기는 Replica 엔드포인트로 라우팅

# Lazy replication sync 확인
> CONFIG GET repl-diskless-sync
> CONFIG GET repl-diskless-sync-delay
# diskless sync = RDB를 디스크 없이 소켓으로 직접 전송 (네트워크 빠를 때 유리)
> CONFIG SET repl-diskless-sync yes
```

---

## 5. 설정 권고값 요약

아래는 안정적인 운영을 위한 권고 설정값이다. `redis.conf`에 반영 또는 `CONFIG SET`으로 런타임 적용 후 `CONFIG REWRITE`로 영구화.

```ini
# ──── 메모리 ────
maxmemory 8gb                        # 총 RAM의 75% 이하
maxmemory-policy allkeys-lru         # 캐시 용도. 주 DB면 noeviction
activedefrag yes                     # 단편화 자동 해소 (Redis 4.0+)
active-defrag-ignore-bytes 100mb
active-defrag-threshold-lower 10
active-defrag-cycle-min 1
active-defrag-cycle-max 25
lazyfree-lazy-eviction yes           # Eviction 비동기 처리
lazyfree-lazy-expire yes             # 만료 비동기 처리
lazyfree-lazy-server-del yes         # DEL 비동기 처리
replica-lazy-flush yes               # Replica flush 비동기

# ──── Persistence (캐시 전용이면 RDB/AOF 모두 off 고려) ────
save 3600 1
save 300 100
save 60 10000
appendonly yes
appendfsync everysec
no-appendfsync-on-rewrite yes
auto-aof-rewrite-percentage 200
auto-aof-rewrite-min-size 512mb

# ──── Latency & Slow Log ────
latency-monitor-threshold 100        # 100ms 이상 이벤트 기록
slowlog-log-slower-than 10000        # 10ms 이상 명령 기록
slowlog-max-len 256

# ──── 연결 ────
tcp-backlog 511
maxclients 10000
timeout 300
tcp-keepalive 60

# ──── 데이터 구조 인코딩 ────
hash-max-ziplist-entries 128
hash-max-ziplist-value 64
zset-max-ziplist-entries 128
zset-max-ziplist-value 64
set-max-intset-entries 512
list-max-ziplist-size -2             # 8kb per quicklist node

# ──── 기타 ────
protected-mode yes
bind 127.0.0.1 <internal_ip>         # 외부 노출 최소화
```

**설정 영구화:**

```bash
# 런타임에 적용한 설정을 redis.conf에 반영
> CONFIG REWRITE
```

---

## 6. 예방적 모니터링 체크리스트

### 6.1 핵심 메트릭 알람 기준

| 메트릭 | 수집 명령 | 경고 임계값 | 위험 임계값 |
|--------|-----------|-------------|-------------|
| 메모리 사용률 | `INFO memory` → `used_memory` / `maxmemory` | 75% | 90% |
| 단편화 비율 | `mem_fragmentation_ratio` | > 1.5 또는 < 1.0 | > 2.0 또는 < 0.8 |
| Evicted keys/sec | `INFO stats` → `evicted_keys` delta | > 0 (예상 외) | — |
| Connected clients | `INFO clients` → `connected_clients` | maxclients 80% | maxclients 90% |
| Blocked clients | `INFO clients` → `blocked_clients` | > 5 | > 20 |
| Ops/sec | `INFO stats` → `instantaneous_ops_per_sec` | 기준 대비 200% | 기준 대비 500% |
| Latency (latest) | `LATENCY LATEST` | > 50ms | > 200ms |
| Slow log 누적 | `SLOWLOG LEN` | > 10/min | > 50/min |
| Fork latency | `INFO stats` → `latest_fork_usec` | > 10,000μs | > 100,000μs |
| AOF delayed fsync | `INFO persistence` → `aof_delayed_fsync` | > 0 | — |
| Replica lag | `INFO replication` → `slave lag` | > 10초 | > 60초 |

### 6.2 주기적 점검 명령어

```bash
# 매일: 키 수 및 메모리 트렌드
redis-cli INFO all | grep -E "used_memory_human|used_memory_peak_human|mem_fragmentation_ratio|evicted_keys|keyspace"

# 매주: Big Key 스캔 (트래픽 낮은 시간)
redis-cli --bigkeys 2>&1 | tail -30

# 매주: Slow Log 분석
redis-cli SLOWLOG GET 256 | grep -E "seconds|microseconds|command" | head -100

# 매월: 데이터 구조 인코딩 샘플링
redis-cli --scan --pattern "*" | head -1000 | xargs -I{} redis-cli OBJECT ENCODING {} | sort | uniq -c | sort -rn
```

### 6.3 Prometheus + Redis Exporter 핵심 메트릭

```yaml
# Grafana 알람 권장 메트릭 (redis_exporter 기준)
- redis_memory_used_bytes / redis_memory_max_bytes > 0.9
- redis_mem_fragmentation_ratio > 1.5 or < 1.0
- rate(redis_evicted_keys_total[5m]) > 0
- redis_connected_clients > maxclients * 0.8
- redis_slowlog_length > 50
- redis_latest_fork_seconds > 0.1
- redis_commands_duration_seconds_bucket (p99 > 0.1s)
```

---

## 부록: 긴급 대응 흐름도

```
장애 발생 (latency spike 또는 메모리 경보)
│
├─ 1. INFO all 수집 → 파일 저장
├─ 2. LATENCY LATEST → 이벤트 유형 확인
├─ 3. SLOWLOG GET 50 → 느린 명령어 확인
├─ 4. INFO memory → 메모리/단편화 확인
├─ 5. INFO clients → 연결/버퍼 확인
│
├─ [Slow Command 확인됨]
│   └─ MONITOR 30초 → 원인 명령어 식별 → 애플리케이션 수정
│
├─ [메모리 90% 초과]
│   ├─ maxmemory + eviction 정책 즉시 적용
│   └─ UNLINK 로 big key 즉시 제거
│
├─ [fork latency > 100ms]
│   ├─ THP 비활성화 확인
│   ├─ no-appendfsync-on-rewrite yes 적용
│   └─ bgsave 트리거 조건 완화
│
├─ [swap 사용 확인됨]
│   ├─ vm.swappiness=1 적용
│   ├─ maxmemory 재설정
│   └─ 서버 메모리 증설 계획
│
└─ [연결 급증]
    ├─ maxclients 확인 및 조정
    ├─ timeout/tcp-keepalive 설정
    └─ 애플리케이션 connection pool 점검
```

---

*이 가이드는 Redis 6.x/7.x 기준으로 작성되었다. 일부 명령어(`MEMORY USAGE`, `LATENCY`, `UNLINK`, `OBJECT FREQ`)는 Redis 4.0 이상에서만 사용 가능하다.*
