# Redis 자료구조 심화 가이드

구조별 핵심 명령·복잡도·내부 인코딩·메모리 특성·함정. 모든 인코딩 임계값은 Redis 7.x 기본값 기준 (`CONFIG GET *listpack*`으로 확인 가능).

## 목차
- [내부 인코딩과 메모리 최적화 (공통)](#내부-인코딩과-메모리-최적화-공통)
- [String](#string)
- [Hash](#hash)
- [List](#list)
- [Set](#set)
- [Sorted Set](#sorted-set)
- [Stream](#stream)
- [Bitmap](#bitmap)
- [HyperLogLog](#hyperloglog)
- [Geo](#geo)
- [구조 선택이 갈리는 대표 케이스](#구조-선택이-갈리는-대표-케이스)

## 내부 인코딩과 메모리 최적화 (공통)

Redis는 컬렉션이 작을 때 포인터 기반 자료구조 대신 연속 메모리 블록(**listpack**, 7.0 이전엔 ziplist)을 쓴다. 메모리가 수 배 차이 나므로, **컬렉션을 임계값 아래로 유지하는 설계 자체가 최적화 기법**이다.

| 구조 | 컴팩트 인코딩 조건 (기본값) | 초과 시 |
|---|---|---|
| Hash | 항목 ≤128 (`hash-max-listpack-entries`) AND 값 ≤64B (`hash-max-listpack-value`) | hashtable |
| Sorted Set | 항목 ≤128 AND 값 ≤64B (`zset-max-listpack-*`) | skiplist + hashtable |
| Set | 정수만 ≤512개 → intset / 일반 ≤128 (7.2+, `set-max-listpack-entries`) | hashtable |
| List | 노드당 항목 수 `list-max-listpack-size`(기본 128) | quicklist (listpack들의 연결 리스트 — 자동) |
| String | ≤44B → embstr (단일 할당) / 정수 → int | raw |

확인: `OBJECT ENCODING key`, 측정: `MEMORY USAGE key SAMPLES 0`.

**키 자체의 오버헤드**: 톱레벨 키 하나당 메타데이터(dictEntry+robj+sds)로 수십 바이트가 붙는다. 수백만 개의 작은 키-값을 저장할 때는 톱레벨 String 수백만 개보다 **Hash로 버킷팅**(예: `user:{id/1000}` Hash에 field=`id%1000`)하면 listpack 인코딩 덕에 메모리가 크게(수 배) 절감된다. 단, 버킷당 128 항목/64B 임계 초과 시 효과가 사라지므로 버킷 크기를 임계값에 맞춘다. 트레이드오프: 필드별 TTL 불가(7.4 미만), 버킷 단위 만료만 가능.

임계값은 `CONFIG SET`으로 올릴 수 있으나, listpack은 접근이 O(N)이므로 수백 이상으로 올리면 CPU와 교환하는 것이다. 기본값 부근이 균형점.

## String

바이너리 세이프 블롭, 최대 512MB. 캐시·카운터·락·비트 연산의 기반.

| 명령 | 복잡도 | 메모 |
|---|---|---|
| GET / SET | O(1) | `SET key val EX 60 NX` — TTL·조건부를 한 명령에 (SETEX+별도 EXPIRE 금지: 원자성) |
| INCR / INCRBY / INCRBYFLOAT | O(1) | 원자적 카운터. 64bit 정수 범위 |
| MGET / MSET | O(N) | 다건 왕복 절감. cluster에선 same-slot 제약 |
| GETEX / GETDEL (6.2+) | O(1) | 조회하며 TTL 갱신 / 조회 후 삭제 |
| APPEND, GETRANGE, SETRANGE | O(1)~ | 부분 조작. 큰 문자열에 SETRANGE로 구멍 내면 zero-fill 메모리 폭증 주의 |

**함정**: JSON 블롭을 String에 넣고 한 필드 바꾸려고 GET→파싱→SET 하는 패턴. 필드 단위 접근이 잦으면 Hash로. 10KB 넘는 String은 big key 후보 — 네트워크 직렬화 비용이 latency에 그대로 반영된다.

## Hash

필드-값 맵. 객체 표현의 기본.

| 명령 | 복잡도 | 메모 |
|---|---|---|
| HGET / HSET / HDEL | O(1) (필드당) | HSET은 다중 필드 가능 |
| HINCRBY | O(1) | 객체 내 카운터 (예: 게시글별 조회수·좋아요를 한 Hash에) |
| HMGET | O(N) N=요청 필드 수 | 필요한 필드만 — HGETALL 대신 |
| HGETALL | **O(N) 전체** | 필드 수천 개면 위험. HSCAN으로 |
| HRANDFIELD (6.2+) | O(N) | 랜덤 샘플링 |
| HEXPIRE (7.4+) | | 필드 단위 TTL. 7.4 미만은 불가 — 필드 TTL이 필수면 구조 재설계(키 분리 or ZSET+timestamp) |

**함정**: 무한히 자라는 Hash (예: 전체 유저를 한 Hash에). 항목 수가 카디널리티와 같이 자라면 big key가 된다 — 버킷 분할 설계로 시작할 것.

## List

양끝 삽입/제거 O(1)인 deque. quicklist 구현.

| 명령 | 복잡도 | 메모 |
|---|---|---|
| LPUSH / RPUSH / LPOP / RPOP | O(1) | |
| BLPOP / BRPOP | O(1) | 블로킹 소비 — polling 없는 작업 큐 |
| LMOVE / BLMOVE (6.2+) | O(1) | `LMOVE src dst RIGHT LEFT` — 처리중 목록으로 옮기는 reliable queue 패턴 (RPOPLPUSH는 deprecated) |
| LRANGE | O(S+N) | `LRANGE key 0 -1` 전체 조회는 크기 비례 — 금지 패턴 |
| LTRIM | O(N) 제거 수 | `LPUSH` + `LTRIM key 0 99` = 최근 100개 고정 목록 |
| LINSERT / LREM / LINDEX | O(N) | 중간 접근은 전부 O(N) — 잦으면 List가 아닌 다른 구조 |

**함정**: 중간 요소 접근·검색이 필요한데 List를 쓰는 것. List는 양끝 연산 전용이라고 생각할 것. 소비자 그룹·ACK·재처리가 필요한 큐면 List가 아니라 Stream.

## Set

순서 없는 유니크 컬렉션.

| 명령 | 복잡도 | 메모 |
|---|---|---|
| SADD / SREM / SISMEMBER | O(1) | 존재 확인의 정석 |
| SMISMEMBER (6.2+) | O(N) N=질의 수 | 다건 존재 확인 |
| SCARD | O(1) | |
| SMEMBERS | **O(N) 전체** | 큰 Set이면 SSCAN |
| SINTER / SUNION / SDIFF | O(N~N*M) | 집합 연산은 강력하지만 큰 Set 간 연산은 무겁다. 결과 저장은 *STORE 변형 |
| SINTERCARD (7.0+) | | 교집합 '개수만' — LIMIT로 조기 종료 가능, SINTER+카운트보다 효율적 |
| SRANDMEMBER / SPOP | O(1)~O(N) | 추첨·랜덤 샘플링 |

**함정**: "공통 친구", "둘 다 좋아한 게시물" 같은 교집합 질의가 Set의 킬러 기능이지만, 수십만 항목 Set끼리 실시간 SINTER는 latency spike 원인. 미리 계산해 캐시하거나 SINTERCARD LIMIT 사용.

## Sorted Set

score(double)로 정렬된 유니크 멤버. 순위·범위·시계열의 만능 구조.

| 명령 | 복잡도 | 메모 |
|---|---|---|
| ZADD | O(log N) | `GT`/`LT`/`NX`/`XX` 옵션(6.2+)으로 조건부 갱신 — "최고점만 기록"은 `ZADD key GT score member` |
| ZRANGE | O(log N + M) | 6.2+에서 BYSCORE/BYLEX/REV 통합 (`ZRANGEBYSCORE` 등은 deprecated) |
| ZRANK / ZREVRANK | O(log N) | 순위 조회. 7.2+ `WITHSCORE` |
| ZINCRBY | O(log N) | 실시간 점수 누적 |
| ZRANGESTORE (6.2+) | | 범위 결과를 다른 키로 |
| ZREMRANGEBYSCORE / BYRANK | O(log N + M) | 슬라이딩 윈도우·상위 N 유지의 핵심 |
| ZPOPMIN / BZPOPMIN | O(log N) | 우선순위 큐 |
| ZCOUNT | O(log N) | score 범위 개수 |

**리더보드 설계 레시피**:
- 상위 100: `ZRANGE lb 0 99 REV WITHSCORES`
- 내 순위: `ZREVRANK lb user:42` (0-based)
- 내 주변 ±10: rank 조회 후 `ZRANGE lb {rank-10} {rank+10} REV`
- **동점 처리**: 같은 score면 멤버 사전순 정렬이라 "먼저 달성한 사람이 위" 요구를 못 지킨다. score를 합성: `score = 점수 * 2^EPOCH_BITS + (MAX_TS - timestamp)` 또는 `점수.{보수화된 타임스탬프 소수부}`. double 정밀도는 정수 2^53까지만 보장 — 합성 시 비트 예산 확인.
- 100만 멤버 ZSET ≈ 멤버당 100~200B(멤버 길이 의존) ≈ 100~200MB. 단일 키로 가능하지만 cluster 분산 불가 — 샤딩 필요하면 시즌별/리그별 키 분리.

**시계열 패턴**: score=epoch millis로 넣고 `ZRANGE key {from} {to} BYSCORE` + 주기적 `ZREMRANGEBYSCORE key -inf {cutoff}` — 슬라이딩 윈도우 rate limiter, 최근 활동 피드의 기반.

## Stream

append-only 로그 + 소비자 그룹. Kafka-lite.

| 명령 | 메모 |
|---|---|
| XADD key MAXLEN ~ 10000 * field val | `~`(근사 트리밍)가 정확 트리밍보다 훨씬 효율적. ID 자동생성 `*` |
| XREAD / XREADGROUP GROUP g c BLOCK ms | 그룹 소비. `>` = 새 메시지만 |
| XACK | 처리 완료 확인. ACK 전 메시지는 PEL(pending)에 남음 |
| XAUTOCLAIM (6.2+) | 죽은 소비자의 pending 메시지 회수 — 재처리 보장의 핵심 |
| XPENDING | pending 모니터링 (쌓이면 소비자 장애 신호) |

**Pub/Sub vs Stream vs List 선택**: 유실 허용 실시간 브로드캐스트 → Pub/Sub. 단일 소비자군 단순 큐 → List. 영속성·다중 소비자 그룹·ACK·재처리·되감기 → Stream. Stream은 MAXLEN 트리밍 없으면 무한 증식한다 — XADD에 항상 MAXLEN `~` 포함할 것.

## Bitmap

String 위의 비트 연산. ID가 **조밀한 정수**일 때만 효율적.

- `SETBIT attend:2026-06-11 {userId} 1` / `GETBIT` / `BITCOUNT` / `BITOP AND|OR|XOR dest k1 k2` / `BITPOS`
- 유저 1000만 출석체크 = 10M bits ≈ 1.25MB/일. 연속 출석은 BITOP AND.
- **함정**: 최대 offset만큼 메모리 할당 — userId가 2^32 근처 희소 ID면 SETBIT 한 번에 512MB. 희소하면 Set, 추정만 필요하면 HLL.
- `BITFIELD`: 한 String에 임의 비트폭 정수 배열 패킹 (`BITFIELD key SET u8 #idx val`) — 초고밀도 카운터 배열.

## HyperLogLog

카디널리티 추정. 키당 최대 12KB 고정, 표준 오차 0.81%.

- `PFADD uv:2026-06-11 user:42`, `PFCOUNT uv:2026-06-11`, `PFMERGE month a b c`
- DAU/UV처럼 "몇 명인지"만 필요하고 "누구인지"는 불필요할 때. 일별 HLL을 PFMERGE하면 기간 유니크.
- 멤버 조회·삭제 불가. 정확한 수치가 계약상 필요하면(과금 등) 부적합.

## Geo

ZSET 위에 geohash를 score로 인코딩. ZSET 명령 혼용 가능 (ZREM으로 삭제).

- `GEOADD key lon lat member`, `GEOSEARCH key FROMLONLAT lon lat BYRADIUS 5 km ASC WITHDIST`
- GEORADIUS/GEORADIUSBYMEMBER는 deprecated (6.2+) — GEOSEARCH / GEOSEARCHSTORE 사용.
- "주변 N km 매장/기사 찾기". 정밀 측위가 아닌 검색·필터 용도 (오차 수 m).

## 구조 선택이 갈리는 대표 케이스

**String(JSON) vs Hash — 객체 캐시**: 항상 통째로 읽고 쓰면 String(직렬화 1회, 명령 1회). 필드 단위 갱신·부분 조회가 있으면 Hash. Hash는 ≤128필드/64B면 listpack로 String JSON보다 메모리 효율적인 경우가 많다. 중첩 구조는 Hash로 표현 불가 → String(JSON) 또는 키 분해.

**Set vs Bitmap vs HLL — 유니크 집합**: 멤버 조회 필요 → Set. ID가 조밀한 정수 & 대규모 & boolean 연산 → Bitmap. 개수 추정만 → HLL. 대략 메모리: Set(100만 int) ~수십 MB, Bitmap(1000만) 1.25MB, HLL 12KB.

**List vs ZSET — 최근 항목 피드**: 단순 최신 N개 → List+LTRIM (싸다). "특정 시각 이후" 질의나 중복 제거·갱신 필요 → ZSET(score=ts). ZSET이 메모리 ~2배.

**ZSET vs Stream — 시계열**: 질의 중심(범위 조회, 갱신) → ZSET. 소비 중심(소비자 그룹, ACK, 순차 처리) → Stream.
