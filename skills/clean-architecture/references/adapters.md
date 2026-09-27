# 외부 API·외부 시스템 어댑터

clean-architecture SKILL.md 에서 옮긴 상세다. 규칙 요약은 SKILL.md 가 정본이다.

## §4-2·4-3 외부 API·외부 시스템 어댑터

외부 공급자(증권사 OpenAPI, Yahoo Finance, 결제 PG 등)마다 **한 모듈**을 둔다. 한 모듈은 그 공급자에 대한 모든 어댑터 + 모듈 전용 설정만 갖는다.

```
{prefix}-{vendor}-client/
└── src/main/
    ├── kotlin/{group}/{vendor}/...
    │   ├── {Capability}Client.kt            # 공급자 내부 호출 단위 (예: 토큰 발급, 단일 endpoint)
    │   └── {DomainCapability}CoreClient.kt  # 도메인 포트(*Client) 구현체
    └── resources/config/application.yml
```

- 도메인 포트명: `XxxClient` (역할 기반, 공급자 무관)
- 어댑터 클래스명: `{Vendor}XxxCoreClient` 또는 `{Vendor}XxxClient` (공급자명 접두 + 포트명). 포트와 import 충돌이 나지 않게 둘 중 하나는 접두를 두텁게 가진다
- 한 공급자 모듈 안에 여러 도메인 포트의 어댑터가 공존해도 된다
- 토큰 발급/공급자 SDK 같은 모듈 내부 컴포넌트는 도메인 포트와 무관하므로 `*Client` 접미만 붙여 자유롭게 둔다

### 4-3. 그 외 외부 시스템 어댑터 (`*-jwt-core`, `*-sms-sender`, ...)

각 모듈은 **하나의 외부 시스템에 대한 어댑터 + 그 모듈 전용 설정**만 갖는다.

```
{prefix}-sms-sender/
└── src/main/
    ├── kotlin/{group}/...
    │   ├── {Vendor}SmsSender.kt        # implements SmsSender (도메인의 포트)
    │   └── mock/LocalSmsSender.kt      # local profile용 mock 구현
    └── resources/config/application.yml
```

- 어댑터 클래스명: **구현 기술/벤더 + 포트명** (`CoolSmsSender`, `BCryptPasswordEncryptor`, `JwtTokenManager`, `HashidsIdObfuscator`). `Adapter` 단어는 쓰지 않는다
- 한 어댑터 모듈에 여러 도메인의 어댑터가 들어가도 된다 (예: Redis 모듈에 auth, cache 도메인 어댑터 공존)
- 모듈 자체 설정은 **그 모듈의 `src/main/resources/config/`** 에 둔다. boot 모듈에 몰아넣지 않는다

