# SchemaDrift

DB 스키마 마이그레이션(.sql)을 **실행 전에** 분석해 위험을 심각도별로 알려주는 도구입니다. Python 표준 라이브러리만 사용합니다.

## 탐지 규칙

| ID | 설명 | 심각도 |
|---|---|---|
| SD001 | 컬럼 삭제 | HIGH |
| SD002 | 테이블 삭제 | CRITICAL |
| SD003 | 기본값 없는 NOT NULL 컬럼 추가 | HIGH |
| SD004 | 타입 축소(HIGH) / 타입 계열 변경·판단불가(MEDIUM) | HIGH/MEDIUM |
| SD005 | `--large` 테이블의 락·재작성 위험 | MEDIUM~HIGH |
| SD006 | 외래키 컬럼 인덱스 누락 | MEDIUM |
| SD007 | 컬럼/테이블 이름 변경 | MEDIUM |
| SD008 | 기존 컬럼 NOT NULL 전환 | MEDIUM |
| SD009 | 인덱스 삭제 | LOW |

## 사용법

```powershell
# 설치 없이 실행
$env:PYTHONPATH = "src"
python -m schemadrift check samples/02_risky_alter.sql --baseline samples/01_create_schema.sql --large orders

# JSON 출력 (CI 용)
python -m schemadrift check samples/03_fk_and_rename.sql --format json --fail-on medium
```

| 옵션 | 설명 |
|---|---|
| `--format md\|json` | 출력 형식 (기본 md) |
| `--large a,b` | 대형 테이블 목록 (SD005 판정) |
| `--baseline FILE` | 현재 스키마 SQL. 타입 축소 판정에 사용 |
| `--fail-on low\|medium\|high\|critical` | 이 이상이면 종료코드 1 (기본 high) |

종료코드: `0` 통과, `1` 임계치 이상 위험, `2` 입력 오류.

## 테스트

```powershell
python -m unittest discover -s tests -v
```

## 구조

```
src/schemadrift/  parser.py(문장 분리·DDL 해석) · rules.py(규칙 엔진) · report.py · cli.py
samples/          안전/위험 마이그레이션 예제 3종
tests/            단위 테스트
docs/             요구사항 분석서·명세서·개발일정표·포트폴리오·순서도·데이터 정의서
```

## 한계

- 정규식 기반이라 모든 SQL 방언을 지원하지 않으며, 인식하지 못한 구문은 무시합니다.
- DB에 접속하지 않으므로 대형 테이블은 `--large`로, 이전 타입은 `--baseline`으로 알려줘야 합니다.
- 컬럼명이 `key`/`index` 인 MySQL 스타일 구문은 인덱스 정의로 오인될 수 있습니다.

## 문서

- [요구사항 분석서](docs/01_요구사항분석서.md) · [요구사항 명세서](docs/02_요구사항명세서.md) · [개발 일정표](docs/03_개발일정표.md) · [포트폴리오](docs/04_포트폴리오.md) · [순서도](docs/05_순서도.md) · [데이터 정의서](docs/06_데이터정의서.md)
