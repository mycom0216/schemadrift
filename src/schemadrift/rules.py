"""위험 규칙 엔진. 스키마 상태를 순차 추적하며 Op마다 Finding을 만든다."""
from __future__ import annotations

from dataclasses import dataclass, asdict

from .parser import Op, fmt_type, norm_name

SEVERITIES = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
RANK = {s: i for i, s in enumerate(SEVERITIES)}

RULES = {
    "SD001": "컬럼 삭제",
    "SD002": "테이블 삭제",
    "SD003": "기본값 없는 NOT NULL 컬럼 추가",
    "SD004": "컬럼 타입 변경(축소/비호환)",
    "SD005": "대형 테이블 락·재작성 위험",
    "SD006": "외래키 컬럼 인덱스 누락",
    "SD007": "이름 변경(앱 호환성)",
    "SD008": "기존 컬럼 NOT NULL 전환",
    "SD009": "인덱스 삭제",
}

INT_RANK = {"smallint": 1, "integer": 2, "bigint": 3}
STR_TYPES = {"char", "varchar", "text"}
INF = 10 ** 9


@dataclass
class Finding:
    rule: str
    severity: str
    line: int
    table: str
    sql: str
    message: str
    suggestion: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["title"] = RULES[self.rule]
        return d


def _str_size(t: dict) -> int:
    return INF if t["name"] == "text" or t["p"] is None else t["p"]


# 데이터 타입 변경은 단순 문자열 비교만으로 판단하지 않습니다. 저장할 수 있는 값의 범위가 넓어지는지 좁아지는지가 중요합니다.
# 한 단계의 변경과 변경 이력 전체에서 최종 상태를 계산하는 단계를 나눠 읽으세요.
def classify_change(old: dict, new: dict) -> str:
    """'narrow' | 'same' | 'widen' | 'incompatible'"""
    on, nn = old["name"], new["name"]
    if on in INT_RANK and nn in INT_RANK:
        a, b = INT_RANK[on], INT_RANK[nn]
        return "narrow" if b < a else "same" if a == b else "widen"
    if on in STR_TYPES and nn in STR_TYPES:
        a, b = _str_size(old), _str_size(new)
        return "narrow" if b < a else "same" if a == b else "widen"
    if on == nn == "numeric":
        op, np_ = old["p"] or INF, new["p"] or INF
        os_, ns = old["s"] or 0, new["s"] or 0
        if np_ < op or ns < os_:
            return "narrow"
        return "same" if (np_, ns) == (op, os_) else "widen"
    return "same" if on == nn else "incompatible"


class Analyzer:
    def __init__(self, large_tables=()):
        self.large = {norm_name(t) for t in large_tables if t.strip()}
        self.state: dict[str, dict] = {}
        self.new: set[str] = set()
        self.pending_fks: list[tuple[str, str, int, str]] = []
        self.findings: list[Finding] = []

    def _st(self, table: str) -> dict:
        return self.state.setdefault(table, {"cols": {}, "indexed": set()})

    def _add(self, rule, sev, op, msg, fix):
        self.findings.append(Finding(rule, sev, op.line, op.table, op.sql, msg, fix))

    def _large(self, op: Op) -> bool:
        return op.table in self.large and op.table not in self.new

    def apply(self, op: Op, emit: bool = True) -> None:
        # 기준 스키마도 같은 상태 갱신 로직으로 해석하지만, 경고를 기록하는 함수만 끈다. 이전 타입 정보는 다음 마이그레이션 검사에서 재사용한다.
        add = self._add if emit else (lambda *a, **k: None)
        t, st, k = op.table, self._st(op.table), op.kind
        if k == "create_table":
            self.new.add(t)
            self.state[t] = {"cols": {n: c["type"] for n, c in op.attrs["columns"].items()},
                             "indexed": set(op.attrs["indexed"])}
            for col in op.attrs["fks"]:
                self.pending_fks.append((t, col, op.line, op.sql))
        elif k == "drop_table":
            add("SD002", "CRITICAL", op, f"테이블 {t} 삭제는 데이터 영구 손실 및 의존 코드 장애를 유발합니다.",
                "삭제 대신 이름 변경(_deprecated) 후 유예 기간을 두고, 백업·롤백 계획을 첨부하세요.")
            self.state.pop(t, None)
            self.new.discard(t)
        elif k == "add_column":
            d = op.attrs
            if d["not_null"] and not d["default"] and t not in self.new:
                add("SD003", "HIGH", op, f"{t}.{d['name']}: 기본값 없는 NOT NULL 추가는 기존 행이 있으면 실패하거나 앱 INSERT를 깨뜨립니다.",
                    "NULL 허용으로 추가 → 백필 → SET NOT NULL 순서의 다단계 마이그레이션을 쓰세요.")
            if self._large(op):
                add("SD005", "MEDIUM", op, f"대형 테이블 {t}: ADD COLUMN은 DB 버전/기본값 종류에 따라 락 또는 테이블 재작성이 발생할 수 있습니다.",
                    "저트래픽 시간대 적용, lock_timeout 설정, 온라인 스키마 변경 도구를 검토하세요.")
            st["cols"][d["name"]] = d["type"]
            if d["indexed"]:
                st["indexed"].add(d["name"])
            if d["fk"]:
                self.pending_fks.append((t, d["name"], op.line, op.sql))
        elif k == "drop_column":
            add("SD001", "HIGH", op, f"{t}.{op.attrs['name']} 삭제: 해당 컬럼을 읽는 배포 중인 앱 버전이 즉시 실패합니다.",
                "먼저 앱에서 사용을 제거·배포한 뒤 다음 릴리스에서 삭제하세요(expand/contract).")
            st["cols"].pop(op.attrs["name"], None)
        elif k == "alter_type":
            name, new_t = op.attrs["name"], op.attrs["type"]
            old_t = st["cols"].get(name)
            if old_t is None:
                add("SD004", "MEDIUM", op, f"{t}.{name} → {fmt_type(new_t)}: 이전 타입을 알 수 없어 축소 여부를 판단할 수 없습니다.",
                    "--baseline으로 현재 스키마 SQL을 함께 지정하면 정확히 판정합니다.")
            else:
                c = classify_change(old_t, new_t)
                if c == "narrow":
                    add("SD004", "HIGH", op, f"{t}.{name}: {fmt_type(old_t)} → {fmt_type(new_t)} 축소. 기존 값이 잘리거나 변환 실패할 수 있습니다.",
                        "MAX/길이 사전 검사 쿼리로 데이터 적합성을 확인하고, 새 컬럼 추가→복사→교체를 고려하세요.")
                elif c == "incompatible":
                    add("SD004", "MEDIUM", op, f"{t}.{name}: {fmt_type(old_t)} → {fmt_type(new_t)} 타입 계열 변경. 명시적 변환(USING)과 데이터 검증이 필요합니다.",
                        "USING 절과 변환 실패 행 사전 점검 쿼리를 준비하세요.")
            if self._large(op):
                add("SD005", "HIGH", op, f"대형 테이블 {t}: 타입 변경은 전체 재작성과 장시간 배타 락을 유발할 수 있습니다.",
                    "신규 컬럼 + 배치 백필 + 스왑 방식 또는 온라인 변경 도구를 사용하세요.")
            st["cols"][name] = new_t
        elif k == "set_not_null":
            add("SD008", "MEDIUM", op, f"{t}.{op.attrs['name']}: 기존 NULL 행이 있으면 실패합니다.",
                "NULL 행 백필 후 적용하세요. (PostgreSQL: CHECK (col IS NOT NULL) NOT VALID → VALIDATE 후 SET NOT NULL)")
            if self._large(op):
                add("SD005", "MEDIUM", op, f"대형 테이블 {t}: SET NOT NULL은 전체 스캔 중 락이 유지됩니다.",
                    "NOT VALID 제약 + VALIDATE CONSTRAINT 방식을 사용하세요.")
        elif k == "rename_column":
            add("SD007", "MEDIUM", op, f"{t}.{op.attrs['old']} → {op.attrs['new']}: 구버전 앱과 쿼리가 즉시 깨집니다.",
                "신규 컬럼 추가·이중 쓰기 후 전환하는 단계적 방식을 권장합니다.")
            if op.attrs["old"] in st["cols"]:
                st["cols"][op.attrs["new"]] = st["cols"].pop(op.attrs["old"])
        elif k == "rename_table":
            add("SD007", "MEDIUM", op, f"테이블 {t} → {op.attrs['new']}: 구버전 앱과 쿼리가 즉시 깨집니다.",
                "호환 VIEW를 남기거나 단계적 전환 계획을 세우세요.")
            self.state[op.attrs["new"]] = self.state.pop(t, st)
        elif k == "add_fk":
            for col in op.attrs["columns"]:
                self.pending_fks.append((t, col, op.line, op.sql))
            if self._large(op):
                add("SD005", "MEDIUM", op, f"대형 테이블 {t}: FK 추가는 전체 검증 스캔 중 락이 유지됩니다.",
                    "NOT VALID 로 추가한 뒤 VALIDATE CONSTRAINT 를 별도 실행하세요.")
        elif k == "mark_indexed":
            st["indexed"].update(op.attrs["columns"])
        elif k == "create_index":
            if op.attrs["columns"]:
                st["indexed"].add(op.attrs["columns"][0])
            if self._large(op) and not op.attrs["concurrently"]:
                add("SD005", "HIGH", op, f"대형 테이블 {t}: CONCURRENTLY 없는 인덱스 생성은 쓰기를 차단합니다.",
                    "PostgreSQL은 CREATE INDEX CONCURRENTLY, MySQL은 ALGORITHM=INPLACE, LOCK=NONE 을 사용하세요.")
        elif k == "drop_index":
            add("SD009", "LOW", op, f"인덱스 {op.attrs['name']} 삭제: 해당 인덱스를 쓰던 쿼리가 느려질 수 있습니다.",
                "삭제 전 pg_stat_user_indexes 등으로 사용 이력을 확인하세요.")

    # 외래키 생성 직후에는 경고를 확정하지 않는다. 같은 마이그레이션의 후속 인덱스 생성까지 적용한 최종 상태를 본다.
    def finish(self) -> None:
        for table, col, line, sql in self.pending_fks:
            st = self.state.get(table)
            if st is not None and col not in st["indexed"]:
                self.findings.append(Finding(
                    "SD006", "MEDIUM", line, table, sql,
                    f"{table}.{col}: 외래키 컬럼에 선행 인덱스가 없어 JOIN·부모 행 삭제 시 풀스캔/락 경합이 발생합니다.",
                    f"CREATE INDEX ON {table} ({col}); 를 함께 추가하세요."))


def analyze(ops: list[Op], large_tables=(), baseline: list[Op] = ()) -> list[Finding]:
    a = Analyzer(large_tables)
    for op in baseline:
        a.apply(op, emit=False)
    # 기준에서 읽은 테이블은 이번 변경에서 새로 만든 테이블이 아니다. 기준의 대기 외래키도 지워 현재 변경 신고와 섞이지 않게 한다.
    a.new.clear()
    a.pending_fks.clear()
    for op in ops:
        a.apply(op)
    a.finish()
    return sorted(a.findings, key=lambda f: (-RANK[f.severity], f.line, f.rule))
