"""D15 regressions for standalone abstract and keyword metadata. No network or paper edits."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import zenodo_publish as zp  # noqa: E402


class KeywordBoundaries(unittest.TestCase):
    def test_mathematical_comma_in_command(self):
        source = r"\keywords{Finite groups, $\mathrm{PSL}(2,7)$, $\mathrm{SU}(3)$}"
        self.assertEqual(zp.extract_keywords(source),
                         ["Finite groups", r"$\mathrm{PSL}(2,7)$", r"$\mathrm{SU}(3)$"])

    def test_semicolon_inside_math_does_not_choose_separator(self):
        self.assertEqual(zp.extract_keywords(r"\keywords{graphs, $f(a;b)$, groups}"),
                         ["graphs", "$f(a;b)$", "groups"])

    def test_display_and_parenthesised_math(self):
        for math in (r"\(f(a,b)\)", r"\[f(a,b)\]", "$$f(a,b)$$"):
            with self.subTest(math=math):
                self.assertEqual(zp.extract_keywords("\\keywords{first, " + math + ", last}"),
                                 ["first", math, "last"])

    def test_plain_parenthesised_and_braced_commas(self):
        self.assertEqual(zp.extract_keywords(r"\keywords{groups (finite, compact), {A, B}, final}"),
                         ["groups (finite, compact)", "A, B", "final"])

    def test_semicolon_list_keeps_comma_phrase(self):
        self.assertEqual(zp.extract_keywords(r"\keywords{graphs, finite groups; geometry}"),
                         ["graphs, finite groups", "geometry"])

    def test_keywords_environment(self):
        self.assertEqual(zp.extract_keywords(
            r"\begin{keywords}graphs; $f(a,b)$; geometry\end{keywords}"),
            ["graphs", "$f(a,b)$", "geometry"])

    def test_heading_math_at_start_of_line(self):
        self.assertEqual(zp.extract_keywords(
            "\\paragraph{Keywords.}\nfirst;\n\\(f(a,b)\\); last\n\n\\section{Start}"),
            ["first", r"\(f(a,b)\)", "last"])

    def test_no_section_or_abstract_end_leaks(self):
        self.assertEqual(zp.extract_keywords(
            "\\begin{abstract}Text.\n\\textbf{Keywords:} graphs, groups\n\\end{abstract}\n"
            "\\section{Introduction}Other text."), ["graphs", "groups"])

    def test_original_command_punctuation_is_unchanged(self):
        self.assertEqual(zp.extract_keywords(r"\keywords{one, two.}"), ["one", "two."])
        self.assertEqual(zp.extract_keywords(r"\paragraph{Keywords.} one, two."), ["one", "two"])

    def test_commented_separator_is_not_a_separator(self):
        self.assertEqual(zp.extract_keywords("\\keywords{graphs, % ignored; punctuation\ngroups}"),
                         ["graphs", "groups"])

    def test_commented_list_is_not_selected(self):
        self.assertEqual(zp.extract_keywords("% \\keywords{old, ignored}\n\\keywords{new, valid}"),
                         ["new", "valid"])

    def test_ambiguous_math_is_refused(self):
        for source in (r"\keywords{first, $f(a,b), last}", r"\keywords{first, \(f(a,b), last}"):
            with self.subTest(source=source), self.assertRaises(zp.MetadataExtractionError):
                zp.extract_keywords(source)


class AbstractKeywordSeparation(unittest.TestCase):
    def test_historical_sa_form(self):
        source = r"""\begin{abstract}
The scoped Cayley spectrum has levels $28,42,48$.
\medskip
\noindent\textbf{Keywords:} Spectral graph theory, Cayley graphs, Representation theory,
Laplacian spectrum, Dirac--Born--Infeld dynamics, Non-abelian symmetry, Bounded-flux dynamics,
$\mathrm{SU}(3)$, $\mathrm{PSL}(2,7)$, $\Sigma(168)$, finite subgroups
% <<< End input: abstract.tex
\end{abstract}
"""
        self.assertEqual(zp.extract_abstract(source), "The scoped Cayley spectrum has levels $28,42,48$.")
        keywords = zp.extract_keywords(source)
        self.assertEqual(len(keywords), 11)
        self.assertIn(r"$\mathrm{PSL}(2,7)$", keywords)
        self.assertFalse(any("abstract" in word for word in keywords))

    def test_historical_sprel_form_keeps_prose_only(self):
        source = r"""\begin{abstract}
The counting function is studied on an explicit family.
\medskip
\noindent\textbf{Keywords:}
Spectral graph theory; Ramanujan graphs; Expander graphs; Cheeger inequality;
Kesten--McKay distribution; Graph Laplacian spectrum; Emergent mass hierarchy;
Projective cascade; Cosmological expansion
\end{abstract}
"""
        self.assertEqual(zp.extract_abstract(source), "The counting function is studied on an explicit family.")
        self.assertEqual(len(zp.extract_keywords(source)), 9)

    def test_inline_command_keeps_following_abstract_prose(self):
        source = r"\abstract{Before. \keywords{graphs, groups} After.}"
        self.assertEqual(zp.extract_abstract(source), "Before. After.")

    def test_environment_keeps_following_abstract_prose(self):
        source = r"\begin{abstract}Before. \begin{keywords}graphs; groups\end{keywords} After.\end{abstract}"
        self.assertEqual(zp.extract_abstract(source), "Before. After.")

    def test_external_keywords_do_not_change_clean_abstract(self):
        source = r"\begin{abstract}Plain $f(a,b)$ and \emph{precise} prose.\end{abstract}\keywords{graphs}"
        self.assertEqual(zp.extract_abstract(source), zp.clean_for_html(r"Plain $f(a,b)$ and \emph{precise} prose."))


class StandaloneReferenceGuard(unittest.TestCase):
    def test_citation_and_cross_reference_forms_are_refused(self):
        for command in (r"\cite{Key}", r"\citep[Theorem 2]{Key}", r"\textcite{Key}",
                        r"\ref{sec:x}", r"\ref*{sec:x}", r"\eqref{eq:x}", r"\autoref{sec:x}",
                        r"\Cref{sec:x}", r"\pageref{sec:x}", r"\citeauthor{Key}"):
            with self.subTest(command=command), self.assertRaisesRegex(
                    zp.MetadataExtractionError, "Unresolved LaTeX reference"):
                zp.extract_abstract("\\begin{abstract}See " + command + ".\\end{abstract}")

    def test_reference_inside_math_is_also_refused(self):
        with self.assertRaises(zp.MetadataExtractionError):
            zp.extract_abstract(r"\abstract{The value is $\eqref{eq:x}$.}")

    def test_comment_reference_is_not_a_live_reference(self):
        self.assertEqual(zp.extract_abstract("\\abstract{Plain. % \\cite{Ignored}\nMore.}"), "Plain. \nMore.")

    def test_reference_string_in_url_does_not_trigger_guard(self):
        text = r"See \url{https://example.org/ref} and 5\% of the sample."
        self.assertEqual(zp.extract_abstract("\\abstract{" + text + "}"), zp.clean_for_html(text))

    def test_literal_linebreak_is_not_a_reference(self):
        text = r"First.\\ref is ordinary text after a line break."
        self.assertEqual(zp.extract_abstract("\\abstract{" + text + "}"), zp.clean_for_html(text))

    def test_unresolved_keyword_reference_is_refused(self):
        with self.assertRaises(zp.MetadataExtractionError):
            zp.extract_keywords(r"\keywords{graphs, \ref{sec:x}}")


if __name__ == "__main__":
    unittest.main()
