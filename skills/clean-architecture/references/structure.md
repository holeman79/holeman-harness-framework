# 패키지 트리

clean-architecture SKILL.md 에서 옮긴 상세다. 규칙 요약은 SKILL.md 가 정본이다.

## §4-1 영속화 어댑터 패키지 트리

```
{group}.domain.{domain}/
├── repository/                      # 도메인의 포트를 구현
│   ├── {Domain}CommandCoreRepository.kt   # implements {Domain}CommandRepository
│   └── {Domain}QueryCoreRepository.kt     # implements {Domain}QueryRepository
├── dao/                             # 순수 DB 접근 (DSL/JPA Repository)
│   ├── {Domain}CommandDao.kt
│   └── {Domain}QueryDao.kt
└── entity/
    ├── {Domain}Entity.kt            # toDomain(), companion.from(row)
    └── table/
        └── {Domain}Table.kt         # Exposed Table 정의 (또는 JPA Entity)
```

## §5 boot-web 패키지 트리

```
{group}/
├── config/                          # Spring Config (Security, Web, ObjectMapper, ...)
│   ├── SecurityConfig.kt
│   └── WebConfig.kt
├── support/                         # Web 횡단 관심사
│   ├── security/                    # 인증 필터, 인가 인터셉터
│   ├── error/                       # GlobalExceptionHandler
│   ├── payload/response/            # 공통 응답 포맷 (ApiError, CursorResponse 등)
│   └── validation/                  # ValidationPatterns 등 검증 상수
└── domain.{domain}/
    └── api/
        ├── {Domain}Api.kt           # Controller (@RestController)
        ├── request/
        │   └── {Action}Request.kt
        └── response/
            └── {Action}Response.kt
```

