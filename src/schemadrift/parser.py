"""SQL 마이그레이션 파서: 주석 제거 -> 문장 분리 -> Op(연산) 목록.

완전한 SQL 파서가 아니라 마이그레이션에서 자주 쓰는 DDL(PostgreSQL/MySQL 공통 부분)만 정규식으로 해석한다.
인식하지 못한 구문은 조용히 무시한다(오탐보다 미탐을 택하고, README에 한계로 명시).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

IDENT = r'[`"\w.]+'
MULTI = (
    "character varying", "double precision",
    "timestamp with time zone", "timestamp without time zone",
    "time with time zone", "time without time zone",
)
CANON = {
    "int": "integer", "int4": "integer", "integer": "integer", "serial": "integer",
    "int8": "bigint", "bigserial": "bigint", "bigint": "bigint",
    "int2": "smallint", "smallint": "smallint", "smallserial": "smallint",
    "varchar": "varchar", "character varying": "varchar",
    "char": "char", "character": "char", "bpchar": "char",
    "decimal": "numeric", "numeric": "numeric",
    "bool": "boolean", "float8": "double precision", "float4": "real",
}
SERIAL = {"serial", "bigserial", "smallserial"}


@dataclass
class Op:
    kind: str          # create_table, drop_table, add_column, drop_column, alter_type, set_not_null,
    table: str         # rename_column, rename_table, add_fk, mark_indexed, create_index, drop_index
    line: int
    sql: str
    attrs: dict = field(default_factory=dict)


def norm_name(name: str) -> str:
    return name.replace('"', "").replace("`", "").strip().lower().rsplit(".", 1)[-1]


def strip_comments(text: str) -> str:
    """주석을 공백으로 치환(줄바꿈은 보존해서 줄 번호 유지)."""
    out, i, n, q = [], 0, len(text), None
    while i < n:
        c = text[i]
        if q:
            out.append(c)
            if c == q:
                q = None
            i += 1
        elif c in "'\"`":
            q = c
            out.append(c)
            i += 1
        elif text.startswith("--", i):
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            out.extend("\n" if ch == "\n" else " " for ch in text[i:j])
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def split_statements(text: str) -> list[tuple[int, str]]:
    stmts: list[tuple[int, str]] = []
    buf: list[str] = []
    q, line, start = None, 1, None
    # 주석을 제거한 뒤에도 원본 줄 번호를 유지한다. 인용된 세미콜론은 문장 끝으로 오인하지 않고 닫는 따옴표까지 버퍼에 넣는다.
    for c in strip_comments(text):
        if q:
            buf.append(c)
            if c == q:
                q = None
        elif c == ";":
            s = "".join(buf).strip()
            if s:
                stmts.append((start or line, s))
            buf, start = [], None
        else:
            if c in "'\"`":
                q = c
            if start is None and not c.isspace():
                start = line
            buf.append(c)
        if c == "\n":
            line += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append((start or line, tail))
    return stmts


def split_top(s: str) -> list[str]:
    parts, depth, q, cur = [], 0, None, []
    for c in s:
        if q:
            if c == q:
                q = None
        elif c in "'\"`":
            q = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        # 괄호 밖 쉼표만 ALTER의 여러 작업이나 CREATE의 컬럼을 나눈다. numeric(10,2)의 쉼표는 타입 내부 값으로 남긴다.
        elif c == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(c)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts


def parse_type(s: str) -> tuple[dict, str, bool]:
    """'varchar(50) NOT NULL' -> ({'name':'varchar','p':50,'s':None}, ' NOT NULL', False)"""
    s = s.strip()
    low = s.lower()
    name, rest = None, ""
    for mw in MULTI:
        if low.startswith(mw):
            name, rest = mw, s[len(mw):]
            break
    if name is None:
        m = re.match(r"\w+", s)
        if not m:
            return {"name": "", "p": None, "s": None}, s, False
        name, rest = m.group().lower(), s[m.end():]
    p = sc = None
    m2 = re.match(r"\s*\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\)", rest)
    if m2:
        p = int(m2.group(1))
        sc = int(m2.group(2)) if m2.group(2) else None
        rest = rest[m2.end():]
    serial = name in SERIAL
    return {"name": CANON.get(name, name), "p": p, "s": sc}, rest, serial


def fmt_type(t: dict | None) -> str:
    if not t:
        return "?"
    if t["p"] is None:
        return t["name"]
    return f'{t["name"]}({t["p"]}' + (f',{t["s"]})' if t["s"] is not None else ")")


def _cols(s: str) -> list[str]:
    out = []
    for x in split_top(s):
        x = x.strip()
        if x:
            out.append(norm_name(x.split()[0]))
    return out


def _column_def(s: str) -> dict | None:
    m = re.match(r"\s*(" + IDENT + r")\s+(.*)$", s, re.S)
    if not m:
        return None
    t, rest, serial = parse_type(m.group(2))
    tail = rest.lower()
    pk = bool(re.search(r"primary\s+key", tail))
    return {
        "name": norm_name(m.group(1)),
        "type": t,
        "not_null": bool(re.search(r"not\s+null", tail)) or pk,
        "default": bool(re.search(r"\bdefault\b|identity|auto_increment", tail)) or serial,
        "indexed": pk or bool(re.search(r"\bunique\b", tail)),
        "fk": bool(re.search(r"\breferences\s+" + IDENT, tail)),
    }


def _create_table(table: str, body: str, line: int, sql: str) -> Op:
    cols: dict[str, dict] = {}
    fks: list[str] = []
    indexed: list[str] = []
    pre = r"(?:constraint\s+\S+\s+)?"
    for item in split_top(body):
        low = " ".join(item.lower().split())
        m = re.match(pre + r"primary\s+key\s*\(([^)]*)\)", low)
        if m:
            c = _cols(m.group(1))
            indexed += c[:1]
            for name in c:
                if name in cols:
                    cols[name]["not_null"] = True
            continue
        m = re.match(pre + r"(?:unique(?:\s+(?:key|index))?|key|index)\s*(?:[\w`\"]+\s*)?\(([^)]*)\)", low)
        if m:
            indexed += _cols(m.group(1))[:1]
            continue
        m = re.match(pre + r"foreign\s+key\s*\(([^)]*)\)\s*references\s+" + IDENT, low)
        if m:
            fks += _cols(m.group(1))
            continue
        if re.match(r"(constraint|check|exclude|like)\b", low):
            continue
        d = _column_def(item)
        if d:
            cols[d["name"]] = {"type": d["type"], "not_null": d["not_null"]}
            if d["indexed"]:
                indexed.append(d["name"])
            if d["fk"]:
                fks.append(d["name"])
    return Op("create_table", table, line, sql, {"columns": cols, "fks": fks, "indexed": indexed})


def _alter_action(table: str, action: str, line: int, sql: str) -> list[Op]:
    a = action.strip()
    low = " ".join(a.lower().split())
    I, S = re.I, re.S
    m = re.match(r"add\s+(?:constraint\s+\S+\s+)?foreign\s+key\s*\(([^)]*)\)\s*references\s+" + IDENT, low)
    if m:
        return [Op("add_fk", table, line, sql, {"columns": _cols(m.group(1))})]
    m = re.match(
        r"add\s+(?:constraint\s+\S+\s+)?(?:primary\s+key|unique(?:\s+(?:key|index))?|key|index)"
        r"\s*(?:[\w`\"]+\s*)?\(([^)]*)\)", low)
    if m:
        return [Op("mark_indexed", table, line, sql, {"columns": _cols(m.group(1))[:1]})]
    if re.match(r"add\s+(constraint|check|exclude)\b", low):
        return []
    m = re.match(r"add\s+(?:column\s+)?(?:if\s+not\s+exists\s+)?(.+)$", a, I | S)
    if m:
        d = _column_def(m.group(1))
        return [Op("add_column", table, line, sql, d)] if d else []
    if re.match(r"drop\s+(constraint|index|key|primary|foreign|check)\b", low):
        return []
    m = re.match(r"drop\s+(?:column\s+)?(?:if\s+exists\s+)?(" + IDENT + ")", low)
    if m:
        return [Op("drop_column", table, line, sql, {"name": norm_name(m.group(1))})]
    m = re.match(r"alter\s+(?:column\s+)?(" + IDENT + r")\s+(?:set\s+data\s+)?type\s+(.+)$", a, I | S)
    if m:
        t, _, _ = parse_type(m.group(2))
        return [Op("alter_type", table, line, sql, {"name": norm_name(m.group(1)), "type": t})]
    m = re.match(r"modify\s+(?:column\s+)?(" + IDENT + r")\s+(.+)$", a, I | S)
    if m:
        t, _, _ = parse_type(m.group(2))
        return [Op("alter_type", table, line, sql, {"name": norm_name(m.group(1)), "type": t})]
    m = re.match(r"alter\s+(?:column\s+)?(" + IDENT + r")\s+set\s+not\s+null", low)
    if m:
        return [Op("set_not_null", table, line, sql, {"name": norm_name(m.group(1))})]
    m = re.match(r"rename\s+column\s+(" + IDENT + r")\s+to\s+(" + IDENT + ")", low)
    if m:
        return [Op("rename_column", table, line, sql,
                   {"old": norm_name(m.group(1)), "new": norm_name(m.group(2))})]
    m = re.match(r"rename\s+(?:to|as)\s+(" + IDENT + ")", low)
    if m:
        return [Op("rename_table", table, line, sql, {"new": norm_name(m.group(1))})]
    return []


# 정규식으로 지원하는 DDL만 중간 표현 Op로 변환한다. DB에 SQL을 보내지 않으며, Op가 없다는 사실은 임의 SQL이 안전하다는 보장이 아니다.
def parse_sql(text: str) -> list[Op]:
    ops: list[Op] = []
    I, S = re.I, re.S
    for line, stmt in split_statements(text):
        short = " ".join(stmt.split())[:120]
        m = re.match(
            r"create\s+(?:(?:global\s+|local\s+)?(?:temp|temporary)\s+|unlogged\s+)?table\s+"
            r"(?:if\s+not\s+exists\s+)?(" + IDENT + r")\s*\((.*)\)", stmt, I | S)
        if m:
            ops.append(_create_table(norm_name(m.group(1)), m.group(2), line, short))
            continue
        m = re.match(r"drop\s+table\s+(?:if\s+exists\s+)?(" + IDENT + r"(?:\s*,\s*" + IDENT + ")*)", stmt, I)
        if m:
            for t in m.group(1).split(","):
                ops.append(Op("drop_table", norm_name(t), line, short))
            continue
        m = re.match(
            r"create\s+(unique\s+)?index\s+(concurrently\s+)?(?:if\s+not\s+exists\s+)?"
            r"(?:(" + IDENT + r")\s+)?on\s+(?:only\s+)?(" + IDENT + r")\s*(?:using\s+\w+\s*)?\(([^)]*)\)",
            stmt, I | S)
        if m:
            ops.append(Op("create_index", norm_name(m.group(4)), line, short, {
                "unique": bool(m.group(1)), "concurrently": bool(m.group(2)),
                "columns": _cols(m.group(5))}))
            continue
        m = re.match(r"drop\s+index\s+(?:concurrently\s+)?(?:if\s+exists\s+)?(" + IDENT + r")(?:\s+on\s+(" + IDENT + "))?",
                     stmt, I)
        if m:
            ops.append(Op("drop_index", norm_name(m.group(2) or ""), line, short, {"name": norm_name(m.group(1))}))
            continue
        m = re.match(r"alter\s+table\s+(?:only\s+)?(?:if\s+exists\s+)?(" + IDENT + r")\s+(.*)$", stmt, I | S)
        if m:
            table = norm_name(m.group(1))
            for action in split_top(m.group(2)):
                ops.extend(_alter_action(table, action, line, short))
    return ops
