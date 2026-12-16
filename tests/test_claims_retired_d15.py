"""D15 regressions for retirement metadata and unchanged live-node contracts.

Run with ``python3 -B -m unittest discover -s tests -p test_claims_retired_d15.py``.
Fixtures use unique scratch directories and are intentionally retained for inspection.
"""

import importlib.util
from pathlib import Path
import tempfile
import unittest


TOOL_PATH = Path(__file__).resolve().parents[1] / "claims" / "claims.py"
SPEC = importlib.util.spec_from_file_location("claims_retired_d15", TOOL_PATH)
claims = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(claims)


class ScanFixture:
    def scan(self, text, file_type):
        scratch = Path(tempfile.mkdtemp(prefix="claims-retired-d15-")).resolve()
        source = scratch / ("source." + file_type)
        source.write_text(text, encoding="utf-8")
        nodes, retired, problems = {}, {}, []
        claims.scan_file(source, source.name, file_type, nodes, retired, problems)
        self.assertEqual(problems, [])
        return nodes, retired


class RetirementScanTests(ScanFixture, unittest.TestCase):
    def test_tex_separates_replacement_and_reason(self):
        nodes, retired = self.scan(
            "\\claimretired{old.id}{by=new.id; reason=split into two statements}%\n",
            "tex",
        )
        self.assertEqual(nodes, {})
        self.assertEqual(retired["old.id"], {
            "by": "new.id", "reason": "split into two statements", "location": "source.tex:1",
        })

    def test_reason_first_and_multiline_spacing(self):
        for file_type in ("tex", "md", "html"):
            with self.subTest(file_type=file_type):
                fields = "reason = scope corrected; retained history;\n by = new.id"
                text = ("\\claimretired{old.id}{" + fields + "}%\n" if file_type == "tex"
                        else "<!-- claimretired old.id | " + fields + " -->\n")
                _, retired = self.scan(text, file_type)
                self.assertEqual(retired["old.id"]["by"], "new.id")
                self.assertEqual(retired["old.id"]["reason"], "scope corrected; retained history")

    def test_markdown_and_html_separate_retirement_fields(self):
        for file_type in ("md", "html"):
            with self.subTest(file_type=file_type):
                _, retired = self.scan(
                    "<!-- claimretired old.id | by=new.id; reason=replaced; old evidence remains -->\n",
                    file_type,
                )
                self.assertEqual(retired["old.id"]["by"], "new.id")
                self.assertEqual(retired["old.id"]["reason"], "replaced; old evidence remains")

    def test_retirement_reason_keeps_node_key_text(self):
        _, retired = self.scan(
            "\\claimretired{old.id}{by=new.id; reason=old annotation; statement=quoted; uses=x.y}%\n",
            "tex",
        )
        self.assertEqual(retired["old.id"]["reason"], "old annotation; statement=quoted; uses=x.y")

    def test_no_replacement_is_distinct_from_no_reason(self):
        _, reason_only = self.scan("\\claimretired{old.id}{reason=withdrawn without replacement}%\n", "tex")
        _, by_only = self.scan("<!-- claimretired old.id | by=new.id -->\n", "md")
        self.assertEqual(reason_only["old.id"]["by"], "")
        self.assertEqual(reason_only["old.id"]["reason"], "withdrawn without replacement")
        self.assertEqual(by_only["old.id"]["by"], "new.id")
        self.assertEqual(by_only["old.id"]["reason"], "")

    def test_retired_consumer_error_reports_reason_and_replacement(self):
        nodes, retired = self.scan(
            "\\claimretired{old.id}{by=new.id; reason=split for scope}%\n"
            "\\claimnode{consumer}{kind=result; asserts=conditional; statement=The result; uses=old.id}%\n"
            "The result follows conditionally.\n",
            "tex",
        )
        problems = []
        claims.check(nodes, retired, problems)
        errors = [problem for problem in problems if problem[1] == "retired-target"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0][3], "uses old.id, retired (split for scope); replaced by new.id")


class LiveNodePreservationTests(ScanFixture, unittest.TestCase):
    def test_live_node_prose_with_retirement_keys_is_not_split(self):
        fields = "kind=result; asserts=conditional; statement=Text; reason=quoted; by=author; uses=input.id"
        parsed = claims.parse_fields(fields)
        self.assertEqual(parsed["statement"], ["Text; reason=quoted; by=author"])
        self.assertEqual(parsed["uses"], ["input.id"])
        self.assertNotIn("by", parsed)
        self.assertNotIn("reason", parsed)

    def test_scanned_node_contracts_preserve_retirement_key_prose(self):
        fields = "kind=result; asserts=conditional; statement=Text; reason=quoted; by=author; uses=input.id"
        for file_type in ("tex", "md", "html"):
            with self.subTest(file_type=file_type):
                annotation = ("\\claimnode{node.id}{" + fields + "}%\n" if file_type == "tex"
                              else "<!-- claimnode node.id | " + fields + " -->\n")
                nodes, retired = self.scan(annotation + "A conditional result.\n", file_type)
                self.assertEqual(retired, {})
                node = nodes["node.id"]
                self.assertEqual(node["statement"], "Text; reason=quoted; by=author")
                self.assertEqual(node["edges"], [{"type": "uses", "target": "input.id", "object": ""}])
                expected = claims.make_node("node.id", claims.parse_fields(fields), node["text"],
                                            node["location"], "annotation")
                self.assertEqual(node["fp"], expected["fp"])


if __name__ == "__main__":
    unittest.main()
