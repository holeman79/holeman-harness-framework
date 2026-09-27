# Redis 분산 환경·운영 가이드

분산락의 올바른 구현과 한계, Cluster 제약, 복제·failover, persistence 선택, 토폴로지 결정.

## 목차
- [분산락](#분산락)
- [복제(Replication)와 그 한계](#복제replication와-그-한계)
- [토폴로지 선택: 단일 / Sentinel / Cluster](#토폴로지-선택-단일--sentinel--cluster)
- [Cluster 제약사항](#cluster-제약사항)
- [Persistence: RDB vs AOF](#persistence-rdb-vs-aof)
- [운영 안전수칙](#운영-안전수칙)

## 분산락

**올바른 단일 인스턴스 락**:
```
획득: SET lock:resource {uuid} NX PX 30000     # uuid = 소유자 토큰
해제: Lua — 내 락일 때만 삭제 (GET 후 DEL 두 명령으로 하면 만료+재획득 사이 남의 락을 지울 수 있다)
  if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end
```
- 락 TTL은 임계 구역 예상 소요의 2~3배. 작업이 길어질 수 있으면 **워치독**(백그라운드에서 주기적 `PEXPIRE` 연장) — 직접 구현보다 검증된 클라이언트 라이브러리의 락 구현 사용 권장.
- 재시도는 지수 백오프 + 상한. 스핀 금지.

**근본 한계 — 반드시 인지하고 설계**:
1. **TTL 만료 레이스**: GC pause·네트워크 지연으로 작업이 TTL을 넘기면, 락이 풀려 두 클라이언트가 동시에 임계 구역에 있게 된다. uuid 검증은 "남의 락 삭제"만 막지 이 동시 진입은 못 막는다.
2. **failover 유실**: 복제가 비동기라, master에 락을 잡은 직후 master가 죽고 replica가 승격되면 락 정보가 없다 → 두 번째 클라이언트도 락 획득.
3. **Redlock**: 독립 노드 N대 과반 획득으로 ②를 완화하려는 알고리즘이지만, clock drift·pause에 대한 안전성 논쟁(Kleppmann)이 있고 운영 복잡도가 높다.

**실무 결론**: Redis 락은 **효율성용**(중복 작업 방지 — 깨져도 결과가 멱등하거나 손해가 비용뿐)으로 쓴다. **정확성용**(돈·재고처럼 동시 진입이 곧 장애)이면 최종 방어선을 다른 곳에 둔다 — DB 유니크 제약/조건부 UPDATE, 버전 칼럼(낙관적 락), 또는 fencing token을 검증하는 저장소. "락 잡았으니 안전"이 아니라 "락이 깨져도 시스템이 안전"하게 설계하는 것이 전문가의 기준.

## 복제(Replication)와 그 한계

- 복제는 **비동기**: master가 ack한 쓰기도 replica 도달 전 master가 죽으면 유실. failover가 곧 "마지막 수 초의 쓰기 유실 가능"이다.
- `WAIT numreplicas timeout`: N개 replica 전파를 동기 대기 — 유실 확률을 낮출 뿐 보장은 아니다(승격 선택은 별개).
- `min-replicas-to-write N` + `min-replicas-max-lag S`: 복제가 끊긴 master가 계속 쓰기를 받아 유실 폭을 키우는 것을 제한.
- replica 읽기 분산 시 **복제 지연** 허용 여부를 데이터별로 판단 (read-your-writes 필요한 데이터는 master에서).

## 토폴로지 선택: 단일 / Sentinel / Cluster

| 토폴로지 | 선택 기준 |
|---|---|
| 단일 + replica | 데이터가 한 인스턴스 메모리에 들어가고, 수동 failover 허용 (개발·소규모) |
| **Sentinel** | 데이터는 한 인스턴스에 들어가지만 **자동 failover** 필요. 멀티키 연산·Lua 제약 없음 |
| **Cluster** | 데이터가 한 인스턴스 메모리를 넘거나(샤딩) 쓰기 처리량 분산 필요. 멀티키 제약 감수 |

흔한 오판: "HA = Cluster". 데이터가 수십 GB 이내면 Sentinel이 제약 없이 단순하다. Cluster는 **용량/처리량 샤딩이 필요할 때** 선택하는 것.

## Cluster 제약사항

키는 `CRC16(key) mod 16384` 슬롯으로 노드에 분배된다. 설계에 영향을 주는 제약:

- **멀티키 연산(MGET, SINTER, 트랜잭션, pipeline, Lua의 KEYS[])은 같은 슬롯의 키끼리만 가능.** 위반 시 `CROSSSLOT` 에러.
- **해시 태그**로 의도적 동거: `{user:42}:profile`과 `{user:42}:settings`는 `{}` 안만 해싱되어 같은 슬롯 → 함께 연산 가능. 단, 태그를 남용해 한 슬롯에 데이터가 몰리면 그 노드만 비대해진다(스큐).
- **DB는 0번만** (SELECT 불가). 논리 분리는 키 프리픽스로.
- 클라이언트는 cluster-aware여야 함 (MOVED/ASK 리다이렉트 처리).
- 거대 단일 키(big key)는 분할 불가 — 슬롯 단위로만 분산되므로 100GB ZSET은 cluster로도 못 나눈다. 키 설계 단계에서 샤딩(예: `lb:{season}:{shard}`)을 해야 한다.
- KEYS/SCAN은 노드별 실행 — 전체 스캔은 모든 master를 순회해야 한다.

## Persistence: RDB vs AOF

| | RDB (스냅샷) | AOF (명령 로그) |
|---|---|---|
| 유실 범위 | 마지막 스냅샷 이후 전부 (분 단위) | `appendfsync everysec` 기준 최대 ~1초 |
| 복구 속도 | 빠름 | 느림 (로그 재생) — 7.0+ hybrid(RDB preamble)로 완화 |
| 런타임 비용 | BGSAVE fork — 메모리 클수록 fork 지연·CoW 메모리 스파이크 | 디스크 fsync — 느린 디스크면 latency 영향, rewrite 시 fork |

권장:
- **순수 캐시**: persistence 끄거나 RDB만 (재시작 시 웜업 단축용). AOF 비용을 캐시에 지불할 이유가 없다.
- **잃으면 아픈 데이터**: AOF `appendfsync everysec` + hybrid (`aof-use-rdb-preamble yes`) + RDB 병행(백업용). `always`는 latency 비용이 커서 특수한 경우만.
- fork 비용은 인스턴스 메모리에 비례 — 수십 GB 단일 인스턴스보다 작은 인스턴스 여러 개가 운영상 유리한 핵심 이유.
- 백업·스냅샷은 replica에서 수행해 master의 fork 부하 회피.

## 운영 안전수칙

- `FLUSHALL`/`FLUSHDB`는 `ASYNC` 옵션으로, 그리고 운영에선 rename-command 또는 ACL로 차단 검토.
- 설정 변경은 `CONFIG SET`(런타임) 후 `CONFIG REWRITE`로 영속화 — 재시작 시 증발 방지.
- 모니터링 최소 셋: 메모리(used/rss/fragmentation), 히트율, evicted_keys, connected_clients, 복제 지연(`master_repl_offset` 차), latency(SLOWLOG), `rdb_last_bgsave_status`/`aof_last_write_status`.
- 클라이언트 타임아웃 < 서버 `timeout`, 커넥션 풀 상한은 `maxclients` 고려해 산정.
- 버전 업그레이드 전 deprecated 명령 확인 (GEORADIUS→GEOSEARCH, RPOPLPUSH→LMOVE, ZRANGEBYSCORE→ZRANGE BYSCORE 등).
