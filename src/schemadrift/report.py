"""분석 결과 -> Report(마크다운/JSON)."""
from __future__ import annotations

import json
from dataclasses import dataclass

from .parser import Op, parse_sql
from .rules import RANK, SEVERITIES, Finding, analyze


@dataclass
class Report:
    file: str
    statements: int
    findings: list[Finding]

    @property
    def counts(self) -> dict[str, int]:
        c = {s: 0 for s in SEVERITIES}
        for f in self.findings:
            c[f.severity] += 1
        return c

    @property
    def max_severity(self) -> str | None:
        return max((f.severity for f in self.findings), key=RANK.__getitem__, default=None)

    # 표의 표시 순서에 의존하지 않고 심각도 순번으로 임계값을 계산한다. 여러 결과 중 하나만 높아도 CI 수준 기준을 충족한다.
    def fails(self, threshold: str) -> bool:
        return any(RANK[f.severity] >= RANK[threshold] for f in self.findings)

    def to_json(self) -> str:
        return json.dumps({
            "file": self.file, "statements": self.statements,
            "max_severity": self.max_severity, "counts": self.counts,
            "findings": [f.to_dict() for f in self.findings],
        }, ensure_ascii=False, indent=2)

    def to_markdown(self) -> str:
        c = self.counts
        verdict = "✅ 위험 요소 없음" if not self.findings else f"⚠️ 최고 심각도: **{self.max_severity}**"
        lines = [f"# SchemaDrift 리포트 — `{self.file}`", "",
                 f"{verdict} · 분석한 연산 {self.statements}개 · 발견 {len(self.findings)}건", "",
                 "| " + " | ".join(SEVERITIES) + " |", "|" + "---|" * len(SEVERITIES),
                 "| " + " | ".join(str(c[s]) for s in SEVERITIES) + " |", ""]
        for f in self.findings:
            lines += [f"## [{f.severity}] {f.rule} {f.to_dict()['title']} (line {f.line}, `{f.table}`)", "",
                      f"- 문제: {f.message}", f"- 권장: {f.suggestion}", f"- SQL: `{f.sql}`", ""]
        return "\n".join(lines)


def check_text(text: str, name: str = "<stdin>", large_tables=(), baseline_text: str = "") -> Report:
    ops: list[Op] = parse_sql(text)
    base = parse_sql(baseline_text) if baseline_text else []
    return Report(name, len(ops), analyze(ops, large_tables, base))
