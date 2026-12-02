"""Regression tests for review R2 of the claim-annotation stripper.

Classes named Regression* fail on commit 2857ce5; classes named Coverage* kill mutants that survived R2.
Standard library only; nothing contacts the network.
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path[:0] = [str(TESTS.parent), str(TESTS)]

import check_wp_equivalence  # noqa: E402
import repo_metadata_sync as sync  # noqa: E402
import zenodo_publish as zp  # noqa: E402
import test_claim_strip_r1 as r1  # noqa: E402  (as a module, so that its tests are not collected twice)
from test_claim_strip_r1 import MALFORMED, Refused, document, make_paper, strip  # noqa: E402

LEAK = zp.CLAIM_LEAK_RE.search


def papers(*specs: tuple[str, str, str]) -> tuple[list[Path], dict[Path, str]]:
    """Build (directory, repository, tex) checkouts in a fresh directory."""
    root = Path(tempfile.mkdtemp()).resolve()
    dirs = [make_paper(tex, root / name) for name, _, tex in specs]
    return dirs, dict(zip(dirs, (repo for _, repo, _ in specs)))


def run_sync(dirs: list[Path], repos: dict[Path, str], *argv: str):
    written, out, code = [], io.StringIO(), 0
    with mock.patch.object(sync, "collect_paper_dirs", lambda: dirs), \
            mock.patch.object(sync, "git_remote_repo", repos.get), \
            mock.patch.object(sync, "REPO_ROOT", dirs[0].parent.parent), \
            mock.patch.object(sync, "apply", lambda *a: written.append(a[:3])), \
            mock.patch.dict("os.environ", {"GH_TOKEN": "dummy"}), \
            mock.patch.object(sys, "argv", ["repo_metadata_sync.py", *argv]), contextlib.redirect_stdout(out):
        try:
            sync.main()
        except SystemExit as exc:
            code = exc.code
    return written, out.getvalue(), code


class RegressionMissingFirstBrace(unittest.TestCase):
    def test_single_field_annotations(self):
        for macro in ("claimnode", "claimretired"):
            for field in ("uses=a.b", "statement=foo", "domain = x", "reason = x", "by=a.b"):
                src = f"\\begin{{abstract}} One. \\{macro}wp.x}}{{{field}}} Two. \\end{{abstract}}"
                with self.subTest(src), self.assertRaisesRegex(Refused, "missing brace"):
                    strip(src)

    def test_defensive_pass(self):
        with self.assertRaisesRegex(Refused, "missing brace"):
            zp.assert_no_claim_annotations("One. \\claimnodewp.x}{uses=a.b} Two.")

    def test_longer_macro_name_is_refused(self):
        with self.assertRaisesRegex(Refused, "missing brace"):
            strip("\\claimnodes{a}{b}")

    def test_commented_prefix_with_a_live_tail(self):
        with self.assertRaisesRegex(Refused, "unmatched"):
            strip("% \\claimnodewp.x}{uses=a.b;\n domain=y}\n")


class RegressionSync(unittest.TestCase):
    def test_nothing_after_an_unrelated_failure(self):
        for tex in ("\\title{A}\n\\abstract{B}\n\\keywords{one, two\n",
                    document("kind=result").replace("\\keywords{one, two}", "\\keywords{one, two"),
                    "\\keywords{one, two}\n\\abstract{B}\n", "\\title{A}\n\\keywords{one, two}\n"):
            written, out, code = run_sync(*papers(("a", "ra", tex)))
            self.assertEqual((written, code), ([], 1), out)
            self.assertIn("Refused", out)

    def test_nothing_without_a_main_tex_or_with_a_broken_config(self):
        for damage in (lambda p: (p / "tex" / "Main.tex").rename(p / "tex" / "Main.txt"),
                       lambda p: (p / "zenodo.json").write_text("{", encoding="utf-8")):
            dirs, repos = papers(("a", "ra", document()), ("b", "rb", document()))
            damage(dirs[0])
            written, out, code = run_sync(dirs, repos)
            self.assertEqual(([w[0] for w in written], code), (["rb"], 1), out)

    def test_refusal_is_per_repository_in_either_order(self):
        for order in ((MALFORMED, document()), (document(), MALFORMED)):
            dirs, repos = papers(("a", "same", order[0]), ("b", "same", order[1]), ("c", "other", document()))
            written, out, code = run_sync(dirs, repos)
            self.assertEqual(([w[0] for w in written], code), (["other"], 1), out)
            self.assertIn("NOT WRITTEN", out)
            self.assertEqual(run_sync(dirs, repos, "--dry-run")[2], 1)


class RegressionLeakRegex(unittest.TestCase):
    def test_mathematics_and_prose_pass(self):
        for text in ("on the line $ax+by=c$", "$by=c$", "with reason=1", "ax + by=c", "for this reason=x",
                     "$ax+by=const$"):
            self.assertIsNone(LEAK(text), text)


class RegressionFields(unittest.TestCase):
    def test_nested_brackets_in_reasons(self):
        for value in ("uses=b.c[see [x] y]", "uses=b.c[cf. \\cite[Th.~2]{Z}], d", "omits=*[a [b, c] d], e.f[g]"):
            self.assertEqual(strip(f"A.\n\\claimnode{{a}}{{kind=result; {value}}}%\nB.\n"), "A.\nB.\n")


class RegressionNits(unittest.TestCase):
    def test_predeposit_checks_title_and_keywords(self):
        for tex, field in ((document(title="kind=result"), "title"), (document(keywords="uses=s.one"), "keywords")):
            problems = r1.CoverageCallers().check(tex)["problems"]
            self.assertTrue(any(f"extracted {field}" in p for p in problems), problems)

    def test_equivalence_script_names_the_file(self):
        with self.assertRaisesRegex(Refused, r"Main\.tex, line 5:"):
            check_wp_equivalence.extract_fields(zp, make_paper(MALFORMED))


class CoverageLeakRegex(unittest.TestCase):
    def test_real_retired_fields(self):
        for text in ("by=wp.new", "by = wp.new", "One. by=newid Two", "reason=merged", "x; reason=wp.y",
                     "by=n; reason=split", "domain = R; reason = none", "limitedby=z"):
            self.assertIsNotNone(LEAK(text), text)


class CoverageStripper(unittest.TestCase):
    def unchanged(self, src):
        self.assertEqual(strip(src), src)

    def refused(self, src, pattern):
        with self.assertRaisesRegex(Refused, pattern):
            strip(src)

    def test_trailing_semicolon_and_empty_fields(self):
        for fields in ("kind=result;", "", " ", "kind=result; ;"):
            src = f"A.\n\\claimnode{{a}}{{{fields}}}%\nB.\n"
            if fields.endswith("; ;"):
                self.refused(src, "value of kind")
            else:
                self.assertEqual(strip(src), "A.\nB.\n")

    def test_three_backslashes(self):
        self.assertEqual(strip("a\\\\\\claimnode{a}{kind=result} b"), "a\\\\ b")

    def test_retired_by_and_omits_are_targets(self):
        self.assertEqual(strip("A.\n\\claimretired{a}{by=b.c; reason=merged with it}%\nB.\n"), "A.\nB.\n")
        self.refused("\\claimretired{a}{by=b and prose}", "value of by")
        self.refused("\\claimnode{a}{omits=b and prose}", "value of omits")

    def test_unclosed_verbatim_is_not_verbatim(self):
        self.unchanged("\\verb|a % \\claimnode{a}{kind=result}\nb")
        self.unchanged("\\verb|a % \\claimnode{a}{kind=result}\nb| c")
        self.unchanged("\\url{a % \\claimnode{a}{kind=result}\nb} c")

    def test_balance_checked_whatever_follows_the_comment(self):
        self.refused("% \\claimnodewp.x}{uses=a.b;\n domain=y}\n\\providecommand{\\claimnode}[2]{}\n", "unmatched")

    def test_commented_block_extent(self):
        self.refused("% \\claimnode{a\\}b} {kind=x;\n uses=y}\n", "uncommented line")
        self.unchanged("% \\claimnode{a}{x % }\nplain\n")
        self.unchanged("% \\claimnode{a}{kind=result;\n   % uses=b.c}\nplain\n")

    def test_no_braces_after_a_line_break(self):
        self.assertEqual(strip("a\\\\alpha\\claimnode{a}{kind=open}x"), "a\\\\alphax")

    def test_split_top_at_depth_zero_only(self):
        self.refused("\\claimnode{a}{uses=b[c, d}", "value of uses")

    def test_callers_name_the_main_file(self):
        with self.assertRaisesRegex(Refused, r"Main\.tex, line 5:"):
            r1.CoverageCallers().publish(MALFORMED, "--dry-run")
        problems = r1.CoverageCallers().check(MALFORMED)["problems"]
        self.assertTrue(any("Main.tex, line 5:" in p for p in problems), problems)
        self.assertIn("Main.tex, line 5:", run_sync(*papers(("a", "ra", MALFORMED)))[1])

    def test_predeposit_without_title_still_checks_the_abstract(self):
        result = r1.CoverageCallers().check("\\abstract{Plain.}\n")
        self.assertEqual(result["info"]["abstract_chars"], len("Plain."))


if __name__ == "__main__":
    unittest.main()
