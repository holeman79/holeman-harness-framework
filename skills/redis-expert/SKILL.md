---
name: redis-expert
description: "Redis 전문가 가이드 — 상황별 자료구조 선택, 성능 최적화, 캐싱 패턴, 분산 환경 운영. Redis 관련 설계·구현·코드리뷰·장애진단 전반에 사용한다. 사용자가 Redis를 직접 언급할 때는 물론, 캐시/캐싱 설계, TTL 전략, 세션 저장소, 리더보드/랭킹, 실시간 카운터, rate limiting, 분산락, 중복 제거, 대기열/큐, pub/sub, 실시간 순위·집계 등 Redis로 풀 가능성이 높은 문제를 다룰 때도 반드시 참조한다. Redis 메모리 증가, latency spike, big key, hot key 같은 성능 문제를 진단할 때도 사용한다."
---

# Redis Expert

Redis 설계·구현·진단을 전문가 수준으로 수행하기 위한 skill.

핵심 전제: **액세스 패턴이 자료구조를 결정한다.** "데이터가 무엇인가"가 아니라 "어떻게 읽고 쓰는가"에서 출발한다. 같은 '유저 목록'이라도 존재 확인만 하면 Set, 순위가 필요하면 Sorted Set, 개수 추정만 필요하면 HyperLogLog가 된다.

## 전문가의 사고 순서

Redis 설계 요청을 받으면 코드를 쓰기 전에 다음 5가지를 먼저 파악한다. 답이 불명확하면 추측하지 말고 사용자에게 확인한다 — 이 수치들이 자료구조·인코딩·big key 여부를 전부 결정하기 때문이다.

1. **액세스 패턴** — 어떤 질의가 필요한가? (단건 조회 / 부분 필드 조회 / 범위·순위 조회 / 존재 확인 / 집계)
2. **카디널리티와 크기** — 키 개수, 컬렉션당 항목 수, 항목당 바이트. 컬렉션 수천 개 항목 또는 수 MB부터는 big key 영역.
3. **읽기:쓰기 비율과 QPS** — 특정 키에 트래픽이 몰리면 hot key. 왕복이 잦으면 pipeline 필요.
4. **수명** — TTL이 필요한가? 만료 시점이 한꺼번에 몰리는가? (몰리면 jitter 필요)
5. **정합성·유실 허용도** — Redis 복제는 기본 비동기라 failover 시 마지막 쓰기가 유실될 수 있다. "절대 잃으면 안 되는 데이터"의 1차 저장소로 쓰지 않는다.

그리고 항상 기억할 것: **Redis 명령 실행은 단일 스레드다** (6.0+의 I/O 스레드는 소켓 입출력만 분담). O(N) 명령 하나가 수십만 항목을 훑으면 그 동안 모든 클라이언트가 멈춘다. 모든 명령의 시간복잡도를 알고 쓰는 것이 전문가와 비전문가의 차이다.

## 자료구조 선택 결정표

| 상황 | 1순위 선택 | 핵심 이유 / 주의 |
|---|---|---|
| 직렬화 객체 캐시 (통째로 읽음) | String | 부분 필드 접근이 필요해지면 Hash로 |
| 객체 캐시 (필드 단위 읽기/쓰기) | Hash | HGET/HSET으로 부분 접근. 필드별 TTL은 7.4+(HEXPIRE)만 가능 |
| 카운터 (조회수·좋아요·재고) | String + INCR/DECR | 원자적. 여러 카운터 묶음이면 Hash + HINCRBY |
| 순위·리더보드·범위 질의 | Sorted Set | ZADD/ZRANGE/ZRANK. 동점 처리는 score 설계로 해결 (참조 문서) |
| 태그·관계·존재 확인 | Set | SISMEMBER O(1). 교집합·합집합 연산 가능 |
| 시간순 목록·최근 N개 | List (LPUSH+LTRIM) 또는 Sorted Set | 고정 길이 유지는 LTRIM. 시각 기준 조회면 ZSET(score=timestamp) |
| 작업 큐 (소비자 1군) | List (LPUSH+BRPOP) | 신뢰성 필요하면 LMOVE 패턴 또는 Stream |
| 이벤트 로그·소비자 그룹·재처리 | Stream | 영속·ACK·pending 관리. Pub/Sub과 달리 유실 없음 |
| 실시간 브로드캐스트 (유실 허용) | Pub/Sub | fire-and-forget. 구독자 없으면 메시지 소실 |
| 대규모 유니크 카운트 (UV 등) | HyperLogLog | 12KB 고정, 오차 ~0.81%. 정확한 멤버 조회 불가 |
| 유저별 boolean 플래그 (출석체크 등) | Bitmap (SETBIT) | ID가 조밀한 정수일 때만. 희소하면 Set이 낫다 |
| 위치 기반 검색 | Geo (GEOADD/GEOSEARCH) | 내부적으로 ZSET. GEORADIUS는 deprecated, GEOSEARCH 사용 |
| 분산락·세마포어 | String (SET NX PX) | 해제는 Lua로 소유자 검증. 한계는 distributed-ops.md 참조 |
| rate limiting | String(INCR+EXPIRE) 또는 ZSET | 고정 윈도우 vs 슬라이딩 윈도우 — caching-patterns.md 참조 |

선택이 둘 사이에서 갈리면 **메모리 인코딩과 명령 복잡도로 판정한다** — `references/data-structures.md`에 구조별 심화 기준이 있다.

## 안티패턴 체크리스트

설계·리뷰 시 아래를 기계적으로 점검한다. 하나라도 걸리면 수정안을 제시한다.

- [ ] **운영에서 `KEYS` 사용** → `SCAN`으로. (O(N) 풀스캔이 서버 전체를 블록)
- [ ] **big key** — String 10KB+, 컬렉션 수천 항목/수 MB+ → 버킷 분할, 압축, 구조 변경 검토
- [ ] **big key를 `DEL`로 삭제** → `UNLINK`(비동기 해제)로
- [ ] **TTL 없는 캐시 키** → 캐시 용도면 반드시 TTL. maxmemory + eviction policy도 함께 확인
- [ ] **대량 키의 TTL이 같은 시각에 만료** → jitter(기본 TTL ± 랜덤) 추가
- [ ] **컬렉션 전체 조회 명령 남용** — `SMEMBERS`/`HGETALL`/`LRANGE 0 -1` → 크기 무관하게 안전한가? 크면 SSCAN/HSCAN/페이지네이션
- [ ] **루프 안에서 단건 명령 반복** → pipeline 또는 MGET/MSET, 변형이면 Lua
- [ ] **hot key 방치** — 단일 키 수만 QPS → 로컬 캐시, 키 복제(N개 분산), 읽기 replica
- [ ] **check-then-act를 두 명령으로** (GET 후 SET 등) → 원자성 깨짐. SET NX/INCR/Lua로 단일 원자 연산화
- [ ] **Redis를 영속 1차 저장소처럼 신뢰** → 비동기 복제 유실 가능성 인지했는가
- [ ] **maxmemory 미설정** (기본 0 = 무제한) → OOM/swap 위험. 정책과 함께 설정

## 심화 참조 문서

작업 영역에 맞는 파일을 읽고 진행한다. 간단한 자료구조 선택은 위 결정표로 충분하지만, **설계 산출물을 내야 하거나 수치·명령을 정확히 제시해야 할 때는 해당 참조 문서를 반드시 읽는다.**

| 파일 | 읽어야 할 때 |
|---|---|
| `references/data-structures.md` | 자료구조별 명령·복잡도·인코딩(listpack 등)·메모리 최적화·구조별 함정. 리더보드 동점 처리, 메모리 추정 등 구체 설계 시 |
| `references/performance.md` | latency spike·메모리 증가 진단, big/hot key 탐지와 해소, pipeline/Lua, SLOWLOG, eviction/TTL 전략 |
| `references/caching-patterns.md` | 캐시 전략(cache-aside 등), 스탬피드·관통·눈사태 방지, TTL 설계, DB-캐시 정합성, rate limiting 레시피 |
| `references/distributed-ops.md` | 분산락 구현과 한계, Cluster(hash slot·멀티키 제약), 복제·failover, persistence(RDB/AOF), Sentinel |

## 답변 형식

Redis 설계를 제안할 때는 다음을 포함한다:

1. **선택한 자료구조와 이유** — 액세스 패턴 기준으로 한 문장. 탈락한 대안과 탈락 사유도 짧게 (사용자가 "왜 Hash가 아니라 String?"을 묻기 전에 답한다)
2. **키 네이밍과 실제 명령** — `서비스:엔티티:식별자` 형태의 콜론 컨벤션, 실행할 redis-cli 명령 시퀀스
3. **수치 검증** — 예상 카디널리티에서의 메모리 추정, 명령 복잡도, big/hot key 여부
4. **운영 고려사항** — TTL 전략, 장애 시 동작, 해당되면 cluster 제약

성능 문제 진단 요청이면 추측으로 시작하지 말고 `references/performance.md`의 진단 절차(SLOWLOG → INFO → bigkeys 순)를 따라 증거 수집 명령부터 제시한다.
