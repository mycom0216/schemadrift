import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from schemadrift.cli import main  # noqa: E402
from schemadrift.parser import parse_sql, split_statements  # noqa: E402
from schemadrift.report import check_text  # noqa: E402
from schemadrift.rules import classify_change  # noqa: E402

BASE = (ROOT / "samples" / "01_create_schema.sql").read_text(encoding="utf-8")


def rules(sql, **kw):
    return [f.rule for f in check_text(sql, **kw).findings]


class ParserTests(unittest.TestCase):
    def test_comments_and_line_numbers(self):
        s = split_statements("-- a;b\nSELECT 1;\n/* x;\n y */\nDROP TABLE t;")
        self.assertEqual([(1 + 1, "SELECT 1"), (5, "DROP TABLE t")], s)

    def test_semicolon_in_string(self):
        self.assertEqual(1, len(split_statements("ALTER TABLE t ADD c text DEFAULT 'a;b';")))

    def test_multi_action_alter(self):
        ops = parse_sql("ALTER TABLE t DROP COLUMN a, ADD COLUMN b int;")
        self.assertEqual(["drop_column", "add_column"], [o.kind for o in ops])

    def test_create_table_columns(self):
        op = parse_sql("CREATE TABLE t (id int PRIMARY KEY, n numeric(10,2) NOT NULL, FOREIGN KEY (n) REFERENCES x(id));")[0]
        self.assertEqual({"id", "n"}, set(op.attrs["columns"]))
        self.assertEqual(["n"], op.attrs["fks"])


class RuleTests(unittest.TestCase):
    def test_safe_baseline_has_no_findings(self):
        self.assertEqual([], rules(BASE))

    def test_drop_column_and_table(self):
        self.assertEqual(["SD002", "SD001"], rules("ALTER TABLE a DROP COLUMN x; DROP TABLE b;"))

    def test_not_null_without_default(self):
        self.assertIn("SD003", rules("ALTER TABLE a ADD COLUMN x int NOT NULL;"))
        self.assertNotIn("SD003", rules("ALTER TABLE a ADD COLUMN x int NOT NULL DEFAULT 0;"))
        self.assertNotIn("SD003", rules("ALTER TABLE a ADD COLUMN x int;"))

    def test_not_null_on_new_table_is_ok(self):
        self.assertNotIn("SD003", rules("CREATE TABLE a (id int); ALTER TABLE a ADD COLUMN x int NOT NULL;"))

    # 새 타입만 봐서는 좁아졌는지 알 수 없다. 기존 스키마가 있을 때만 방향을 판정하는 검증이다.
    def test_type_narrowing_needs_baseline(self):
        sql = "ALTER TABLE orders ALTER COLUMN memo TYPE VARCHAR(100);"
        high = [f for f in check_text(sql, baseline_text=BASE).findings if f.rule == "SD004"]
        self.assertEqual("HIGH", high[0].severity)
        unknown = [f for f in check_text(sql).findings if f.rule == "SD004"]
        self.assertEqual("MEDIUM", unknown[0].severity)

    def test_type_widening_is_ok(self):
        self.assertNotIn("SD004", rules("ALTER TABLE orders ALTER COLUMN memo TYPE TEXT;", baseline_text=BASE))
        self.assertNotIn("SD004", rules("ALTER TABLE orders ALTER COLUMN amount TYPE BIGINT;", baseline_text=BASE))

    def test_classify_change(self):
        v = lambda p: {"name": "varchar", "p": p, "s": None}
        self.assertEqual("narrow", classify_change(v(50), v(10)))
        self.assertEqual("widen", classify_change(v(10), v(50)))
        self.assertEqual("incompatible", classify_change(v(10), {"name": "integer", "p": None, "s": None}))

    def test_large_table_rules(self):
        r = rules("CREATE INDEX i ON orders (a);", large_tables=["orders"], baseline_text=BASE)
        self.assertEqual(["SD005"], r)
        ok = rules("CREATE INDEX CONCURRENTLY i ON orders (a);", large_tables=["orders"], baseline_text=BASE)
        self.assertEqual([], ok)
        self.assertEqual([], rules("CREATE INDEX i ON orders (a);", baseline_text=BASE))

    # 마이그레이션의 각 명령을 독립 검사하면 뒤에서 추가한 인덱스를 놓친다. 여러 문장이 만든 결과 상태를 대조한다.
    def test_fk_index_missing_and_later_fixed(self):
        self.assertIn("SD006", rules("CREATE TABLE c (id int, oid int REFERENCES o(id));"))
        fixed = "CREATE TABLE c (id int, oid int REFERENCES o(id)); CREATE INDEX i ON c (oid);"
        self.assertNotIn("SD006", rules(fixed))

    def test_rename_and_set_not_null_and_drop_index(self):
        r = rules("ALTER TABLE a RENAME COLUMN x TO y; ALTER TABLE a ALTER COLUMN y SET NOT NULL; DROP INDEX i;")
        self.assertEqual({"SD007", "SD008", "SD009"}, set(r))

    def test_samples_end_to_end(self):
        s2 = (ROOT / "samples" / "02_risky_alter.sql").read_text(encoding="utf-8")
        got = set(rules(s2, large_tables=["orders"], baseline_text=BASE))
        self.assertEqual({"SD001", "SD003", "SD004", "SD005", "SD008"}, got)
        s3 = (ROOT / "samples" / "03_fk_and_rename.sql").read_text(encoding="utf-8")
        got3 = set(rules(s3, baseline_text=BASE))
        self.assertEqual({"SD002", "SD006", "SD007", "SD009"}, got3)


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(list(args))
        return code, buf.getvalue()

    def test_exit_codes_and_json(self):
        s2 = str(ROOT / "samples" / "02_risky_alter.sql")
        base = str(ROOT / "samples" / "01_create_schema.sql")
        code, out = self.run_cli("check", s2, "--baseline", base, "--large", "orders", "--format", "json")
        self.assertEqual(1, code)
        self.assertEqual("HIGH", json.loads(out)["max_severity"])
        code, _ = self.run_cli("check", s2, "--fail-on", "critical")
        self.assertEqual(0, code)
        code, out = self.run_cli("check", base)
        self.assertEqual(0, code)
        self.assertIn("위험 요소 없음", out)

    def test_missing_file(self):
        self.assertEqual(2, self.run_cli("check", "nope.sql")[0])

    def test_markdown_from_temp_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m.sql"
            p.write_text("DROP TABLE x;", encoding="utf-8")
            code, out = self.run_cli("check", str(p))
            self.assertEqual(1, code)
            self.assertIn("SD002", out)


if __name__ == "__main__":
    unittest.main()
