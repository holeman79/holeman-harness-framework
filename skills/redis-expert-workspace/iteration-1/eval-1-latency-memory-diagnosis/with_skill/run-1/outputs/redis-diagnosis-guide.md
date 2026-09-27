# Redis 운영 장애 진단 가이드

**대상 증상**: 메모리 사용량 지속 증가 + 간헐적 수백 ms latency spike  
**가정**: Redis 6.x 이상, 단일 인스턴스 또는 Sentinel 구성, `redis-cli`로 직접 접근 가능, replica가 있으면 일부 명령은 replica에서 실행

---

## 목차

1. [진단 원칙](#1-진단-원칙)
2. [Phase 1 — 빠른 현황 수집 (5분)](#2-phase-1--빠른-현황-수집-5분)
3. [Phase 2 — Latency Spike 심층 진단](#3-phase-2--latency-spike-심층-진단)
4. [Phase 3 — 메모리 증가 심층 진단](#4-phase-3--메모리-증가-심층-진단)
5. [원인별 해결 방법](#5-원인별-해결-방법)
6. [예방 설정 체크리스트](#6-예방-설정-체크리스트)
7. [지속 모니터링 지표](#7-지속-모니터링-지표)

---

## 1. 진단 원칙

**추측하지 말고 증거를 먼저 수집한다.** Redis의 두 증상(latency spike, 메모리 증가)은 원인이 겹칠 수 있다 — big key 하나가 두 증상을 동시에 만들기도 한다.

진단 순서:
1. SLOWLOG → 어떤 명령이 느린가
2. INFO → 메모리·연결·포크 상태
3. LATENCY DOCTOR / MEMORY DOCTOR → 자동 소견
4. `--bigkeys` / `--memkeys` → 무거운 키 특정

O(N) 명령이 수십만 항목을 훑으면 그 동안 **모든 클라이언트 요청이 블로킹**된다. Redis는 명령 실행이 단일 스레드이기 때문이다(6.0+ I/O 스레드는 소켓 입출력만 담당). latency spike의 최빈 원인은 이 단일 스레드 블로킹이다.

---

## 2. Phase 1 — 빠른 현황 수집 (5분)

아래 명령을 순서대로 실행한다. 각 명령의 출력은 이후 단계에서 분기 판단에 사용된다.

```bash
# ── 1. 메모리·포크·연결 상태 한 번에 ──────────────────────────────────────
redis-cli INFO stats memory clients persistence

# ── 2. 느린 명령 확인 (기본 임계: slowlog-log-slower-than = 10ms) ─────────
redis-cli SLOWLOG GET 30

# ── 3. 자동 진단 소견 ─────────────────────────────────────────────────────
redis-cli LATENCY DOCTOR
redis-cli MEMORY DOCTOR

# ── 4. 명령별 호출량·평균 소요 (usec_per_call 컬럼) ──────────────────────
redis-cli INFO commandstats
```

### Phase 1 해석 가이드

`INFO memory` 핵심 지표:

| 지표 | 의미 | 경보 기준 |
|---|---|---|
| `used_memory` | Redis가 관리하는 데이터 크기 | 추세가 지속 우상향 |
| `used_memory_rss` | OS가 프로세스에 할당한 크기 | |
| `mem_fragmentation_ratio` | rss / used_memory | > 1.5 → 단편화 / < 1 → **swap 중 (위험)** |
| `latest_fork_usec` | 마지막 fork 소요 시간 | > 수백 ms → fork 지연 |

`INFO stats` 핵심 지표:

| 지표 | 의미 |
|---|---|
| `evicted_keys` | maxmemory 정책에 의해 강제 삭제된 키 누적 |
| `expired_keys` | 만료 처리된 키 누적 |
| `instantaneous_ops_per_sec` | 현재 처리량 |
| `keyspace_hits / keyspace_misses` | 캐시 히트율 |

`SLOWLOG GET` 출력 형식: `[id, timestamp, 소요(microseconds), [명령, 인자...]]`

> 소요 시간 단위는 **마이크로초(us)**다. 100,000us = 100ms.

---

## 3. Phase 2 — Latency Spike 심층 진단

### 3-1. LATENCY 이벤트 추적

latency-monitor를 활성화하지 않았다면 런타임으로 설정한다(재시작 불필요):

```bash
# 100ms 이상 소요된 이벤트를 수집 (0으로 설정하면 비활성)
redis-cli CONFIG SET latency-monitor-threshold 100

# 이벤트 히스토리 조회
redis-cli LATENCY HISTORY event        # event 자리에: command, fork, expire-cycle, aof-write 등
redis-cli LATENCY LATEST               # 이벤트별 최근 spike 요약

# 자동 분석 재확인
redis-cli LATENCY DOCTOR
```

설정 영속화(재시작 후에도 유지):
```bash
redis-cli CONFIG REWRITE
```

### 3-2. 베이스라인 측정 — 서버 vs 네트워크 분리

```bash
# 네트워크 RTT 포함 latency (클라이언트에서 실행)
redis-cli --latency -h <redis-host> -p 6379 --latency-history -i 5

# OS/VM 내재 지연 (redis 서버 노드에서 직접 실행, --intrinsic-latency는 명령이 아닌 CLI 플래그)
redis-cli --intrinsic-latency 30
```

`--intrinsic-latency` 결과가 10ms 이상이면 OS/VM 레이어(THP, NUMA, CPU 스케줄링) 문제다 — Redis 설정이 아닌 인프라를 먼저 점검한다.

### 3-3. SLOWLOG 반복 분석

spike가 발생하는 시간대에 맞춰 SLOWLOG를 리셋 후 재수집한다:

```bash
redis-cli SLOWLOG RESET
# (spike 발생 대기)
redis-cli SLOWLOG GET 50
```

SLOWLOG에서 자주 나타나는 명령과 의미:

| SLOWLOG에서 본 명령 | 의심 원인 |
|---|---|
| `KEYS *` | O(N) 풀스캔 — 즉시 제거 |
| `SMEMBERS`, `HGETALL`, `LRANGE 0 -1` | 큰 컬렉션 전체 조회 |
| `SINTER`, `SUNION`, `SDIFF` | 대형 Set 집합 연산 |
| `DEL` (특정 키 반복) | big key 동기 삭제 |
| `EVAL` | Lua 스크립트 장기 실행 |
| `DEBUG SLEEP`, `DEBUG RELOAD` | 의도치 않은 디버그 명령 |
| `SORT` | 정렬 연산 (O(N+M log M)) |

### 3-4. 포크(fork) 지연 확인

```bash
# latest_fork_usec와 BGSAVE / AOF rewrite 이력 확인
redis-cli INFO persistence

# 포크가 latency spike와 시각이 겹치는지 확인
redis-cli LATENCY HISTORY fork
```

`rdb_last_bgsave_time_sec` / `aof_last_rewrite_time_sec` 타임스탬프와 spike 발생 시각을 대조한다.

---

## 4. Phase 3 — 메모리 증가 심층 진단

### 4-1. 메모리 상세 분석

```bash
# 상세 메모리 통계
redis-cli MEMORY STATS

# 자동 소견
redis-cli MEMORY DOCTOR

# 단편화율 재확인
redis-cli INFO memory | grep -E 'used_memory_human|used_memory_rss_human|mem_fragmentation_ratio'
```

### 4-2. Big Key 탐색 (replica에서 실행 권장)

```bash
# 타입별 항목 수 기준 최대 키 (SCAN 기반, 운영에서 안전)
redis-cli --bigkeys

# 메모리 사용량 기준 최대 키 (MEMORY USAGE 샘플링)
redis-cli --memkeys

# 특정 키 정밀 측정
redis-cli MEMORY USAGE <key> SAMPLES 0

# 특정 키 인코딩 확인
redis-cli OBJECT ENCODING <key>
```

> `--bigkeys` / `--memkeys`는 내부적으로 SCAN을 사용하므로 운영 master에서도 실행 가능하지만, **I/O 부하**가 있으므로 replica에서 실행하는 것이 안전하다.

### 4-3. TTL 없는 키 비율 확인

메모리가 꾸준히 증가한다면 **TTL 없는 키 누적**이 1순위 원인이다.

```bash
# TTL 분포 샘플링 스크립트 (운영 replica에서 실행)
redis-cli --scan | head -1000 | xargs -I {} redis-cli TTL {} | sort -n | uniq -c | sort -rn | head -20
# -1: TTL 없음 (영구), -2: 키가 없음, 양수: 남은 초
```

샘플에서 `-1` 비율이 높으면 TTL 미설정 키 누적이 원인이다.

### 4-4. 키 프리픽스별 분포 파악

```bash
# 프리픽스별 키 개수 (예: session:*, cache:*, user:*)
redis-cli --scan --pattern 'session:*' | wc -l
redis-cli --scan --pattern 'cache:*' | wc -l

# 키 공간 통계 (DB별 키 수·만료 키 수)
redis-cli INFO keyspace
```

---

## 5. 원인별 해결 방법

### 원인 A: O(N) 명령 사용 (latency spike)

**증거**: SLOWLOG에 `KEYS`, `SMEMBERS`, `HGETALL`, `LRANGE 0 -1`, `SINTER` 등이 반복적으로 등장

**해결**:

```bash
# KEYS → SCAN으로 교체 (cursor 기반, 운영 안전)
redis-cli SCAN 0 MATCH "session:*" COUNT 100

# 컬렉션 전체 조회 → SCAN 계열로 교체
redis-cli HSCAN <hash-key> 0 COUNT 100    # HGETALL 대신
redis-cli SSCAN <set-key> 0 COUNT 100     # SMEMBERS 대신
redis-cli LRANGE <list-key> 0 99          # LRANGE 0 -1 대신 페이지네이션
```

SCAN COUNT는 힌트값이다 — 실제 반환 수는 다를 수 있다. cursor가 0으로 돌아올 때까지 반복하면 전체 순회가 완료된다.

---

### 원인 B: Big Key (latency spike + 메모리 불균형)

**증거**: `--bigkeys` / `--memkeys` 결과에서 특정 키가 수 MB 이상이거나 수만 항목 이상, SLOWLOG에서 해당 키가 반복 등장

**임계 기준**: String ≥ 10KB, 컬렉션 ≥ 5,000항목 또는 ≥ 10MB

**해결**:

**안전한 삭제** (즉시 적용 가능):
```bash
# DEL은 동기 블로킹 — big key는 반드시 UNLINK 사용
redis-cli UNLINK <big-key>

# 설정으로 전체 적용 (런타임 변경 가능)
redis-cli CONFIG SET lazyfree-lazy-user-del yes
redis-cli CONFIG SET lazyfree-lazy-expire yes
redis-cli CONFIG SET lazyfree-lazy-eviction yes
redis-cli CONFIG REWRITE
```

**거대 컬렉션 점진 삭제** (UNLINK로도 부담스러운 경우):
```bash
# Hash: HSCAN으로 배치 삭제
redis-cli HSCAN <key> 0 COUNT 200 | grep -v "^[0-9]" | xargs redis-cli HDEL <key>
# Set: SSCAN + SREM
# Sorted Set: ZSCAN + ZREM
# (스크립트로 cursor가 0 돌아올 때까지 반복)
```

**구조적 해소** (재설계):

| 현재 구조 | 문제 | 해결 방향 |
|---|---|---|
| 전체 유저를 담은 단일 Hash | 항목이 무한 증가 | `user:{id/1000}` 버킷 Hash로 분할 (버킷당 ≤128항목 유지) |
| 수백만 건의 댓글 List | `LRANGE 0 -1` 블로킹 | `comments:{postId}:{page}` 페이지 분할 |
| 큰 JSON String | GET 시 전체 전송 | 자주 바뀌는 필드가 있으면 Hash로 분해 / LZ4·zstd 클라이언트 압축 |
| 무제한 자라는 Sorted Set | 메모리 증가 | `ZREMRANGEBYSCORE` 주기 정리 또는 `XADD MAXLEN ~` Stream으로 전환 |

---

### 원인 C: TTL 없는 키 누적 (메모리 증가)

**증거**: TTL 샘플링에서 `-1` 비율 높음, `used_memory`가 추세적으로 우상향

**해결**:

```bash
# 누락된 TTL 일괄 부여 (패턴 + 프리픽스 기반)
# SCAN으로 키 순회하며 TTL -1인 키에 EXPIRE 적용
redis-cli --scan --pattern 'cache:*' | while read key; do
    ttl=$(redis-cli TTL "$key")
    if [ "$ttl" -eq -1 ]; then
        redis-cli EXPIRE "$key" 86400   # 예: 24시간
    fi
done
```

**코드 레벨 수정** (근본 해결):
```
# 잘못된 패턴: SET 후 별도 EXPIRE (사이에 죽으면 TTL 없는 키 잔존)
SET cache:user:42 "{...}"
EXPIRE cache:user:42 3600

# 올바른 패턴: 단일 원자 명령
SET cache:user:42 "{...}" EX 3600
```

---

### 원인 D: 대량 동시 만료 (latency spike)

**증거**: `LATENCY HISTORY expire-cycle` 이벤트가 특정 시각(배치 등록 시각 + TTL)에 집중, `expired_keys` 카운터가 특정 시각에 급증

**원리**: Redis의 active expire는 초당 10회 샘플링으로 만료 키를 정리한다. 동일 TTL로 등록된 대량 키가 같은 시각에 만료되면 이 사이클이 길어지며 다른 요청을 블로킹한다.

**해결**:
```
# TTL에 jitter 추가 (코드 레벨)
ttl = base_ttl + random(0, base_ttl * 0.1)    # ±10% 흩뜨리기

# 예: Java
long jitter = ThreadLocalRandom.current().nextLong(0, baseTtl / 10);
redisTemplate.expire(key, Duration.ofSeconds(baseTtl + jitter));
```

---

### 원인 E: fork 지연 — BGSAVE / AOF Rewrite (latency spike)

**증거**: `LATENCY HISTORY fork` 이벤트가 수백 ms 이상, spike 시각이 `rdb_last_bgsave_time`과 일치, `latest_fork_usec`가 큼

**원리**: `BGSAVE`와 AOF rewrite는 `fork()` 시스템 콜로 자식 프로세스를 만들어 처리한다. 메모리가 클수록 fork 비용이 크고, Copy-on-Write로 인해 쓰기가 많은 순간에 메모리가 일시 2배까지 사용될 수 있다.

**해결**:

```bash
# 1. 백업은 replica에서 수행 (master fork 부하 회피)
redis-cli -h <replica-host> CONFIG SET repl-diskless-sync no   # replica에서 RDB 수행

# 2. master에서 RDB 주기 완화 또는 비활성 (캐시 전용이면)
redis-cli CONFIG SET save ""     # RDB 완전 비활성 (캐시 전용)

# 3. AOF rewrite 트리거 임계값 완화 (더 드문 rewrite)
redis-cli CONFIG SET auto-aof-rewrite-percentage 200    # 기본 100 → 200 (2배 커졌을 때)
redis-cli CONFIG SET auto-aof-rewrite-min-size 128mb    # 기본 64mb → 128mb

# 4. rewrite 중 fsync 억제 (AOF rewrite 동안 일시적 유실 허용)
redis-cli CONFIG SET no-appendfsync-on-rewrite yes

# 5. 설정 영속화
redis-cli CONFIG REWRITE
```

인스턴스 메모리 자체를 줄이는 것이 근본 해결이다 — 수십 GB 단일 인스턴스보다 샤딩(Cluster 또는 여러 인스턴스)이 fork 비용 분산에 유리하다.

---

### 원인 F: AOF fsync 지연 (latency spike)

**증거**: `LATENCY HISTORY aof-write` 이벤트, `appendfsync always` 설정, 느린 디스크 I/O

**해결**:
```bash
# everysec로 변경 (always는 쓰기마다 fsync — latency에 직접 영향)
redis-cli CONFIG SET appendfsync everysec
redis-cli CONFIG SET no-appendfsync-on-rewrite yes

# 디스크 I/O 확인 (서버에서)
iostat -x 1 5    # %util이 높으면 디스크 병목
```

---

### 원인 G: swap 사용 (latency spike + 메모리 증가)

**증거**: `mem_fragmentation_ratio < 1.0`, OS에서 redis 프로세스의 swap 사용 확인

```bash
# 서버에서 redis 프로세스 swap 확인
cat /proc/$(pgrep redis-server)/status | grep -i swap
# 또는
redis-cli INFO memory | grep mem_fragmentation_ratio
```

**위험**: swap된 Redis는 디스크 I/O 속도로 응답 → 수 초 단위 latency. 가장 위험한 상태.

**해결**:
```bash
# maxmemory를 물리 메모리의 70-80% 이하로 설정 (fork·복제 버퍼 여유분 고려)
redis-cli CONFIG SET maxmemory 12gb    # 16GB 서버 기준 예시

# eviction 정책 설정 (캐시 용도)
redis-cli CONFIG SET maxmemory-policy allkeys-lfu    # 캐시에 권장

redis-cli CONFIG REWRITE
```

즉각 swap 해소가 필요하면 계획된 failover(replica 승격 후 master 재시작)를 고려한다.

---

### 원인 H: 메모리 단편화 (메모리 증가)

**증거**: `mem_fragmentation_ratio > 1.5`이지만 `used_memory`는 증가 추세가 적음, `MEMORY DOCTOR`에서 단편화 경고

**해결**:
```bash
# 온라인 defrag 활성화 (4.0+ 지원, 부하에 영향 — 점진적으로)
redis-cli CONFIG SET activedefrag yes
redis-cli CONFIG SET active-defrag-ignore-bytes 100mb   # 이 이상 낭비될 때만 시작
redis-cli CONFIG SET active-defrag-enabled yes
redis-cli CONFIG REWRITE

# 효과 확인 (수분 후)
redis-cli INFO memory | grep mem_fragmentation_ratio
```

activedefrag는 CPU를 소모하므로 `active-defrag-cpu-pct-min` / `active-defrag-cpu-pct-max` 범위를 설정해 peak 시간대 영향을 제한한다. 단편화가 심하면 계획된 failover(재시작)가 더 빠른 해소 방법이다.

---

### 원인 I: Transparent Huge Pages (latency spike)

**증거**: `LATENCY DOCTOR`에서 THP 경고 메시지 출력

**해결** (서버 OS에서 root 권한):
```bash
# 즉시 비활성
echo never > /sys/kernel/mm/transparent_hugepage/enabled
echo never > /sys/kernel/mm/transparent_hugepage/defrag

# 영속화 (/etc/rc.local 또는 systemd 서비스에 추가)
echo 'echo never > /sys/kernel/mm/transparent_hugepage/enabled' >> /etc/rc.local
echo 'echo never > /sys/kernel/mm/transparent_hugepage/defrag' >> /etc/rc.local
```

THP는 Redis의 fork + CoW 패턴과 충돌한다 — 대규모 페이지가 CoW로 복사될 때 비용이 크다. Redis 공식 문서에서 명시적으로 비활성을 권장한다.

---

### 원인 J: Hot Key (latency + CPU 독점)

**증거**: 특정 키가 전체 QPS의 큰 비율을 차지, LFU 정책 사용 중이면 `--hotkeys`로 직접 탐지

```bash
# LFU 정책 활성화 상태에서
redis-cli --hotkeys

# 특정 키의 접근 빈도 (LFU)
redis-cli OBJECT FREQ <key>

# 단기 샘플링 (주의: 운영 서버 부하, 수 초 이상 금지)
redis-cli MONITOR    # Ctrl+C로 중단. 실제 키 패턴 파악용
```

**해결** (비용 오름순):

1. **앱 레이어 로컬 캐시** (가장 효과적): 수백 ms~수 초 TTL로 인프로세스 캐시. hot key는 대부분 이것으로 해결된다.

2. **읽기 replica 분산**: 읽기 전용 hot key에 한해 replica로 read 분산.

3. **키 복제**: `item:42:replica:{0..N-1}`에 같은 값 N벌 쓰고 읽기는 `random(0, N-1)` 선택. 쓰기 비용 N배·일관성 관리 필요.

---

### 원인 K: Lua 스크립트 장기 실행 (latency spike)

**증거**: SLOWLOG에 `EVAL`이 수백 ms 이상

**원리**: Lua 스크립트는 실행 중 Redis 서버 전체를 블로킹한다.

**해결**:
```bash
# 스크립트 타임아웃 확인
redis-cli CONFIG GET lua-time-limit    # 기본 5000ms (이 이상이면 BUSY 에러)
```

- 스크립트에서 루프로 대량 데이터를 처리하는 패턴 제거
- 긴 작업은 클라이언트 측 SCAN 루프 + pipeline으로 전환
- EVALSHA + 스크립트 캐시로 전송량 절감

---

## 6. 예방 설정 체크리스트

진단 완료 후 아래 설정을 검토하고 적용한다. `CONFIG SET`은 런타임 반영이며 `CONFIG REWRITE`로 영속화한다.

```bash
# ── 메모리 안전망 ─────────────────────────────────────────────────────────
redis-cli CONFIG SET maxmemory 12gb                    # 서버 물리 메모리의 ~75%
redis-cli CONFIG SET maxmemory-policy allkeys-lfu      # 캐시 전용 인스턴스 기준

# ── Lazy Free (big key 삭제 블로킹 방지) ─────────────────────────────────
redis-cli CONFIG SET lazyfree-lazy-user-del yes
redis-cli CONFIG SET lazyfree-lazy-expire yes
redis-cli CONFIG SET lazyfree-lazy-eviction yes
redis-cli CONFIG SET lazyfree-lazy-server-del yes

# ── SLOWLOG 임계값 (현재 기본값 확인 후 조정) ────────────────────────────
redis-cli CONFIG GET slowlog-log-slower-than           # 기본 10000us = 10ms
redis-cli CONFIG SET slowlog-log-slower-than 5000      # 5ms로 낮춰 더 많이 캡처
redis-cli CONFIG SET slowlog-max-len 256               # 기본 128 → 늘리기

# ── Latency 모니터링 ──────────────────────────────────────────────────────
redis-cli CONFIG SET latency-monitor-threshold 100     # 100ms 이상 이벤트 수집

# ── AOF 설정 (데이터 중요도에 따라) ─────────────────────────────────────
redis-cli CONFIG SET appendfsync everysec
redis-cli CONFIG SET no-appendfsync-on-rewrite yes

# ── 단편화 defrag ─────────────────────────────────────────────────────────
redis-cli CONFIG SET activedefrag yes
redis-cli CONFIG SET active-defrag-ignore-bytes 100mb

# ── 영속화 ────────────────────────────────────────────────────────────────
redis-cli CONFIG REWRITE
```

---

## 7. 지속 모니터링 지표

장애 재발을 막기 위한 최소 모니터링 셋. 아래 지표를 Prometheus redis_exporter 또는 동등한 수집기로 수집한다.

| 지표 | 경보 조건 | 의미 |
|---|---|---|
| `used_memory` | 추세 우상향 지속 | 메모리 누수 or TTL 없는 키 누적 |
| `mem_fragmentation_ratio` | > 1.5 또는 < 1.0 | 단편화 / swap |
| `evicted_keys` rate | > 0 지속 | maxmemory 부족 |
| `expired_keys` rate | 특정 시각 스파이크 | TTL 몰림 |
| `keyspace_misses / (hits + misses)` | > 30% | 캐시 효율 저하 |
| `connected_clients` | 갑작스러운 급증 | 커넥션 풀 이상 |
| `latest_fork_usec` | > 100ms | fork 지연 |
| `master_repl_offset` 차 (master vs replica) | 지속 증가 | 복제 지연 |
| SLOWLOG 건수 (주기 수집) | 급증 | O(N) 명령 or big key |
| `rdb_last_bgsave_status` | ok 아닐 때 | RDB 실패 |
| `aof_last_write_status` | ok 아닐 때 | AOF 실패 |

---

## 빠른 참조: 증상 → 원인 → 섹션 매핑

| 증상 | 1순위 원인 | 진단 명령 | 해결 섹션 |
|---|---|---|---|
| latency spike + SLOWLOG에 KEYS/SMEMBERS 등 | O(N) 명령 | `SLOWLOG GET` | 원인 A |
| latency spike + SLOWLOG에 특정 키 반복 DEL/GET | Big Key | `--bigkeys`, `MEMORY USAGE` | 원인 B |
| latency spike + LATENCY HISTORY에 expire-cycle | 대량 동시 만료 | `LATENCY HISTORY expire-cycle` | 원인 D |
| latency spike + LATENCY HISTORY에 fork | BGSAVE/AOF rewrite | `INFO persistence`, `latest_fork_usec` | 원인 E |
| latency spike + `fragmentation_ratio < 1` | swap | `INFO memory`, `/proc/<pid>/status` | 원인 G |
| latency spike + LATENCY DOCTOR THP 경고 | Transparent Huge Pages | `LATENCY DOCTOR` | 원인 I |
| latency spike + SLOWLOG에 EVAL | Lua 장기 실행 | `SLOWLOG GET` | 원인 K |
| 메모리 증가 + TTL -1 키 다수 | TTL 없는 키 누적 | TTL 샘플링 스크립트 | 원인 C |
| 메모리 증가 + `--bigkeys`에서 대형 키 | Big Key | `--bigkeys`, `--memkeys` | 원인 B |
| 메모리 증가 + `fragmentation_ratio > 1.5` | 단편화 | `MEMORY DOCTOR` | 원인 H |
