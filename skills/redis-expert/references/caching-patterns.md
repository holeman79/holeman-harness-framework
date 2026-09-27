# Redis 캐싱 패턴 가이드

캐시 전략 선택, 3대 캐시 장애(스탬피드·관통·눈사태) 방지, DB-캐시 정합성, rate limiting 레시피.

## 목차
- [캐시 전략 선택](#캐시-전략-선택)
- [캐시 스탬피드 (Cache Stampede / Thundering Herd)](#캐시-스탬피드-cache-stampede--thundering-herd)
- [캐시 관통 (Penetration) — 없는 키 공격](#캐시-관통-penetration--없는-키-공격)
- [캐시 눈사태 (Avalanche) — 동시 만료·캐시 전체 다운](#캐시-눈사태-avalanche--동시-만료캐시-전체-다운)
- [DB-캐시 정합성](#db-캐시-정합성)
- [TTL 설계 원칙](#ttl-설계-원칙)
- [Rate Limiting 레시피](#rate-limiting-레시피)

## 캐시 전략 선택

| 전략 | 읽기 | 쓰기 | 적합 |
|---|---|---|---|
| **Cache-Aside** (기본값) | miss 시 앱이 DB 조회 후 SET | DB 갱신 후 캐시 **DEL** | 거의 모든 읽기 중심 워크로드. 다른 전략을 쓸 명확한 이유가 없으면 이것 |
| Read-Through | 캐시 계층이 DB 조회 대행 | - | 캐시 라이브러리/프록시가 지원할 때 (동작은 cache-aside와 동일 효과) |
| Write-Through | - | 캐시와 DB 동시 기록 | 쓰기 직후 읽기가 항상 hit여야 할 때. 쓰기 latency 증가 |
| Write-Behind | - | 캐시에 먼저, DB는 비동기 배치 | 쓰기 폭주 흡수(카운터 집계 등). **Redis 장애 시 유실** — 유실 허용 데이터만 |

Cache-aside에서 쓰기 시 **SET(갱신)이 아니라 DEL(삭제)** 하는 이유: 동시 쓰기 두 건이 캐시를 서로 다른 순서로 SET하면 마지막에 진 값이 남는다(stale 영구화). DEL은 다음 읽기가 DB에서 다시 채우므로 자가 치유된다. 갱신 비용이 큰 값이라 DEL이 부담이면 짧은 TTL과 병행.

## 캐시 스탬피드 (Cache Stampede / Thundering Herd)

인기 키가 만료되는 순간, 동시에 들어온 수백 요청이 전부 miss → 전부 DB로. 인기 키 + 무거운 쿼리 조합이면 DB가 죽는다.

대책 3가지 — 요구 수준에 따라 선택:

**1) 키별 뮤텍스 (가장 일반적)** — 재계산 권한을 1명에게만:
```
GET cache:item:42                       → miss
SET lock:item:42 {uuid} NX PX 3000     → 획득한 1명만 DB 조회 후 SET cache, DEL lock(Lua로 uuid 검증)
                                        → 실패한 나머지: 50~100ms 후 캐시 재시도 (or 짧은 폴링 수 회)
```
락 TTL은 재계산 소요의 2~3배. 실패 측이 무한 대기하지 않도록 재시도 상한 + 최종 fallback(DB 직행 or 503) 정의.

**2) 논리 만료 (stale-while-revalidate)** — 물리 TTL을 길게(또는 없이) 두고, 값 안에 논리 만료시각을 저장:
```
값 = {data: ..., logicalExpireAt: 1718000000}
읽기: 논리 만료 전 → 그대로 반환
      논리 만료 후 → stale 반환 + (뮤텍스 잡은 1명만) 비동기 재계산
```
miss가 아예 없어 latency가 가장 안정적. 대신 stale 허용이 전제고 구현 복잡도가 높다. 초고트래픽 hot key에 적합.

**3) 확률적 조기 재계산 (XFetch)** — 만료가 임박할수록 높은 확률로 미리 갱신:
```
now - delta × beta × ln(rand()) ≥ expireAt 이면 재계산   (delta=재계산 소요, beta≈1)
```
락 없이 분산 환경에서 동작. 트래픽이 충분히 높은 키에서만 효과적.

## 캐시 관통 (Penetration) — 없는 키 공격

존재하지 않는 ID 요청은 영원히 miss → 매번 DB행. 악의적 무작위 ID 공격이면 캐시가 무력화된다.

- **널 캐싱**: DB에도 없으면 `SET cache:item:999 "NULL" EX 60` — 짧은 TTL의 부재 표식 저장. 구현 1줄, 대부분 충분.
- **블룸 필터**: 존재하는 ID 전체를 블룸 필터에 적재, 필터에 없으면 조회 자체를 차단. 무작위 대량 공격 방어용. RedisBloom 모듈(`BF.ADD`/`BF.EXISTS`) 또는 앱 측 라이브러리. 오탐(false positive)은 통과되지만 미탐은 없음 — 삭제 불가 제약은 주기 재구축으로.
- 입구에서 형식 검증(음수 ID, 형식 불일치 즉시 거부)은 기본.

## 캐시 눈사태 (Avalanche) — 동시 만료·캐시 전체 다운

- **동시 만료**: 배치로 적재한 키들이 같은 TTL → 같은 시각 일제 만료 → DB 폭주. 해법: **TTL jitter** `TTL = base + rand(0, base×0.1~0.2)`. 모든 캐시 적재 코드에 기본 적용할 것.
- **캐시 인스턴스 다운**: 전 요청이 DB 직행. 해법: Redis HA(replica+Sentinel/cluster), 앱 측 서킷브레이커(캐시 장애 시 DB 보호를 위해 요청 제한·축소 응답), 핵심 데이터는 로컬 캐시 2차 방어선.

## DB-캐시 정합성

캐시와 DB는 분산 시스템이라 **완벽한 정합성은 불가능** — "얼마나 짧은 불일치 윈도우를 허용하는가"를 정하는 문제다.

권장 기본형: **DB 커밋 → 캐시 DEL** (cache-aside) + TTL 안전망.
- 남는 레이스: ①읽기 A가 miss로 DB에서 옛 값을 읽음 → ②쓰기 B가 DB 갱신+캐시 DEL → ③A가 옛 값을 SET. 확률은 낮지만(읽기가 쓰기보다 느려야 발생) 가능.
- 보강 수단 (요구 수준 순):
  - **TTL 안전망**: 불일치가 생겨도 TTL 내 자가 치유. 대부분의 서비스는 이걸로 충분.
  - **지연 이중 삭제**: 쓰기 후 DEL + 수백 ms 뒤 한 번 더 DEL(비동기). ③에서 남은 stale을 청소.
  - **CDC 기반 무효화**: DB 변경 로그(binlog 등)를 구독해 캐시 무효화 — 앱 코드와 분리되고 누락 없음. 인프라 비용 있음.
  - **버전 키**: `item:42:v{version}` — 갱신 시 버전 증가, 옛 키는 TTL로 소멸. 삭제 레이스 자체가 없어짐.
- "캐시 DEL 실패" 처리: 재시도 큐에 적재 후 비동기 재시도. 그래도 TTL이 최후 방어선.

## TTL 설계 원칙

- 모든 캐시 키에 TTL — 무효화 로직이 완벽해도 TTL은 버그·레이스의 최후 안전망.
- 길이 기준: `허용 가능한 최대 stale 시간`이 상한, `히트율이 유의미해지는 시간`이 하한. 모르겠으면 5~30분에서 시작해 히트율(`INFO stats`의 keyspace_hits/misses) 보고 조정.
- jitter 기본 적용 (위 눈사태 항목).
- 갱신형 TTL(접근 시 연장, `GETEX key EX 3600`)은 세션·인증 토큰에. 캐시에는 비추천 — hot key가 영원히 안 만료되어 stale 고착.

## Rate Limiting 레시피

| 방식 | 구현 | 특성 |
|---|---|---|
| **고정 윈도우** | `INCR rl:{user}:{분단위epoch}` + 첫 INCR 시 `EXPIRE` (Lua로 원자화) | 가장 싸다. 경계 문제: 윈도우 끝+시작에 몰리면 순간 2배 허용 |
| **슬라이딩 윈도우 로그** | ZADD(score=now) → `ZREMRANGEBYSCORE key -inf now-window` → ZCARD 비교 (Lua로 묶음) | 정확. 요청당 메모리·O(log N) 비용 — 한도가 큰 키엔 무거움 |
| **슬라이딩 윈도우 카운터** | 현재+직전 고정 윈도우를 가중 평균 | 정확도/비용 균형. 대부분의 실서비스 적정선 |
| **토큰 버킷** | Hash{tokens, last_refill} + Lua로 보충·차감 원자 처리 | 버스트 허용량(bucket size)과 평균 속도(refill rate)를 분리 제어 |

고정 윈도우 Lua (원자성 — INCR과 EXPIRE 사이 장애로 TTL 없는 키가 남는 것 방지):
```lua
local c = redis.call('INCR', KEYS[1])
if c == 1 then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
return c
```
앱에서 `c > limit`이면 거부. 분산 환경에서도 Redis가 단일 판정자라 그대로 동작한다.
