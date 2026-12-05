from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .report import check_text


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="schemadrift", description="DB 마이그레이션 위험도 분석기")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="마이그레이션 SQL 파일 검사")
    c.add_argument("files", nargs="+")
    c.add_argument("--format", choices=["md", "json"], default="md")
    c.add_argument("--large", default="", help="대형 테이블 목록(쉼표 구분). 예: orders,events")
    c.add_argument("--baseline", help="현재 스키마 SQL(타입 축소 판정용)")
    c.add_argument("--fail-on", choices=["low", "medium", "high", "critical"], default="high",
                   help="이 심각도 이상이면 종료코드 1 (기본 high)")
    args = p.parse_args(argv)

    large = [t for t in args.large.split(",") if t.strip()]
    try:
        baseline = Path(args.baseline).read_text(encoding="utf-8") if args.baseline else ""
        reports = [check_text(Path(f).read_text(encoding="utf-8"), f, large, baseline) for f in args.files]
    except OSError as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2
    for r in reports:
        print(r.to_markdown() if args.format == "md" else r.to_json())
    # 지원 형식으로 보고서를 만든 뒤 정책 임계값을 종료 코드로 전달한다. 파일을 읽을 수 없는 오류와 위험 발견은 서로 다른 결과다.
    return 1 if any(r.fails(args.fail_on.upper()) for r in reports) else 0


if __name__ == "__main__":
    raise SystemExit(main())
