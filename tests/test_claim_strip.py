"""Tests for the claim-annotation stripper of zenodo_publish.py.

Run from the tools directory:  python3 -m unittest discover -s tests -v
No dependency beyond the standard library; nothing here contacts Zenodo.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zenodo_publish import (  # noqa: E402
    CLAIM_LEAK_RE,
    ClaimAnnotationError,
    assert_no_claim_annotations,
    clean_for_html,
    extract_abstract,
    extract_keywords,
    extract_title,
    resolve_inputs,
    strip_claim_annotations,
)

PLAIN = "First sentence.\nSecond sentence.\n"


class WholeLineAnnotations(unittest.TestCase):
    def test_flat_single_line(self):
        src = "First sentence.\n  \\claimnode{a.b}{kind=summary; asserts=conditional}%\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_single_line_without_percent(self):
        src = "First sentence.\n\\claimnode{a.b}{kind=summary}\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_multi_line(self):
        src = ("First sentence.\n"
               "  \\claimnode{wp.abstract.gr}{kind=summary; asserts=conditional; statement=GR only:\n"
               "    Einstein sector; summarises=wp.grav.einstein-sector,\n"
               "    wp.grav.lorentzian-open}%\n"
               "Second sentence.\n")
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_nested_braces_in_second_argument(self):
        src = ("First sentence.\n"
               "\\claimnode{x}{kind=result; statement=$\\mathcal{O}(k^{4})$ and \\emph{y}; asserts=derived}%\n"
               "Second sentence.\n")
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_escaped_braces_balanced(self):
        src = "First sentence.\n\\claimnode{x}{statement=the set $\\{a\\}$; kind=definition}%\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_whitespace_between_arguments(self):
        src = "First sentence.\n\\claimnode{x} \t{kind=summary}%\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_newline_between_arguments(self):
        src = "First sentence.\n\\claimnode{x}\n   {kind=summary}%\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_percent_newline_between_arguments(self):
        src = "First sentence.\n\\claimnode{x}%\n  {kind=summary; asserts=open}%\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_claimretired(self):
        src = "First sentence.\n\\claimretired{old.id}{by=new.id; reason=merged}%\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_several_annotations(self):
        src = ("\\claimnode{a}{kind=summary}%\nFirst sentence.\n"
               "\\claimnode{b}{kind=result}%\n\\claimretired{c}{by=b}%\nSecond sentence.\n")
        self.assertEqual(strip_claim_annotations(src), PLAIN)

    def test_last_line_without_newline(self):
        self.assertEqual(strip_claim_annotations(PLAIN + "\\claimnode{a}{kind=summary}%"), PLAIN)


class InlineAnnotations(unittest.TestCase):
    def test_inline_mid_line(self):
        src = "First \\claimnode{a}{kind=summary} sentence.\n"
        self.assertEqual(strip_claim_annotations(src), "First  sentence.\n")

    def test_inline_end_of_line_percent(self):
        src = "First sentence.\\claimnode{a}{kind=summary}%\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), "First sentence.\nSecond sentence.\n")

    def test_inline_percent_followed_by_comment_keeps_comment(self):
        src = "First sentence.\\claimnode{a}{kind=summary}% a remark\n"
        self.assertEqual(strip_claim_annotations(src), "First sentence.% a remark\n")

    def test_whole_line_with_trailing_comment_text_is_inline(self):
        src = "  \\claimnode{a}{kind=summary}% a remark\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), "  % a remark\nSecond sentence.\n")


class LeftUntouched(unittest.TestCase):
    def test_providecommand_definitions(self):
        src = ("% Claim-registry annotations: typeset nothing.\n"
               "\\providecommand{\\claimnode}[2]{}\n"
               "\\providecommand{\\claimretired}[2]{}\n"
               "\\newcommand*\\claimnode[2]{}\n"
               "\\renewcommand{\\claimretired}[2]{}\n"
               "\\def\\claimnode#1#2{}\n"
               "\\let\\claimretired\\relax\n")
        self.assertEqual(strip_claim_annotations(src), src)
        self.assertEqual(assert_no_claim_annotations(src), src)

    def test_commented_out_annotation(self):
        src = "First sentence.\n% \\claimnode{a}{kind=summary}\nSecond sentence.\n"
        self.assertEqual(strip_claim_annotations(src), src)

    def test_other_macro_with_longer_name(self):
        src = "\\claimnodes{a}{b} \\claimnodeX\n"
        self.assertEqual(strip_claim_annotations(src), src)

    def test_no_annotation(self):
        self.assertEqual(strip_claim_annotations(PLAIN), PLAIN)


class FailsLoudly(unittest.TestCase):
    def assertRefused(self, src):
        with self.assertRaises(ClaimAnnotationError):
            strip_claim_annotations(src)

    def test_unterminated_second_argument(self):
        self.assertRefused("A.\n\\claimnode{a}{kind=summary; statement=open\n\nB.\n\\end{document}\n")

    def test_unbalanced_nested_brace(self):
        self.assertRefused("A.\n\\claimnode{a}{statement=\\emph{x; kind=summary}%\nB.\n")

    def test_unterminated_first_argument(self):
        self.assertRefused("A.\n\\claimnode{a\nB.\n")

    def test_missing_second_argument(self):
        self.assertRefused("A.\n\\claimnode{a} B.\n")

    def test_missing_arguments(self):
        self.assertRefused("A.\n\\claimnode B.\n")

    def test_paragraph_break_between_arguments(self):
        self.assertRefused("A.\n\\claimnode{a}\n\n{kind=summary}\nB.\n")

    def test_lone_escaped_brace_parser_disagrees(self):
        # TeX ignores \{ but claims.read_braced counts it: the two would read different extents.
        self.assertRefused("A.\n\\claimnode{a}{statement=the set $\\{a$; kind=definition}%\nB.\n")

    def test_brace_in_comment_parser_disagrees(self):
        self.assertRefused("A.\n\\claimnode{a}{kind=summary % }\n}%\nB.\n")

    def test_defensive_check(self):
        with self.assertRaises(ClaimAnnotationError):
            assert_no_claim_annotations("A. \\claimnode{a}{kind=summary} B.")


DOC_PLAIN = r"""\documentclass{article}
\providecommand{\claimnode}[2]{}
\providecommand{\claimretired}[2]{}
\begin{document}
\title{Spectral Gravity from a Relational Substrate}
\abstract{%
  The framework recovers the Einstein sector at leading order.
  For general relativity this emergence is established only conditionally.
  Its Lorentzian continuation is open.
}
\keywords{spectral geometry, emergent gravity, relational substrate}
\end{document}
"""

DOC_ANNOTATED = r"""\documentclass{article}
\providecommand{\claimnode}[2]{}
\providecommand{\claimretired}[2]{}
\begin{document}
\title{Spectral Gravity from a Relational Substrate\claimnode{t}{kind=summary; statement=title}}
\abstract{%
  The framework recovers the Einstein sector at leading order.
  \claimnode{wp.abstract.gr}{kind=summary; asserts=conditional; sentences=1; statement=GR emergence only
    conditional: Einstein sector at $\mathcal{O}(k^{2})$, \emph{matched}; summarises=wp.grav.einstein-sector,
    wp.grav.lorentzian-open; assumes=ext.h.matching}%
  For general relativity this emergence is established only conditionally.
  \claimretired{wp.old}%
    {by=wp.abstract.gr; reason=split}%
  Its Lorentzian continuation is open.
}
\keywords{spectral geometry, \claimnode{k}{kind=summary}emergent gravity, relational substrate}
\end{document}
"""


def _extract(src: str) -> tuple[str, str, list[str]]:
    with tempfile.TemporaryDirectory() as d:
        tex = resolve_inputs(src, Path(d))
    return extract_title(tex), extract_abstract(tex), extract_keywords(tex)


class ZenodoFields(unittest.TestCase):
    def test_fields_equal_unannotated(self):
        self.assertEqual(_extract(DOC_ANNOTATED), _extract(DOC_PLAIN))

    def test_no_leak_markers(self):
        title, abstract, keywords = _extract(DOC_ANNOTATED)
        for value in (title, abstract, "; ".join(keywords)):
            self.assertIsNone(CLAIM_LEAK_RE.search(value), value)

    def test_abstract_bytes_equal(self):
        # The pilot regex left "\n \n" where the unannotated source gives "\n".
        self.assertNotIn("\n \n", _extract(DOC_ANNOTATED)[1])
        self.assertEqual(_extract(DOC_ANNOTATED)[1], _extract(DOC_PLAIN)[1])

    def test_annotation_through_input(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "abstract.tex").write_text(
                "\\abstract{%\n  One.\n  \\claimnode{a}{kind=summary; statement=$\\{x\\}$}%\n  Two.\n}\n",
                encoding="utf-8")
            tex = resolve_inputs("\\begin{document}\n\\input{abstract}\n\\end{document}\n", Path(d))
        self.assertEqual(extract_abstract(tex), clean_for_html("\n  One.\n  Two.\n"))

    def test_leak_marker_regex(self):
        for leaked in ("claimnode", "kind=summary", "asserts = derived", "statement=x"):
            self.assertIsNotNone(CLAIM_LEAK_RE.search(leaked), leaked)
        self.assertIsNone(CLAIM_LEAK_RE.search("a kind of statement about the kindred assertion"))


if __name__ == "__main__":
    unittest.main()
