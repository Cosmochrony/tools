"""Regression tests for review R1 of the claim-annotation stripper.

Run from the tools directory:  python3 -m unittest discover -s tests -v
Classes named Regression* fail on commit 9dd81d6; classes named Coverage* pin behaviour that no test covered.
Standard library only; nothing contacts the network. Temporary directories are created under TMPDIR and left there.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))

import predeposit_check  # noqa: E402
import repo_metadata_sync as sync  # noqa: E402
import zenodo_publish as zp  # noqa: E402

strip = zp.strip_claim_annotations
Refused = zp.ClaimAnnotationError


def abstract_of(body: str) -> str:
    tex = zp.resolve_inputs("\\begin{abstract}\n" + body + "\n\\end{abstract}\n", Path(tempfile.gettempdir()))
    return zp.extract_abstract(tex)


def make_paper(tex: str, root: Path | None = None) -> Path:
    paper = (root or Path(tempfile.mkdtemp()).resolve()) / "paper"
    (paper / "tex").mkdir(parents=True)
    (paper / "out").mkdir()
    (paper / "out" / "Main.log").write_text("stub log without any problem\n", encoding="utf-8")
    (paper / "tex" / "Main.tex").write_text(tex, encoding="utf-8")
    (paper / "zenodo.json").write_text(
        json.dumps({"main_tex": "tex/Main.tex", "web_url": "https://example.org/p"}), encoding="utf-8")
    return paper


def document(abstract: str = "Plain.", title: str = "A Title", keywords: str = "one, two") -> str:
    return (f"\\title{{{title}}}\n\\begin{{document}}\n\\begin{{abstract}}\n{abstract}\n\\end{{abstract}}\n"
            f"\\keywords{{{keywords}}}\n\\end{{document}}\n")


MALFORMED = document("One.\n\\claimnode{a}{kind=result; uses=b.c\n\nTwo.")


class RegressionM1(unittest.TestCase):
    def test_url_percent_multi_line(self):
        self.assertEqual(
            strip("See \\url{a%20b}.\\claimnode{a}{kind=result;\n uses=secret.one,\n secret.two} end"),
            "See \\url{a%20b}. end")

    def test_href_percent_multi_line(self):
        self.assertEqual(strip("\\href{a%20b}{here}\\claimnode{a}{kind=result;\n uses=s.one} end"),
                         "\\href{a%20b}{here} end")

    def test_path_and_nolinkurl_percent_multi_line(self):
        for command in ("\\path{a%b}", "\\nolinkurl{a%b}"):
            self.assertEqual(strip(command + "\\claimnode{a}{kind=result;\n uses=s.one} end"), command + " end")

    def test_verb_percent_multi_line(self):
        self.assertEqual(strip("\\verb|%| \\claimnode{a}{kind=result;\n uses=s.one; assumes=h} end."),
                         "\\verb|%|  end.")

    def test_verb_star_and_lstinline(self):
        for command in ("\\verb*!%!", "\\lstinline|%|", "\\lstinline[language=C]{%}"):
            self.assertEqual(strip(command + "\\claimnode{a}{kind=result;\n uses=s.one} end"), command + " end")

    def test_no_field_in_the_abstract(self):
        text = abstract_of("See \\url{a%20b}.\\claimnode{a}{kind=result;\n uses=secret.one,\n secret.two} end")
        self.assertNotIn("secret", text)

    def test_commented_start_live_tail_raises(self):
        for src in ("% \\claimnode{a}{kind=result;\n uses=wp.y; limited_by=z}\n",
                    "% \\claimnode{a}%\n{kind=result; uses=wp.y}\n",
                    "% \\claimnode\n{a}{kind=result}\n",
                    "% \\claimnode{a\n}{kind=result}\n",
                    "text % \\claimnode{a}{kind=result;\n% uses=b.c;\n limited_by=z}\n",
                    "% \\claimnode{a}{statement=\\{}\n text }\n",
                    "% \\claimnode{a}{statement=\\}\n text }\n"):
            with self.subTest(src), self.assertRaisesRegex(Refused, "uncommented line"):
                strip(src)

    def test_commented_start_live_tail_raises_in_the_defensive_pass(self):
        with self.assertRaises(Refused):
            zp.assert_no_claim_annotations("% \\claimnode{a}{kind=result;\n uses=wp.y}\n")

    def test_leak_regex_covers_every_key(self):
        keys = ("domain omits uses assumes identifies normalises translates limited_by cites by reason").split()
        for key in keys:
            self.assertIsNotNone(zp.CLAIM_LEAK_RE.search(f"text {key}=wp.y text"), key)

    def test_leak_regex_spaced_edge(self):
        self.assertIsNotNone(zp.CLAIM_LEAK_RE.search("text uses = wp.abstract.gr, more"))
        self.assertIsNotNone(zp.CLAIM_LEAK_RE.search("domain = x; limitedby = z"))


class RegressionM2(unittest.TestCase):
    def test_adjacent_on_one_own_line(self):
        for sep in ("", " ", "\t "):
            src = f"One.\n  \\claimnode{{a}}{{kind=result}}{sep}\\claimretired{{c}}{{by=d}}%\nTwo."
            self.assertEqual(strip(src), "One.\nTwo.")

    def test_three_adjacent_multi_line(self):
        src = ("One.\n\\claimnode{a}{kind=result;\n  uses=b.c}\\claimnode{b}{kind=open}"
               "\\claimnode{c}{kind=open;\n  uses=b.c}\nTwo.")
        self.assertEqual(strip(src), "One.\nTwo.")

    def test_keywords_fallback_not_truncated(self):
        src = ("\\textbf{Keywords:} a, b,\n\\claimnode{x}{kind=open}\\claimnode{y}{kind=open}%\nc, d\n\n"
               "\\section{S}\n")
        self.assertEqual(zp.extract_keywords(strip(src)), ["a", "b", "c", "d"])


class RegressionMinor(unittest.TestCase):
    def refused(self, src, pattern):
        with self.assertRaisesRegex(Refused, pattern):
            strip(src)

    def test_m1_prose_in_a_one_word_field(self):
        self.refused("One \\emph{foo \\claimnode{a}{kind=x; bar} baz}. Two.", "value of kind")

    def test_m1_prose_in_an_edge_field(self):
        self.refused("{\\small One. \\claimnode{a}{kind=x; uses=y\nTwo is important.} Three.", "value of uses")

    def test_m1_unbalanced_file(self):
        self.refused("{\\small One. \\claimnode{a}{kind=x; statement=y\nTwo is important.} Three.", "unclosed brace")
        self.refused("One. \\claimnode{a}{kind=result}} Three.", "unmatched")

    def test_m1_paragraph_break_in_fields(self):
        self.refused("\\claimnode{a}{kind=x; statement=y\n\nTwo} Three.", "paragraph break in the fields")

    def test_m1_unknown_key_and_bad_sentences(self):
        self.refused("\\claimnode{a}{colour=red}", "unknown field")
        self.refused("\\claimnode{a}{prose}", "unknown field")
        self.refused("\\claimnode{a}{sentences=two}", "value of sentences")
        self.refused("\\claimnode{a b}{kind=result}", "identifier")
        self.refused("\\claimretired{a}{kind=result}", "unknown field")

    def test_empty_line_after_comment_between_arguments(self):
        # TeX: the '%' ends its line, so the empty line that follows is a \par, which becomes the argument.
        self.refused("A.\n\\claimnode{a}%\n\n{kind=result}\nB.\n", "paragraph break inside")

    def test_macro_inside_an_annotation(self):
        self.refused("\\claimnode{a}{statement=\\claimnode{b}{kind=open}}", "inside a claim annotation")

    def test_separated_arguments_parser_disagrees(self):
        self.refused("\\claimnode{a} {statement=$\\{x$}%\nB.\n", "extent differs")

    def test_m2_escaped_backslash(self):
        self.refused("line\\\\claimnode{a}{kind=result} b", "escaped backslash")
        self.assertEqual(strip("line\\\\claimnode b"), "line\\\\claimnode b")

    def test_m3_control_word_not_joined(self):
        self.assertEqual(strip("the \\alpha\\claimnode{a}{kind=result}x"), "the \\alpha{}x")
        self.assertEqual(strip("stra\\ss\\claimnode{a}{kind=open}\\claimnode{b}{kind=open} e"), "stra\\ss{} e")

    def test_m6_error_names_the_file_and_its_line(self):
        root = Path(tempfile.mkdtemp()).resolve()
        (root / "deep.tex").write_text("\n" * 9 + "\\claimnode{a}{kind=result\n", encoding="utf-8")
        with self.assertRaisesRegex(Refused, r"deep\.tex, line 10:"):
            zp.resolve_inputs("\\input{deep}\n", root)
        (root / "ok.tex").write_text("one\ntwo\nthree\n", encoding="utf-8")
        with self.assertRaisesRegex(Refused, r"Main\.tex, line 2:"):
            zp.resolve_inputs("\\input{ok}\n\\claimnode{a}{kind=result\n", root, root / "Main.tex")

    def test_m7_ordinary_prose(self):
        for prose in ("For a level statement = open we have", "kind = 1", "the domain = R", "uses = 3 steps",
                      "its reason = none"):
            self.assertIsNone(zp.CLAIM_LEAK_RE.search(prose), prose)

    def test_n2_at_sign_is_not_a_letter(self):
        self.refused("\\claimnode@x{a}{b}", "braced first argument")


class RegressionCallers(unittest.TestCase):
    """m4: refusal in every caller of the extraction functions."""

    def run_sync(self, papers, *argv):
        written, out, code = [], io.StringIO(), 0
        root = papers[0].parent
        with mock.patch.object(sync, "collect_paper_dirs", lambda: papers), \
                mock.patch.object(sync, "git_remote_repo", lambda d: d.name), \
                mock.patch.object(sync, "REPO_ROOT", root), \
                mock.patch.object(sync, "apply", lambda *a: written.append(a[:3])), \
                mock.patch.dict("os.environ", {"GH_TOKEN": "dummy"}), \
                mock.patch.object(sys, "argv", ["repo_metadata_sync.py", *argv]), contextlib.redirect_stdout(out):
            try:
                sync.main()
            except SystemExit as exc:
                code = exc.code
        return written, out.getvalue(), code

    def test_sync_writes_nothing_for_a_malformed_paper(self):
        root = Path(tempfile.mkdtemp()).resolve()
        bad, good = make_paper(MALFORMED, root), None
        good = make_paper(document(), root / "other")
        (root / "other" / "paper").rename(root / "good")
        good = root / "good"
        written, out, code = self.run_sync([bad, good])
        self.assertEqual([w[0] for w in written], ["good"])
        self.assertIn("REFUSED", out)
        self.assertEqual(code, 1)
        self.assertEqual(self.run_sync([bad, good], "--dry-run")[2], 1)

    def test_sync_refuses_a_leak(self):
        for doc in (document(keywords="one, uses=s.one"), document("limited_by=z.y"), document(title="kind=result")):
            written, out, code = self.run_sync([make_paper(doc)])
            self.assertEqual((written, code), ([], 1), out)

    def test_extraction_functions_refuse_a_leak(self):
        doc = document("uses=a.b", "kind=result", "omits=x.y")
        for extract in (zp.extract_title, zp.extract_abstract, zp.extract_keywords):
            with self.assertRaises(Refused):
                extract(doc)


class CoverageCallers(unittest.TestCase):
    def test_sync_unchanged_without_annotations(self):
        run = RegressionCallers().run_sync
        written, _, code = run([make_paper(document())])
        self.assertEqual(written, [("paper", "https://example.org/p", ["one", "two"])])
        self.assertEqual(code, 0)
        # A paper whose keywords cannot be extracted still gets its homepage, as before.
        written, out, code = run([make_paper("\\keywords{broken\n")])
        self.assertEqual((written[0][1:], code), (("https://example.org/p", []), 0))
        self.assertIn("keyword extraction failed", out)
        # No title and no abstract: the topics are still written.
        written, _, code = run([make_paper("\\keywords{one, two}\n")])
        self.assertEqual((written[0][2], code), (["one", "two"], 0))

    def publish(self, tex, *argv):
        paper = make_paper(tex)
        client = mock.Mock(side_effect=AssertionError("client constructed"))
        with mock.patch.object(zp, "REPO_ROOT", paper.parent), mock.patch.object(zp, "ZenodoClient", client), \
                mock.patch.object(sys, "argv", ["zenodo_publish.py", str(paper), *argv]), \
                mock.patch.dict("os.environ", {"ZENODO_TOKEN": "dummy"}), \
                contextlib.redirect_stdout(io.StringIO()):
            return zp.main()

    def test_publisher_stops_before_the_client(self):
        for tex in (MALFORMED, document("kind=result")):
            for argv in ((), ("--dry-run",), ("--update",), ("--skip-checks",), ("--sandbox",)):
                with self.subTest(argv=argv), self.assertRaises(Refused):
                    self.publish(tex, *argv)

    def test_publisher_dry_run_passes_a_clean_paper(self):
        self.publish(document("One.\n\\claimnode{a}{kind=result}%\nTwo."), "--dry-run")

    def check(self, tex):
        paper = make_paper(tex)
        with mock.patch.object(predeposit_check, "REPO_ROOT", paper.parent):
            return predeposit_check.check(paper)

    def test_predeposit(self):
        for tex, pattern in ((MALFORMED, "claim annotation"), (document("kind=result"), "claim-annotation text")):
            problems = [p for p in self.check(tex)["problems"] if "abstract extraction failed" in p]
            self.assertEqual(len(problems), 1)
            self.assertIn(pattern, problems[0])
        clean = self.check(document("One.\n\\claimnode{a}{kind=result}%\nTwo."))
        self.assertEqual(clean["info"]["abstract_chars"], len("One.\nTwo."))

    def test_predeposit_loads_the_publisher_next_to_it(self):
        root = Path(tempfile.mkdtemp()).resolve()
        paper = make_paper(document(), root)
        for name in ("tools", "tools-wt"):
            (root / name).mkdir()
        shutil.copy(TOOLS / "predeposit_check.py", root / "tools-wt")
        shutil.copy(TOOLS / "zenodo_publish.py", root / "tools-wt")
        (root / "tools" / "zenodo_publish.py").write_text("raise RuntimeError('decoy')\n", encoding="utf-8")
        loader = ("import importlib.util, sys; from pathlib import Path\n"
                  "s = importlib.util.spec_from_file_location('pc', sys.argv[1])\n"
                  "m = importlib.util.module_from_spec(s); s.loader.exec_module(m)\n"
                  "print(m.check(Path(sys.argv[2])))\n")
        run = subprocess.run([sys.executable, "-B", "-c", loader, str(root / "tools-wt" / "predeposit_check.py"),
                              str(paper)], capture_output=True, text=True, cwd=root)
        self.assertIn("abstract_chars", run.stdout, run.stderr)
        self.assertNotIn("decoy", run.stdout)


class CoverageStripper(unittest.TestCase):
    def test_every_definition_form(self):
        for d in ("\\gdef\\claimnode#1#2{}", "\\edef\\claimnode#1#2{}", "\\xdef\\claimnode#1#2{}",
                  "\\DeclareRobustCommand{\\claimnode}[2]{}"):
            self.assertEqual(strip(d), d)

    def test_escaped_percent_is_not_a_comment(self):
        self.assertEqual(strip("5\\% \\claimnode{a}{kind=result} x"), "5\\%  x")
        commented = "a\\\\% \\claimnode{a}{kind=result} x"
        self.assertEqual(strip(commented), commented)

    def test_commented_annotations_and_mentions(self):
        for src in ("% \\claimnode{a}{kind=result;\n%   uses=b.c}\nText.\n", "% the \\claimnode macro\n{\\em x}\n",
                    "% see \\claimnode{a.b} for why\nText.\n", "% \\claimnode{a}{kind=result}\n{\\em x}\n"):
            self.assertEqual(strip(src), src)
            self.assertEqual(zp.assert_no_claim_annotations(src), src)

    def test_crlf_between_arguments(self):
        self.assertEqual(strip("A.\r\n\\claimnode{a}\r\n{kind=result}%\r\nB.\r\n"), "A.\r\nB.\r\n")

    def test_comment_lines_between_arguments(self):
        self.assertEqual(strip("A.\n\\claimnode{a}\n% one\n% two\n {kind=result}%\nB.\n"), "A.\nB.\n")

    def test_escapes_in_the_fields(self):
        with self.assertRaisesRegex(Refused, "extent differs"):
            strip("\\claimnode{a}{kind=definition; statement=$\\{a$}%\nB $\\}$ C\n")
        self.assertEqual(strip("A.\n\\claimnode{a}{statement=5\\% of it}%\nB.\n"), "A.\nB.\n")

    def test_second_argument_must_be_braced(self):
        with self.assertRaisesRegex(Refused, "braced second argument"):
            strip("\\claimnode{a} B {c}\n")

    def test_defensive_pass_runs_in_resolve_inputs(self):
        with mock.patch.object(zp, "strip_claim_annotations", lambda tex, source="": tex):
            with self.assertRaisesRegex(Refused, "survived"):
                zp.resolve_inputs("A. \\claimnode{a}{kind=result}", Path("."))

    def test_leak_regex_first_keys(self):
        for text in ("kind=x", "asserts=x", "statement=x", "sentences=1", "summarises=a.b", "claimretired"):
            self.assertIsNotNone(zp.CLAIM_LEAK_RE.search(text), text)

    def test_vocabulary_and_omits_spaced(self):
        for text in ("asserts = derived", "omits = *[pointer]", "summarises = a.b"):
            self.assertIsNotNone(zp.CLAIM_LEAK_RE.search(text), text)

    def test_balance_ignores_verbatim_and_comments(self):
        src = "\\verb|{| % }\n\\{ \\url{a%b}\n\\claimnode{a}{kind=result}%\nB."
        self.assertEqual(strip(src), "\\verb|{| % }\n\\{ \\url{a%b}\nB.")

    def test_targets_with_reasons(self):
        src = "A.\n\\claimnode{a}{kind=summary; uses=b.c[one, two], d; omits=*[a release note]}%\nB.\n"
        self.assertEqual(strip(src), "A.\nB.\n")

    def test_own_line_annotation_before_an_inline_one(self):
        self.assertEqual(strip("A.\n\\claimnode{x}{kind=open}\n\\claimnode{y}{kind=open}B.\n"), "A.\nB.\n")

    def test_braces_only_where_needed(self):
        self.assertEqual(strip("\\alpha\\claimnode{x}{kind=open}."), "\\alpha.")

    def test_inline_run_keeps_its_blanks(self):
        self.assertEqual(strip("a\\claimnode{x}{kind=open} \\claimnode{y}{kind=open}b"), "a b")


if __name__ == "__main__":
    unittest.main()
