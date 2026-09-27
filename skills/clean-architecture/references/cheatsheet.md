# 빠른 위치 결정 표

clean-architecture SKILL.md 에서 옮긴 상세다. 규칙 요약은 SKILL.md 가 정본이다.

## §9 빠른 위치 결정 표


| 클래스 한 줄 설명 | 모듈 | 패키지 |
|-------------------|------|--------|
| `@RestController` | `*-boot-web` | `domain.{domain}.api` |
| Request DTO | `*-boot-web` | `domain.{domain}.api.request` |
| Response DTO | `*-boot-web` | `domain.{domain}.api.response` |
| `GlobalExceptionHandler` 항목 | `*-boot-web` | `support.error` |
| Spring Batch JobConfig | `*-boot-batch` | `job.domain.{domain}` |
| Spring Batch Reader/Processor/Writer | `*-boot-batch` | `job.domain.{domain}` — 부르는 대상은 [batch.md](batch.md) |
| `@Service` (Command — 쓰기) | `*-domain-core` | `domain.{domain}.application` 의 `{Domain}CommandService` |
| `@Service` (Query — 읽기) | `*-domain-core` | `domain.{domain}.application` 의 `{Domain}QueryService` |
| Service 입력 | `*-domain-core` | 파라미터로 직접(원시값/VO/`New{Domain}`) — command DTO는 웬만하면 만들지 않는다 |
| 조회 결과/읽기 모델 | `*-domain-core` | `domain.{domain}.domain` (Service 출력 전용 DTO 금지) |
| 애그리거트/엔티티 도메인 | `*-domain-core` | `domain.{domain}.domain` |
| Value Object | `*-domain-core` | `domain.{domain}.domain` (또는 하위 컨텍스트) |
| Validator (`@Component`) | `*-domain-core` | `domain.{domain}.domain` |
| 분기 추출 컴포넌트 (Upserter 류, `@Component`) | `*-domain-core` | `domain.{domain}.domain` (`application` 아님) |
| Port 인터페이스 | `*-domain-core` | `domain.{domain}.domain.port` |
| 도메인 예외 | `*-domain-core` | `domain.{domain}.exception` |
| Repository 구현체 (RDB) | `*-db-core` | `domain.{domain}.repository` |
| DAO | `*-db-core` | `domain.{domain}.dao` |
| Entity / Table | `*-db-core` | `domain.{domain}.entity` / `domain.{domain}.entity.table` |
| Redis Repository/Dao | `*-redis-core` | `domain.{domain}.{repository\|dao\|entity}` |
| 외부 HTTP/REST API 어댑터 (증권사·시세 등) | `infrastructure/client/*-{vendor}-client` | `{group}.{vendor}.{capability}` |
| 외부 시스템 어댑터 (JWT/SMS/Crypto 등) | `infrastructure/support/*` | 자유 (관례적으로 `{group}.domain` 또는 `{group}.{tech}` 하위) |

