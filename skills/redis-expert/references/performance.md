# Redis 성능 최적화·진단 가이드

latency spike·메모리 증가 진단 절차, big/hot key 대응, 왕복 최적화(pipeline/Lua), 메모리·TTL·eviction 전략.

## 목차
- [Latency 진단 절차](#latency-진단-절차)
- [Latency의 전형적 원인](#latency의-전형적-원인)
- [메모리 진단 절차](#메모리-진단-절차)
- [Big Key](#big-key)
- [Hot Key](#hot-key)
- [왕복(RTT) 최적화: Pipeline / MGET / Lua](#왕복rtt-최적화-pipeline--mget--lua)
- [TTL·만료 메커니즘](#ttl만료-메커니즘)
- [maxmemory와 Eviction 정책](#maxmemory와-eviction-정책)

## Latency 진단 절차

추측하지 말고 이 순서로 증거를 모은다:

```bash
# 1. 느린 명령 확인 (기본 임계 10ms, slowlog-log-slower-than)
redis-cli SLOWLOG GET 20            # 어떤 명령이, 어떤 키에, 얼마나
redis-cli SLOWLOG RESET             # 측정 구간 초기화 후 재관찰

# 2. 명령 통계 — 호출량 대비 평균 소요(usec_per_call)가 큰 명령 찾기
redis-cli INFO commandstats

# 3. latency 이벤트 추적 (사전 설정 필요: latency-monitor-threshold 100)
redis-cli LATENCY HISTORY event     # fork, expire-cycle, command 등 이벤트별
redis-cli LATENCY DOCTOR            # 자동 분석 소견

# 4. 베이스라인 — 서버 자체 vs 네트워크 분리
redis-cli --latency -h host         # 평상시 RTT
redis-cli --intrinsic-latency 100   # OS/VM 자체 지연 (서버에서 실행)

# 5. 메모리·fork·연결 상태 한눈에
redis-cli INFO stats memory clients persistence
```

읽을 지표: `instantaneous_ops_per_sec`, `connected_clients`, `blocked_clients`, `latest_fork_usec`(fork 비용), `mem_fragmentation_ratio`, `evicted_keys`, `expired_keys`, `keyspace_misses/hits`(히트율).

## Latency의 전형적 원인

빈도순. SLOWLOG/LATENCY 결과를 아래에 대응시킨다.

| 원인 | 증거 | 해법 |
|---|---|---|
| O(N) 명령 (KEYS, SMEMBERS, HGETALL, LRANGE 0 -1, 큰 SINTER, SORT) | SLOWLOG에 해당 명령 | SCAN 계열·페이지네이션·사전계산으로 대체 |
| big key 조회/삭제 | SLOWLOG의 GET/DEL + 특정 키 반복 | 아래 [Big Key](#big-key) |
| 대량 동시 만료 | LATENCY의 expire-cycle, `expired_keys` 스파이크가 특정 시각 집중 | TTL jitter |
| fork (BGSAVE, AOF rewrite) | `latest_fork_usec` 큼, LATENCY의 fork 이벤트, 저장 시점과 spike 일치 | 인스턴스 메모리 줄이기(여러 샤드), 저장 시점 분산, replica에서 백업 |
| AOF fsync 지연 (디스크 느림) | LATENCY aof-* 이벤트 | `appendfsync everysec` + `no-appendfsync-on-rewrite yes`, 디스크 분리 |
| swap | OS에서 redis 프로세스 swap 사용, `mem_fragmentation_ratio < 1` | maxmemory를 물리 메모리 안으로, swap 회피 |
| Transparent Huge Pages | LATENCY DOCTOR 경고 | THP 비활성 (`never`) |
| 클라이언트 폭주/커넥션 폭증 | `connected_clients` 급증 | 커넥션 풀 점검, maxclients |
| Lua 장기 실행 | SLOWLOG의 EVAL, BUSY 에러 | 스크립트 분할 — Lua 실행 중엔 서버 전체 블록 |

## 메모리 진단 절차

```bash
redis-cli INFO memory      # used_memory(데이터) vs used_memory_rss(OS 관점)
redis-cli MEMORY DOCTOR    # 자동 소견
redis-cli MEMORY STATS     # 키 오버헤드, dataset 비율 등 상세

# 큰 키 찾기 (SCAN 기반이라 운영에서 안전, replica에서 실행 권장)
redis-cli --bigkeys                 # 타입별 최대 키 (항목 수 기준)
redis-cli --memkeys                 # 메모리 사용 기준 (MEMORY USAGE 샘플링)
redis-cli MEMORY USAGE key SAMPLES 0   # 특정 키 정밀 측정

# 키 분포 파악 — 프리픽스별 개수/메모리 집계가 필요하면 SCAN 루프 스크립트
redis-cli --scan --pattern 'session:*' | head
```

해석:
- `used_memory` 증가 추세 → TTL 없는 키 누적이 1순위 의심. `redis-cli --scan`으로 샘플링해 `TTL key`가 -1인 비율 확인.
- `mem_fragmentation_ratio > 1.5` → 단편화. `activedefrag yes` 또는 재시작(계획된 failover)으로 회수.
- `ratio < 1` → swap 중. 가장 위험한 상태 — maxmemory 재설정 우선.
- `used_memory`는 안 늘었는데 RSS만 큼 → 단편화 또는 과거 피크의 흔적.

## Big Key

휴리스틱 임계: **String ≥ 10KB, 컬렉션 ≥ 5,000항목 또는 ≥ 10MB**. 문제: 조회 시 직렬화·네트워크 비용, 삭제·만료 시 블로킹, cluster에서 샤드 불균형, 복제 버퍼 압박.

**탐지**: `redis-cli --bigkeys` / `--memkeys` (위 참조).

**해소**:
- **버킷 분할**: `post:comments:{postId}` 거대 List → `post:comments:{postId}:{page}`. Hash라면 `user:{id/1000}` 식으로 해시 버킷.
- **압축**: 통째로 읽는 큰 String은 클라이언트에서 압축(LZ4/zstd) 후 저장 — CPU와 교환.
- **구조 변경**: 전체를 안 읽는데 통 JSON이면 Hash로 분해, 멤버 나열이 불필요하면 HLL/Bitmap으로.
- **안전한 삭제**: `DEL` 대신 `UNLINK` (백그라운드 해제). 설정으로 일괄 적용: `lazyfree-lazy-user-del yes`, `lazyfree-lazy-expire yes`, `lazyfree-lazy-eviction yes`. 거대 컬렉션을 점진 비우기: SCAN 계열(HSCAN+HDEL, SSCAN+SREM)로 배치 삭제.

## Hot Key

단일 키 QPS가 비정상적으로 높아 한 샤드/인스턴스 CPU를 독점하는 상태. cluster를 늘려도 해당 키는 한 노드에 있으므로 **스케일아웃으로 해결 불가**.

**탐지**: `redis-cli --hotkeys` (maxmemory-policy가 LFU 계열일 때만 동작), `OBJECT FREQ key` (LFU), 프록시/클라이언트 측 메트릭. `MONITOR`는 그 자체가 서버에 큰 부하 — 운영에서 수 초 이상 켜두지 않는다.

**해소** (위에서부터 싼 순서):
1. **로컬(인프로세스) 캐시**: 앱 메모리에 수백 ms~수 초 TTL로 캐시. 대부분의 hot key는 이걸로 끝난다. Redis 6+면 클라이언트 사이드 캐싱(RESP3 invalidation tracking)도 옵션.
2. **읽기 replica 분산**: 읽기 전용 hot key면 replica로 read 분산. 복제 지연 허용 필요.
3. **키 복제**: `item:42:copy:{0..N}`에 같은 값 N벌 쓰고 읽기는 랜덤 선택. 쓰기 N배·정합성 관리 비용 — 1·2로 안 될 때만.

## 왕복(RTT) 최적화: Pipeline / MGET / Lua

루프 안의 단건 명령이 가장 흔한 성능 낭비다. 1000건 GET = 1000 RTT ≈ (RTT 1ms 기준) 1초. 같은 작업이 pipeline이면 수십 ms.

| 수단 | 원자성 | 용도 |
|---|---|---|
| MGET/MSET, HMGET, 가변인자 명령 | 명령 단위 원자 | 동종 다건 — 가장 단순, 우선 고려 |
| **Pipeline** | 없음 (사이에 다른 클라이언트 명령 끼어들 수 있음) | 이종 다건 일괄 전송. 원자성 불필요한 대량 작업의 기본기 |
| MULTI/EXEC | 묶음 실행 (롤백은 없음) | 끼어들기 방지가 필요한 묶음. 조건 분기 불가 |
| **Lua (EVAL)** / Function (7.0+) | 완전 원자 + 로직 가능 | read-modify-write, check-then-act. 단, 실행 중 서버 전체 블록 — 짧게 유지, 루프로 대량 처리 금지 |

Lua 사용 규칙: 키는 반드시 `KEYS[]`로 전달(cluster 호환), `EVALSHA`+스크립트 캐시로 전송량 절감, 수만 건 처리 같은 긴 작업은 Lua가 아니라 클라이언트 측 SCAN 루프 + pipeline으로.

cluster에서는 pipeline/MGET/Lua 모두 **같은 슬롯 키**끼리만 묶인다 — distributed-ops.md 참조.

## TTL·만료 메커니즘

만료는 두 경로로 일어난다: **lazy**(키 접근 시 확인) + **active**(주기 샘플링 — 초당 10회, 만료 키 비율이 높으면 추가 사이클). 그 귀결:

- 대량 키가 같은 시각에 만료되면 active expire 사이클이 길어져 latency spike → **TTL에 jitter**: `기본TTL + rand(0, 기본TTL × 0.1)`.
- 만료됐지만 접근·샘플링 전인 키는 메모리를 점유 중일 수 있다 — `INFO`의 expired_keys와 실제 메모리 해제는 시차가 있다.
- `EXPIRE key ttl NX|XX|GT|LT` (7.0+): "TTL이 없을 때만 부여(NX)", "연장만 허용(GT)" 같은 조건부 갱신.
- 쓰기+TTL은 한 명령으로: `SET key val EX 60`. SET 후 별도 EXPIRE는 사이에 죽으면 TTL 없는 키가 남는다.

## maxmemory와 Eviction 정책

`maxmemory 0`(기본)은 무제한 — 캐시 용도면 반드시 설정한다 (물리 메모리의 ~70-80%, fork·복제 버퍼 여유분 고려).

| 정책 | 동작 | 선택 기준 |
|---|---|---|
| noeviction (기본) | 메모리 차면 쓰기 에러 | Redis를 저장소로 쓸 때 (큐·세션 등 지우면 안 되는 데이터) |
| allkeys-lru | 전체에서 LRU | 순수 캐시, 균등한 접근 패턴 |
| **allkeys-lfu** (4.0+) | 전체에서 LFU | 순수 캐시 + 접근 빈도 편중(hot/cold 뚜렷) — 캐시면 대체로 이게 최선 |
| volatile-lru / volatile-lfu | TTL 있는 키에서만 | 캐시(TTL 있음)와 영속 데이터(TTL 없음) 혼재 시 |
| volatile-ttl | TTL 임박 순 | TTL로 우선순위를 직접 통제할 때 |
| allkeys-random / volatile-random | 랜덤 | 특수한 경우 외 비추천 |

주의: 캐시와 영속 데이터를 한 인스턴스에 섞는 것 자체가 안티패턴에 가깝다 — eviction 정책이 충돌하므로 **용도별 인스턴스 분리**가 정석. `evicted_keys`가 꾸준히 증가하면 용량 부족 신호(scale up 또는 TTL 단축).
