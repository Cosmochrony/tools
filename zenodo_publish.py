#!/usr/bin/env python3
"""zenodo_publish.py — Automated Zenodo publication for Cosmochrony papers.

Usage:
    ZENODO_TOKEN=xxx python tools/zenodo_publish.py bell-paper/ [--sandbox] [--dry-run]

Config file required at paper_dir/zenodo.json:
    {
        "bib_key":   "Beau2026b",                            <- BibTeX key in cosmochrony-bibliography.bib
        "web_url":   "https://cosmochrony.org/science/bell/", <- associated web page
        "main_tex":  "tex/Bell.tex",                          <- optional, auto-detected otherwise
        "code_url":  "https://github.com/Cosmochrony/bell-paper/tree/main/code",
                                                              <- optional; only needed when the paper has a
                                                                 code/ directory and its git remote is not the
                                                                 GitHub repo hosting it
        "zenodo_id": null,                                    <- filled automatically after first pub
        "doi":       null                                     <- filled automatically
    }

Note: ORCID works are created automatically by Zenodo when your ORCID account is linked
at zenodo.org → Settings → Connected accounts.

Requirements: pip install requests
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

# The Cosmochrony repository root (this script lives in <root>/tools/). Used as the
# stable anchor for the central pdfs/ archive and the DOI cascade, so both work
# regardless of how deeply a paper directory is nested under the root.
REPO_ROOT = Path(__file__).resolve().parent.parent

# requests is imported lazily in ZenodoClient so --dry-run works without it
requests = None

# ── Author / publisher constants ───────────────────────────────────────────────

CREATOR = {
    "name": "Beau, Jérôme",
    "orcid": "0009-0001-7697-7868",
    "affiliation": "Independent Researcher",
}
LICENSE_ID = "cc-by-4.0"
LANGUAGE = "eng"
UPLOAD_TYPE = "publication"
PUBLICATION_TYPE = "preprint"

ZENODO_URL = "https://zenodo.org/api"
SANDBOX_URL = "https://sandbox.zenodo.org/api"


# ── LaTeX parsing ──────────────────────────────────────────────────────────────

def extract_braced_at(text: str, pos: int) -> tuple[str, int]:
    """Return (content, end) of '{...}' starting search at pos, skipping whitespace."""
    while pos < len(text) and text[pos] in " \t\n\r":
        pos += 1
    if pos >= len(text) or text[pos] != "{":
        raise ValueError(f"Expected '{{' at pos {pos}, got {text[pos:pos+10]!r}")
    depth = 0
    i = pos
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[pos + 1 : i], i + 1
        i += 1
    raise ValueError("Unmatched brace")


def protect_math(text: str) -> tuple[str, list[str]]:
    """Replace math environments with placeholders to preserve them during cleaning."""
    stash: list[str] = []

    def _save(m):
        idx = len(stash)
        stash.append(m.group(0))
        return f"\x00M{idx}\x00"

    text = re.sub(r"\\\[.*?\\\]", _save, text, flags=re.DOTALL)
    text = re.sub(r"\$\$.*?\$\$", _save, text, flags=re.DOTALL)
    text = re.sub(r"\\\(.*?\\\)", _save, text, flags=re.DOTALL)
    text = re.sub(r"(?<!\$)\$(?!\$)[^$]+\$", _save, text)
    return text, stash


def restore_math(text: str, stash: list[str]) -> str:
    for i, ph in enumerate(stash):
        text = text.replace(f"\x00M{i}\x00", ph)
    return text


def _replace_cmd_html(text: str, cmd: str, tag: str) -> str:
    """Replace \\cmd{...} with <tag>...</tag>, handling nested braces."""
    result: list[str] = []
    pattern = re.compile(r"\\" + re.escape(cmd) + r"\b\s*")
    pos = 0
    for m in pattern.finditer(text):
        result.append(text[pos : m.start()])
        try:
            content, end = extract_braced_at(text, m.end())
            result.append(f"<{tag}>{content}</{tag}>")
            pos = end
        except ValueError:
            result.append(m.group())
            pos = m.end()
    result.append(text[pos:])
    return "".join(result)


def _strip_texorpdfstring(text: str) -> str:
    """\\texorpdfstring{latex}{plain} -> plain.

    Uses extract_braced_at (depth-counting) rather than a `[^}]*` regex: the
    latex argument routinely contains its own brace pairs once expand_macros
    has run, since that function wraps every substitution in `{}` to preserve
    TeX token boundaries (e.g. \\bstar -> {\\beta^*}). A non-recursive regex
    stops at that inner `}` and leaves \\texorpdfstring unstripped, corrupting
    downstream titles/abstracts (e.g. "delta-beta*delta-beta* Tension").
    """
    marker = r"\texorpdfstring"
    result = []
    pos = 0
    while True:
        idx = text.find(marker, pos)
        if idx == -1:
            result.append(text[pos:])
            break
        result.append(text[pos:idx])
        try:
            _latex_arg, after_first = extract_braced_at(text, idx + len(marker))
            plain_arg, after_second = extract_braced_at(text, after_first)
            result.append(plain_arg)
            pos = after_second
        except ValueError:
            result.append(marker)
            pos = idx + len(marker)
    return "".join(result)


# LaTeX accent commands -> Unicode. Applied BEFORE the generic command strippers
# (which would drop the backslash and leave "Schr\"odinger") and before the
# ~ -> space substitution (which would break \~n).
_ACCENT_COMBINING = {
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303",
    "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030C", "H": "\u030B",
    "r": "\u030A", "c": "\u0327", "k": "\u0328", "d": "\u0323", "b": "\u0331",
}
_LIGATURES = {
    "ss": "\u00df", "ae": "\u00e6", "AE": "\u00c6", "oe": "\u0153", "OE": "\u0152",
    "aa": "\u00e5", "AA": "\u00c5", "o": "\u00f8", "O": "\u00d8",
    "l": "\u0142", "L": "\u0141", "i": "i", "j": "j",
}


def _apply_accents(text: str) -> str:
    """Convert LaTeX accent/ligature commands to composed Unicode characters."""
    import unicodedata

    # Symbol accents: \"o, \"{o}, \'e, \`e, \^e, \~n, \=o, \.z
    def _sym(m):
        return m.group(2) + _ACCENT_COMBINING[m.group(1)]

    text = re.sub(r"""\\(["'`^~=.])\s*\{([a-zA-Z])\}""", _sym, text)
    text = re.sub(r"""\\(["'`^~=.])\s*([a-zA-Z])""", _sym, text)
    # Letter accents: braces required, so \correlation etc. are never touched
    text = re.sub(r"\\([uvHrckdb])\s*\{([a-zA-Z])\}", _sym, text)
    # Ligatures and stroked letters: \ss, \o{}, \aa, ... (optional empty braces)
    # LaTeX swallows whitespace after a control word (stra\ss e -> strasse with
    # sharp s, no space), but terminating braces end the command and a space
    # after them is real (\ss{} e -> "ss e").
    text = re.sub(
        r"\\(ss|ae|AE|oe|OE|aa|AA|[oOlLij])(?![a-zA-Z])(\{\})?[ \t]*",
        lambda m: _LIGATURES[m.group(1)] + (" " if m.group(2) and m.group(0).endswith((" ", "\t")) else ""),
        text,
    )
    return unicodedata.normalize("NFC", text)


def _apply_latex_subs(text: str, html: bool) -> str:
    """Apply common LaTeX → text/HTML substitutions (math already protected)."""
    # Accents first: the strippers below remove backslashes, and the ~ rule
    # below would otherwise consume the tilde of \~n.
    text = _apply_accents(text)
    # LaTeX double-quote ligatures (``text'') -> plain straight double quotes.
    # This project's .tex convention is ``text'' (renders as curly quotes under
    # pdflatex), but Zenodo's record fields are not LaTeX-typeset: left as-is,
    # the literal backtick/apostrophe pairs show up verbatim on the record page.
    text = text.replace("``", '"').replace("''", '"')
    # Non-breaking spaces
    text = text.replace("~", " ").replace(" ", " ")
    # Remove \cite variants
    text = re.sub(r"\\cite[tp]?\*?\{[^}]*\}", "", text)
    # Emphasis
    if html:
        text = _replace_cmd_html(text, "emph", "em")
        text = _replace_cmd_html(text, "textit", "em")
        text = _replace_cmd_html(text, "textbf", "strong")
    else:
        text = re.sub(r"\\emph\{([^}]*)\}", r"\1", text)
        text = re.sub(r"\\textit\{([^}]*)\}", r"\1", text)
        text = re.sub(r"\\textbf\{([^}]*)\}", r"\1", text)
    # \texorpdfstring{latex}{plain} → plain
    text = _strip_texorpdfstring(text)
    # \footnote{...} → remove
    text = re.sub(r"\\footnote\{[^}]*\}", "", text)
    # Title subtitle: \\[skip]\normalsize marks start of subtitle — drop subtitle for plain text
    if not html:
        text = re.sub(r"\\\\(?:\[[^\]]*\])?\s*\\normalsize\b.*", "", text, flags=re.DOTALL)
    # \\ (LaTeX line break in titles), optionally followed by [skip] → space or <br>
    text = re.sub(r"\\\\(?:\[[^\]]*\])?", "<br>" if html else " ", text)
    # Dashes
    text = text.replace("---", "—").replace("--", "–")
    # Spacing commands
    text = re.sub(r"\\(?:quad|qquad|,|;|:)\b", " ", text)
    text = re.sub(r"\\(?:noindent|par|medskip|bigskip|smallskip|clearpage)\b\s*", "", text)
    # \vspace{<dimen>}, \hspace{<dimen>} (and starred forms) → remove entirely,
    # including the dimension argument: unlike \textbf{...} etc., the argument
    # here is a length, not content, so the generic \cmd{arg}->arg fallback
    # below would otherwise leak literal dimensions (e.g. "0.5em") into
    # extracted text.
    text = re.sub(r"\\[hv]space\*?\{[^}]*\}", "", text)
    # \text{...} family
    text = re.sub(r"\\text(?:rm|bf|it|sf|tt|sc|up|sl|md|normal|wider|bold)?\{([^}]*)\}", r"\1", text)
    # \textbf, \mathbf, etc. remaining
    text = re.sub(r"\\(?:math|text)[a-z]+\{([^}]*)\}", r"\1", text)
    # Generic \cmd{arg} → arg (safe fallback)
    text = re.sub(r"\\[a-zA-Z]+\*?\{([^}]*)\}", r"\1", text)
    # Bare \cmd → remove
    text = re.sub(r"\\[a-zA-Z]+\*?", "", text)
    # Remove stray braces
    text = text.replace("{", "").replace("}", "")
    return text


def clean_for_title(text: str, macros: dict | None = None) -> str:
    """Strip all LaTeX including math content — for plain-text metadata fields like Zenodo title."""
    if macros:
        text = expand_macros(text, macros)
    text = re.sub(r"%[^\n]*", "", text)
    # Truncate at subtitle separator: \\[...] or \\ followed by a font-size command
    _size_cmds = r"large|Large|LARGE|small|normalsize|footnotesize|scriptsize|tiny|Huge|huge"
    text = re.sub(
        r"\\\\(\[.*?\])?\s*\{?\\(" + _size_cmds + r")\b.*", "", text, flags=re.DOTALL
    )
    # Fractions before generic command stripping: \tfrac/\frac/\dfrac{a}{b} -> a/b (vulgar-fraction Unicode)
    _vulgar = {("1", "2"): "½", ("1", "3"): "⅓", ("2", "3"): "⅔",
               ("1", "4"): "¼", ("3", "4"): "¾", ("1", "8"): "⅛"}
    text = re.sub(
        r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}",
        lambda m: _vulgar.get((m.group(1).strip(), m.group(2).strip()),
                              f"{m.group(1).strip()}/{m.group(2).strip()}"),
        text,
    )
    # Greek letters and common relation/operator symbols -> Unicode (before bare-command removal)
    _sym = {
        "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
        "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "iota": "ι",
        "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
        "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ",
        "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ",
        "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ",
        "Omega": "Ω", "simeq": "≃", "cong": "≅", "approx": "≈", "equiv": "≡", "neq": "≠",
        "leq": "≤", "geq": "≥", "ll": "≪", "gg": "≫", "times": "×", "otimes": "⊗",
        "oplus": "⊕", "in": "∈", "subset": "⊂", "subseteq": "⊆", "supset": "⊃",
        "to": "→", "rightarrow": "→", "Rightarrow": "⇒", "mapsto": "↦", "circ": "∘",
        "cdot": "·", "infty": "∞", "partial": "∂", "nabla": "∇", "pm": "±",
    }
    for _k, _v in sorted(_sym.items(), key=lambda kv: -len(kv[0])):
        text = re.sub(r"\\" + _k + r"(?![a-zA-Z])", _v, text)
    text = _apply_latex_subs(text, html=False)
    # Superscripts -> Unicode (after command stripping leaves e.g. Sym^2, C^3)
    _sup = str.maketrans("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ")
    text = re.sub(r"\^\{([0-9+\-=()ni]+)\}", lambda m: m.group(1).translate(_sup), text)
    text = re.sub(r"\^([0-9ni])", lambda m: m.group(1).translate(_sup), text)
    # Subscripts: drop the underscore marker, keep the content (V_{ρ} -> Vρ, Heis_3 -> Heis3)
    text = re.sub(r"_\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"_([0-9A-Za-zα-ωΑ-Ω])", r"\1", text)
    # Strip remaining math delimiters and stray braces/backslashes
    text = re.sub(r"[${}\\]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def clean_for_html(text: str) -> str:
    text, stash = protect_math(text)
    text = re.sub(r"%[^\n]*", "", text)
    text = _apply_latex_subs(text, html=True)
    text = restore_math(text, stash)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s+([,.;:])", r"\1", text)  # drop space before punctuation left by stripped \cite
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_for_text(text: str) -> str:
    text, stash = protect_math(text)
    text = re.sub(r"%[^\n]*", "", text)
    text = _apply_latex_subs(text, html=False)
    text = restore_math(text, stash)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def resolve_inputs(tex: str, base_dir: Path, source: Path | None = None) -> str:
    """Recursively resolve \\input{} includes. `source` is the file holding `tex`; it only names it in errors."""
    where = str(source) if source else f"the main file in {base_dir}"
    # Claim annotations (tools/claims) typeset nothing; drop them so their fields never reach a Zenodo field. Each
    # file is stripped before its \input are expanded, so that an error gives its own name and line number.
    tex = strip_claim_annotations(tex, where)

    def _replace(m):
        name = m.group(1).strip()
        if not name.endswith(".tex"):
            name += ".tex"
        p = base_dir / name
        if p.exists():
            return resolve_inputs(p.read_text(encoding="utf-8"), p.parent, p)
        return ""
    return assert_no_claim_annotations(re.sub(r"\\input\{([^}]+)\}", _replace, tex), where)


# ── Claim-registry annotations ─────────────────────────────────────────────────
#
# tools/claims reads \claimnode{<id>}{<fields>} and \claimretired{<id>}{<fields>} from the sources. Papers define
# both as no-ops (\providecommand{\claimnode}[2]{}), so they typeset nothing, but their fields (kind=, asserts=,
# statement=...) would otherwise reach the Zenodo title, abstract or keywords. The stripper below removes what LaTeX
# consumes, and raises ClaimAnnotationError when the extent or the fields are not those of a well-formed annotation.
# Not detected: a closing brace typed too late (or missing and compensated by a later stray one), when the prose in
# between can pass for the value of a free-text field (statement, domain, reason, or a bracketed reason). LaTeX drops
# the same prose whenever the source compiles. Not interpreted: catcode changes, verbatim and comment environments,
# \iffalse. No other macro may have a name that starts with \claimnode or \claimretired.

_CLAIM_MACRO_RE = re.compile(r"\\claim(?:node|retired)")
# The macro name as the object of a definition: \providecommand{\claimnode}[2]{}, \newcommand*\claimnode, \def...
_CLAIM_DEFINITION_PREFIX_RE = re.compile(
    r"(?:\\(?:(?:re)?newcommand|providecommand|DeclareRobustCommand)\*?\s*\{?|\\[gex]?def|\\let)\s*$"
)
# Field keys accepted by claims.py (KEYS, and by/reason for \claimretired), mirrored here.
_CLAIM_EDGE_KEYS = ("uses", "assumes", "identifies", "normalises", "summarises", "translates", "limited_by", "cites")
_CLAIM_KEYS = ("kind", "asserts", "statement", "domain", "sentences", "omits") + _CLAIM_EDGE_KEYS
_CLAIM_RETIRED_KEYS = ("by", "reason")
_CLAIM_VOCABULARY = (
    "result|postulate|hypothesis|closure|posit|matching|identification|definition|convention|interpretation|summary"
    "|open|translation|attribution|derived|conditional|postulated|supplied|posited|matched|interpretive|attributed"
    "|withdrawn"
)
_NODE_KEY = "(?:" + "|".join(_CLAIM_KEYS).replace("_", "_?") + ")"
_ANY_KEY = "(?:" + "|".join(_CLAIM_KEYS + _CLAIM_RETIRED_KEYS).replace("_", "_?") + ")"
# Text that must never appear in a Zenodo field. `key=` with no space before the sign is always refused, except that
# by= and reason= must start a word and have a word as value (`ax+by=c` is mathematics, "reason=1" is prose). With a
# space ("statement = open" is ordinary prose) the value must look like an annotation's, or two fields must follow
# each other. Residual false positives (`$sentences=3$`, "kind = open", "ax + by=const") are refused: reword the
# field; there is no override.
CLAIM_LEAK_RE = re.compile(
    r"claimnode|claimretired"
    rf"|\b{_NODE_KEY}="
    r"|(?:^|[\s;,{(])(?:by|reason)=[A-Za-z][\w.-]{2,}"
    rf"|\b(?:kind|asserts)\s*=\s*(?:{_CLAIM_VOCABULARY})\b"
    rf"|\b(?:{'|'.join(_CLAIM_EDGE_KEYS).replace('_', '_?')}|omits|by)\s*=\s*(?:[A-Za-z][\w-]*\.\w|\*\s*\[)"
    rf"|\b{_ANY_KEY}\s*=[^;=]*;\s*{_ANY_KEY}\s*="
)


class ClaimAnnotationError(ValueError):
    """A malformed or ambiguous claim annotation, or annotation text in an extracted field."""


def _claim_error(reason: str, tex: str, pos: int, source: str) -> ClaimAnnotationError:
    line = tex.count("\n", 0, pos) + 1
    return ClaimAnnotationError(f"{source}, line {line}: {reason}: {tex[pos:pos + 60]!r}")


def refuse_claim_leak(field: str, value: str) -> None:
    """Raise when annotation text reached an extracted field; called by every extraction function."""
    m = CLAIM_LEAK_RE.search(value)
    if m:
        raise ClaimAnnotationError(f"claim-annotation text in the extracted {field}: {m.group(0)!r}")


# Commands whose argument is read verbatim, so that '%' and braces in it are ordinary characters.
_VERB_RE = re.compile(r"\\(?:verb\*?|lstinline(?:\[[^\]\n]*\])?)(?=[^A-Za-z\s])")
_URL_RE = re.compile(r"\\(?:url|path|nolinkurl|href)\s*(?=\{)")


def _verbatim_end(tex: str, i: int) -> int | None:
    """End of the verbatim argument of the command starting at tex[i], or None (not one, or not closed on its line)."""
    eol = tex.find("\n", i)
    eol = len(tex) if eol < 0 else eol
    m = _URL_RE.match(tex, i)
    if not m:
        m = _VERB_RE.match(tex, i)
        if not m:
            return None
        if tex[m.end()] != "{":
            end = tex.find(tex[m.end()], m.end() + 1, eol)
            return end + 1 if end >= 0 else None
    end = _group_end(tex[:eol], m.end(), comments=False)
    return end


def _group_end(tex: str, i: int, comments: bool = True) -> int | None:
    """End (one past '}') of the group opening at tex[i] == '{', or None if unterminated. Escaped characters do not
    count; with `comments`, neither do braces inside % comments (TeX). Without, '%' is an ordinary character."""
    depth = 0
    while i < len(tex):
        c = tex[i]
        if c == "\\":
            i += 2
            continue
        if c == "%" and comments:
            nl = tex.find("\n", i)
            if nl < 0:
                return None
            i = nl + 1
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _parser_group_end(tex: str, i: int) -> int | None:
    """Mirror of claims.read_braced: every '{' and '}' counts, escaped or not."""
    depth = 0
    while i < len(tex):
        if tex[i] == "{":
            depth += 1
        elif tex[i] == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _in_comment(tex: str, pos: int) -> bool:
    """True when pos lies after a comment character on its line (not an escaped one, nor one in \\url or \\verb)."""
    i = tex.rfind("\n", 0, pos) + 1
    while i < pos:
        if tex[i] == "%":
            return True
        if tex[i] == "\\":
            i = _verbatim_end(tex, i) or i + 2
        else:
            i += 1
    return False


def _check_balance(tex: str, source: str) -> None:
    """A file that holds annotations must have balanced braces: a missing one shifts the end of an argument."""
    depth = i = 0
    while i < len(tex):
        c = tex[i]
        if c == "\\":
            i = _verbatim_end(tex, i) or i + 2
            continue
        if c == "%":
            nl = tex.find("\n", i)
            i = len(tex) if nl < 0 else nl
            continue
        depth += (c == "{") - (c == "}")
        if depth < 0:
            raise _claim_error("unmatched '}' in a file with claim annotations", tex, i, source)
        i += 1
    if depth:
        raise ClaimAnnotationError(f"{source}: {depth} unclosed brace(s) in a file with claim annotations")


def _check_commented(tex: str, pos: int, name_end: int, source: str) -> None:
    """An annotation that starts in a comment must lie entirely in that comment block, or its tail is live text."""
    lines = tex[name_end:].split("\n")
    block, n = [lines[0]], 1
    while n < len(lines) and lines[n].lstrip().startswith("%"):
        block.append(lines[n].lstrip()[1:])
        n += 1
    text = "\n".join(block)
    live_group = n < len(lines) and lines[n].lstrip().startswith("{")
    i = 0
    for _ in range(2):
        rest = text[i:].lstrip(" \t\r\n%")
        if not rest:
            if live_group:
                raise _claim_error("commented claim annotation continued on an uncommented line", tex, pos, source)
            return
        if not rest.startswith("{"):
            return  # the macro is only mentioned
        i = len(text) - len(rest)
        ends = (_group_end(text, i, comments=False), _parser_group_end(text, i))
        if None in ends:
            raise _claim_error("commented claim annotation continued on an uncommented line", tex, pos, source)
        i = max(ends)


def _is_annotation(tex: str, m: re.Match, source: str) -> bool:
    """False for an occurrence LaTeX does not execute (comment, definition); raises for an unsafe one."""
    pos = m.start()
    if _in_comment(tex, pos):
        _check_commented(tex, pos, m.end(), source)
        return False
    backslashes = pos - len(tex[:pos].rstrip("\\"))
    if backslashes % 2:
        # `\\claimnode{..}`: a line break, then text. The claims parser would register it; LaTeX would print it.
        if tex[m.end():].lstrip().startswith("{"):
            raise _claim_error("escaped backslash before a claim annotation", tex, pos, source)
        return False
    if _CLAIM_DEFINITION_PREFIX_RE.search(tex[max(0, pos - 40):pos]):
        return False
    if tex[m.end():m.end() + 1].isalpha():
        # `\claimnodewp.x}{..}`: the first brace is missing, and LaTeX reads another (undefined) macro.
        raise _claim_error("claim macro name followed by a letter (missing brace)", tex, pos, source)
    return True


def _skip_between_arguments(tex: str, i: int, start: int, source: str) -> int:
    """Skip what TeX skips before an undelimited argument: blanks, one newline, and % comments."""
    at_line_start = False
    while i < len(tex):
        c = tex[i]
        if c in " \t\r":
            i += 1
        elif c == "\n":
            if at_line_start:  # an empty line is \par, which would itself become the argument
                raise _claim_error("paragraph break inside a claim annotation", tex, start, source)
            at_line_start = True
            i += 1
        elif c == "%":
            nl = tex.find("\n", i)
            if nl < 0:
                return len(tex)
            i, at_line_start = nl + 1, True
        else:
            return i
    return i


def _split_top(value: str) -> list[str]:
    """Mirror of claims.split_top: split on commas outside square brackets, which may be nested."""
    out, depth, cur = [], 0, ""
    for c in value:
        depth += (c == "[") - (c == "]")
        if c == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += c
    return [x.strip() for x in out + [cur] if x.strip()]


def _check_fields(tex: str, m: re.Match, ident: str, body: str, source: str) -> None:
    """Raise unless the two arguments read as claims.py fields. It catches a missing brace that swallowed prose."""
    def bad(why):
        return _claim_error("malformed claim annotation (" + why + ")", tex, m.start(), source)
    if not re.fullmatch(r"[^\s{}]+", ident.strip()):
        raise bad("identifier")
    if re.search(r"\n[ \t\r]*\n", body):
        raise bad("paragraph break in the fields")
    keys = _CLAIM_RETIRED_KEYS if m.group(0).endswith("retired") else _CLAIM_KEYS
    for item in re.split(r";\s*(?=(?:%s)\s*=)" % "|".join(keys), body.strip().rstrip(";")):
        if not item.strip():
            continue
        key, eq, value = (x.strip() for x in item.partition("="))
        if not eq or key not in keys:
            raise bad(f"unknown field {item.strip()[:30]!r}")
        if key in ("kind", "asserts"):
            ok = re.fullmatch(r"[A-Za-z-]+", value)
        elif key == "sentences":
            ok = re.fullmatch(r"\d+", value)
        elif key in _CLAIM_EDGE_KEYS + ("omits", "by"):
            ok = all(re.fullmatch(r"[^\s\[\];]+\s*(?:\[.*\])?", item, re.S) for item in _split_top(value))
        else:
            ok = True
        if not ok:
            raise bad(f"value of {key}")


def _annotation_end(tex: str, m: re.Match, source: str) -> int:
    start = m.start()
    pos, ends, opens = m.end(), [], []
    for rank in ("first", "second"):
        i = _skip_between_arguments(tex, pos, start, source)
        if i >= len(tex) or tex[i] != "{":
            raise _claim_error(f"claim annotation without a braced {rank} argument", tex, start, source)
        pos = _group_end(tex, i)
        if pos is None:
            raise _claim_error("unbalanced braces in a claim annotation", tex, start, source)
        opens.append(i)
        ends.append(pos)
    # claims.py reads the second argument by counting every brace; the registry and the publisher must agree.
    if _parser_group_end(tex, opens[1]) != pos:
        raise _claim_error("claim annotation whose extent differs between LaTeX and the claims parser (escaped or "
                           "commented brace)", tex, start, source)
    _check_fields(tex, m, tex[opens[0] + 1:ends[0] - 1], tex[opens[1] + 1:pos - 1], source)
    return pos


def strip_claim_annotations(tex: str, source: str = "source") -> str:
    r"""Remove every \claimnode{..}{..} / \claimretired{..}{..} annotation from LaTeX source.

    * Annotations alone on their line(s) (one, or several separated by blanks), optionally followed by '%', are removed
      together with those whole lines, so the result equals the unannotated source.
    * An inline annotation loses only the macro, its two arguments, and a trailing '%' that ends the line (a '%'
      followed by comment text is kept, so that text stays commented out). `{}` is left in its place when the removal
      would join a control word to the text that follows.
    * Definitions of the macros (\providecommand{\claimnode}[2]{} ...) and annotations that lie wholly in a % comment
      are left untouched; LaTeX ignores the latter and the downstream cleaners drop comments.
    * Anything malformed or ambiguous raises ClaimAnnotationError; see the limits stated above.
    """
    spans, commented = [], False
    for m in _CLAIM_MACRO_RE.finditer(tex):
        commented = commented or _in_comment(tex, m.start())
        if spans and m.start() < spans[-1][1]:
            raise _claim_error("claim macro inside a claim annotation", tex, m.start(), source)
        if _is_annotation(tex, m, source):
            spans.append((m.start(), _annotation_end(tex, m, source)))
    if spans or commented:
        _check_balance(tex, source)
    if not spans:
        return tex

    res, kept = "", 0
    n = 0
    while n < len(spans):
        last = n  # the run of annotations separated only by blanks on the same line
        while last + 1 < len(spans) and not tex[spans[last][1]:spans[last + 1][0]].strip(" \t"):
            last += 1
        start, end = spans[n][0], spans[last][1]
        line_start = tex.rfind("\n", 0, start) + 1
        eol = tex.find("\n", end)
        eol = len(tex) if eol < 0 else eol
        if not tex[line_start:start].strip() and tex[end:eol].strip() in ("", "%"):
            res += tex[kept:line_start]
            kept = min(eol + 1, len(tex))
        else:
            for a, b in spans[n:last + 1]:
                res += tex[kept:a]
                kept = b
                if tex[b:b + 1] == "%" and not tex[b + 1:eol].strip():
                    kept = b + 1
                elif re.search(r"(?<!\\)(?:\\\\)*\\[A-Za-z]+$", res) and re.match(r"[A-Za-z \t]", tex[b:b + 1]):
                    res += "{}"
        n = last + 1
    return res + tex[kept:]


def assert_no_claim_annotations(tex: str, source: str = "source") -> str:
    """Defensive check: no \\claimnode / \\claimretired may survive outside a definition or a % comment."""
    for m in _CLAIM_MACRO_RE.finditer(tex):
        if _is_annotation(tex, m, source):
            raise _claim_error("claim annotation survived stripping", tex, m.start(), source)
    return tex


def extract_macros(tex: str) -> dict[str, str]:
    """Extract 0-argument macro definitions from the LaTeX preamble."""
    macros: dict[str, str] = {}
    preamble = tex.split(r"\begin{document}")[0] if r"\begin{document}" in tex else tex
    # \newcommand{\name}{def}, \renewcommand, and \providecommand — skip if followed by [n] (has arguments)
    for m in re.finditer(r"\\(?:new|renew|provide)command\s*\{\\([a-zA-Z]+)\}\s*(?!\[)", preamble):
        try:
            definition, _ = extract_braced_at(preamble, m.end())
            macros[m.group(1)] = definition
        except ValueError:
            pass
    # \DeclareMathOperator[*]{\name}{text} → \operatorname{text}
    for m in re.finditer(r"\\DeclareMathOperator\*?\s*\{\\([a-zA-Z]+)\}\s*", preamble):
        try:
            text_val, _ = extract_braced_at(preamble, m.end())
            macros[m.group(1)] = r"\operatorname{" + text_val + "}"
        except ValueError:
            pass
    # \def\name{def}
    for m in re.finditer(r"\\def\\([a-zA-Z]+)\s*", preamble):
        try:
            definition, _ = extract_braced_at(preamble, m.end())
            macros[m.group(1)] = definition
        except ValueError:
            pass
    return macros


def expand_macros(text: str, macros: dict[str, str]) -> str:
    """Inline 0-argument macro definitions: \\name → {definition}.

    Wraps the expansion in braces to preserve the tokenization boundary. Without
    braces, source like `\\log\\rpair(n)` becomes `\\logr_{...}(n)` after expansion
    — `\\log` and the expansion's leading letter `r` merge into the undefined
    control sequence `\\logr`, which MathJax (and TeX) refuse to parse.

    Expansion is iterated to a fixpoint so macros whose definitions reference other
    macros (e.g. `\\Podd → \\Pi_{\\JPi\\text{-odd}}`) are fully resolved; otherwise a
    nested `\\JPi` would survive into the metadata. A pass-count guard avoids looping
    on cyclic definitions.
    """
    for _ in range(16):
        changed = False
        for name, definition in macros.items():
            new_text = re.sub(
                r"\\" + re.escape(name) + r"(?![a-zA-Z])",
                lambda _, d=definition: "{" + d + "}",
                text,
            )
            if new_text != text:
                text, changed = new_text, True
        if not changed:
            break
    return text


def find_main_tex(paper_dir: Path, config: dict) -> Path:
    if "main_tex" in config:
        p = paper_dir / config["main_tex"]
        if p.exists():
            return p
        raise FileNotFoundError(f"main_tex not found: {p}")
    tex_dir = paper_dir / "tex"
    if not tex_dir.exists():
        raise FileNotFoundError(f"No tex/ directory in {paper_dir}")
    candidates = list(tex_dir.glob("*.tex"))
    for c in candidates:
        if r"\begin{document}" in c.read_text(encoding="utf-8", errors="ignore"):
            return c
    if candidates:
        return candidates[0]
    raise FileNotFoundError(f"No .tex file in {tex_dir}")


def extract_title(tex: str, macros: dict | None = None) -> str:
    value = _extract_title(tex, macros)
    refuse_claim_leak("title", value)
    return value


def _extract_title(tex: str, macros: dict | None = None) -> str:
    # MDPI: \Title{...}
    m = re.search(r"\\Title\b\s*", tex)
    if m:
        content, _ = extract_braced_at(tex, m.end())
        return clean_for_title(content, macros)
    # sn-jnl / standard: \title[short]{long}
    m = re.search(r"\\title\b\s*(?:\[[^\]]*\])?\s*", tex)
    if m:
        content, _ = extract_braced_at(tex, m.end())
        return clean_for_title(content, macros)
    raise ValueError("No \\title or \\Title found in LaTeX")


def extract_abstract(tex: str) -> str:
    value = _extract_abstract(tex)
    refuse_claim_leak("abstract", value)
    return value


class MetadataExtractionError(ValueError):
    """Metadata cannot be extracted without losing or misrepresenting source content."""


def _metadata_commands(tex: str):
    """Yield live control words, skipping comments, escaped backslashes and verbatim arguments."""
    command = re.compile(r"\\([A-Za-z]+)\*?")
    i = 0
    while i < len(tex):
        if tex[i] == "%":
            end = tex.find("\n", i)
            i = len(tex) if end < 0 else end
        elif tex[i] == "\\":
            end = _verbatim_end(tex, i)
            if end:
                i = end
                continue
            m = command.match(tex, i)
            if m:
                yield m.group(1), i, m.end()
                i = m.end()
            else:
                i += 2
        else:
            i += 1


def _refuse_metadata_references(content: str, field: str) -> None:
    """A LaTeX cross-reference is unresolved in a standalone Zenodo metadata field."""
    reference = re.compile(
        r"(?:[Cc]ite\w*|(?:[Pp]aren|[Tt]ext|[Aa]uto|[Ff]oot|[Ss]mart|[Ss]uper|[Nn]o)cite\w*"
        r"|[Rr]ef|eqref|pageref|autoref|nameref|[Vv]ref|[Cc]ref|[Cc]pageref|[Hh]yperref)\Z"
    )
    for name, pos, _ in _metadata_commands(content):
        if reference.fullmatch(name):
            line = content.count("\n", 0, pos) + 1
            raise MetadataExtractionError(
                f"Unresolved LaTeX reference \\{name} in the {field} (field line {line}); "
                "use standalone prose instead of a citation or cross-reference"
            )


def _metadata_keyword_blocks(tex: str) -> list[tuple[int, int, str]]:
    """Locate the supported keyword lists, keeping their source spans for abstract separation."""
    blocks = []
    occupied_until = 0
    commands = list(_metadata_commands(tex))
    for name, start, after in commands:
        if start < occupied_until:
            continue
        if name in ("keyword", "keywords"):
            content, end = extract_braced_at(tex, after)
        elif name == "begin":
            env, body_start = extract_braced_at(tex, after)
            if env not in ("keyword", "keywords"):
                continue
            end_match = next(
                ((pos, stop) for cmd, pos, stop in commands if pos >= body_start and cmd == "end"
                 and re.match(r"\s*\{" + env + r"\}", tex[stop:])), None
            )
            if end_match is None:
                raise MetadataExtractionError(f"Unclosed {env} environment")
            content = tex[body_start:end_match[0]]
            _, end = extract_braced_at(tex, end_match[1])
        elif name in ("textbf", "paragraph"):
            heading, body_start = extract_braced_at(tex, after)
            if not re.fullmatch(r"Keywords?[.:]?", heading.strip(), flags=re.IGNORECASE):
                continue
            # Lists introduced by a heading end at a blank paragraph, structural command,
            # or enclosing group; a math/control word beginning a line is still list content.
            end = body_start
            depth = 0
            while end < len(tex):
                if tex[end] == "%":
                    nl = tex.find("\n", end)
                    end = len(tex) if nl < 0 else nl
                    continue
                if tex[end] == "\\":
                    structural = re.match(
                        r"\\(?:end|section|subsection|paragraph|clearpage|newpage|tableofcontents)\b", tex[end:]
                    )
                    if depth == 0 and structural:
                        break
                    end += 2
                    continue
                if depth == 0 and re.match(r"\n[ \t]*\n", tex[end:]):
                    break
                if tex[end] == "{":
                    depth += 1
                elif tex[end] == "}":
                    if depth == 0:
                        break
                    depth -= 1
                end += 1
            content = tex[body_start:end]
        else:
            continue
        blocks.append((start, end, content))
        occupied_until = end
    return blocks


def _abstract_metadata(content: str) -> str:
    blocks = _metadata_keyword_blocks(content)
    for start, end, _ in reversed(blocks):
        content = content[:start] + content[end:]
    _refuse_metadata_references(content, "abstract")
    return clean_for_html(content)


def _extract_abstract(tex: str) -> str:
    # \abstract{...} — used by both MDPI and sn-jnl
    m = re.search(r"\\abstract\b\s*", tex)
    if m:
        content, _ = extract_braced_at(tex, m.end())
        return _abstract_metadata(content)
    # Fallback: \begin{abstract}...\end{abstract}
    m = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", tex, re.DOTALL)
    if m:
        return _abstract_metadata(m.group(1))
    raise ValueError("No abstract found in LaTeX")


def extract_keywords(tex: str) -> list[str]:
    value = _extract_keywords(tex)
    refuse_claim_leak("keywords", "; ".join(value))
    return value


def _extract_keywords(tex: str) -> list[str]:
    blocks = _metadata_keyword_blocks(tex)
    if not blocks:
        return []
    content = blocks[0][2]
    heading = bool(re.match(r"\\(?:textbf|paragraph)\b", tex[blocks[0][0]:]))
    _refuse_metadata_references(content, "keywords")
    # Protect before cleaning: stripping formatting first loses braces that delimit
    # commas inside a keyword. Math has its own nested punctuation (e.g. PSL(2,7)).
    protected, stash = protect_math(content)
    boundaries = {",": [], ";": []}
    stack = []
    matching = {"}": "{", ")": "(", "]": "["}
    i = 0
    while i < len(protected):
        c = protected[i]
        if c == "%":
            nl = protected.find("\n", i)
            i = len(protected) if nl < 0 else nl
            continue
        if c == "\\":
            i = _verbatim_end(protected, i) or i + 2
            continue
        if c in "{([":
            stack.append(c)
        elif c in "})]":
            if not stack or stack.pop() != matching[c]:
                raise MetadataExtractionError("Unbalanced grouping in keywords")
        elif c in boundaries and not stack:
            boundaries[c].append(i)
        i += 1
    if stack:
        raise MetadataExtractionError("Unclosed grouping in keywords")
    if "$" in protected or re.search(r"\\[([]", protected):
        raise MetadataExtractionError("Unclosed math delimiter in keywords")
    separators = boundaries[";"] or boundaries[","]
    starts = [0] + [pos + 1 for pos in separators]
    ends = separators + [len(protected)]
    words = [clean_for_text(restore_math(protected[a:b], stash)).strip()
             for a, b in zip(starts, ends)]
    if heading:
        words = [word.rstrip(".") for word in words]
    return [word for word in words if word]


def find_pdf(paper_dir: Path) -> Path:
    for subdir in ("out", "pdf", "tex", "."):
        pdfs = list((paper_dir / subdir).glob("*.pdf"))
        if pdfs:
            return max(pdfs, key=lambda p: p.stat().st_mtime)
    raise FileNotFoundError(f"No PDF found under {paper_dir}")


# ── Zenodo API client ──────────────────────────────────────────────────────────

class ZenodoClient:
    def __init__(self, token: str, sandbox: bool = False):
        global requests
        if requests is None:
            import requests as _req
            requests = _req
        self.base = SANDBOX_URL if sandbox else ZENODO_URL
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"

    def _ok(self, resp: requests.Response) -> dict:
        if not resp.ok:
            print(f"  HTTP {resp.status_code}: {resp.text[:500]}", file=sys.stderr)
            resp.raise_for_status()
        return resp.json()

    def create_deposition(self) -> dict:
        return self._ok(self.session.post(f"{self.base}/deposit/depositions", json={}))

    def get_deposition(self, dep_id: int) -> dict:
        return self._ok(self.session.get(f"{self.base}/deposit/depositions/{dep_id}"))

    def edit_deposition(self, dep_id: int) -> dict:
        self._ok(self.session.post(
            f"{self.base}/deposit/depositions/{dep_id}/actions/edit"
        ))
        return self.get_deposition(dep_id)

    def new_version(self, dep_id: int) -> dict:
        resp = self._ok(self.session.post(
            f"{self.base}/deposit/depositions/{dep_id}/actions/newversion"
        ))
        draft_url = resp["links"]["latest_draft"]
        return self._ok(self.session.get(draft_url))

    def resolve_latest_version_recid(self, recid: int) -> int:
        """Resolve a Zenodo recid (concept or version) to the latest published version's recid.
        GET /api/records/{recid} redirects to the latest version when given a concept recid,
        and returns the record itself otherwise."""
        resp = self._ok(self.session.get(f"{self.base}/records/{recid}"))
        return int(resp["id"])

    def delete_file(self, dep_id: int, file_id: str) -> bool:
        resp = self.session.delete(
            f"{self.base}/deposit/depositions/{dep_id}/files/{file_id}"
        )
        if not resp.ok:
            print(f"  Warning: delete returned {resp.status_code}: {resp.text[:200]}",
                  file=sys.stderr)
            return False
        return True

    def upload_file(self, deposition: dict, file_path: Path) -> dict:
        """Upload via S3 bucket API (new depositions and new versions)."""
        bucket_url = deposition["links"]["bucket"]
        with open(file_path, "rb") as fh:
            return self._ok(self.session.put(
                f"{bucket_url}/{file_path.name}",
                data=fh,
                headers={"Content-Type": "application/octet-stream"},
            ))

    def set_metadata(self, dep_id: int, metadata: dict) -> dict:
        return self._ok(self.session.put(
            f"{self.base}/deposit/depositions/{dep_id}",
            json={"metadata": metadata},
        ))

    def publish(self, dep_id: int) -> dict:
        return self._ok(self.session.post(
            f"{self.base}/deposit/depositions/{dep_id}/actions/publish"
        ))


# ── BibTeX DOI cascade ─────────────────────────────────────────────────────────

def update_bib_file(bib_path: Path, bib_key: str, doi: str) -> tuple[bool, bool]:
    """Return ``(found, changed)`` after checking one bibliography entry."""
    text = bib_path.read_text(encoding="utf-8")
    entry_re = re.compile(
        r"(@\w+\{" + re.escape(bib_key) + r"\b.*?\n\})",
        re.DOTALL,
    )
    m = entry_re.search(text)
    if not m:
        return False, False
    updated = re.sub(r"\\doi\{[^}]*\}", rf"\\doi{{{doi}}}", m.group(1))
    if updated == m.group(1):
        return True, False
    bib_path.write_text(text[: m.start()] + updated + text[m.end() :], encoding="utf-8")
    return True, True


def doi_cascade(repo_root: Path, bib_key: str, doi: str):
    updated: list[Path] = []
    found: list[Path] = []
    for bib in sorted(repo_root.rglob("cosmochrony-bibliography.bib")):
        is_found, is_changed = update_bib_file(bib, bib_key, doi)
        if is_found:
            found.append(bib.relative_to(repo_root))
        if is_changed:
            updated.append(bib.relative_to(repo_root))
    if updated:
        print(f"  Updated {len(updated)} bibliography file(s):")
        for p in updated:
            print(f"    {p}")
    elif found:
        print(f"  Found key in {len(found)} bibliography file(s); DOI already current.")
    else:
        print(f"  Warning: key '{bib_key}' not found in any cosmochrony-bibliography.bib")


def archive_pdf(repo_root: Path, pdf_path: Path, name_stem: str, version: str | None, rec_id) -> Path:
    """Copy the just-published PDF into the central <root>/pdfs/ archive.

    The archive name follows the repository convention <MainTexBasename>_<version>.pdf
    (e.g. program_1.69.pdf). Falls back to the Zenodo record id when no git-branch
    version label is available."""
    label = version or str(rec_id)
    dest_dir = repo_root / "pdfs"
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / f"{name_stem}_{label}.pdf"
    shutil.copy2(pdf_path, dest)
    print(f"  Archived PDF → {dest.relative_to(repo_root)}")
    return dest


# ── Metadata builder ───────────────────────────────────────────────────────────

def get_git_branch(paper_dir: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=paper_dir,
            capture_output=True,
            text=True,
            check=True,
        )
        branch = result.stdout.strip()
        return branch if branch and branch != "HEAD" else None
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def resolve_code_url(paper_dir: Path, config: dict) -> str:
    """Return the GitHub URL of the paper's code directory, or "" when it has none.

    A paper that ships reproduction code must expose it from its Zenodo record, so a reader
    reaching the deposited PDF can reach the code without guessing a repository name. The URL
    comes from zenodo.json's "code_url"; when that is absent it is derived from the paper's own
    git remote, which is the normal case and keeps existing configs working. A paper that has a
    code/ directory but no resolvable URL is a configuration error, not a silent skip.
    """
    code_url = (config.get("code_url") or "").strip()
    has_code_dir = (paper_dir / "code").is_dir()
    if code_url:
        return code_url
    if not has_code_dir:
        return ""

    remote = subprocess.run(
        ["git", "-C", str(paper_dir), "config", "--get", "remote.origin.url"],
        capture_output=True, text=True,
    ).stdout.strip()
    slug = re.sub(r"^(?:https://github\.com/|git@github\.com:)|(?:\.git)$", "", remote)
    if remote and re.fullmatch(r"[\w.-]+/[\w.-]+", slug):
        # Pin to the commit being deposited so the link keeps pointing at this version's code.
        head = subprocess.run(["git", "-C", str(paper_dir), "rev-parse", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        ref = head if re.fullmatch(r"[0-9a-f]{40}", head) else "main"
        return f"https://github.com/{slug}/tree/{ref}/code"

    sys.exit(
        f"Error: {paper_dir.name} has a code/ directory but no resolvable code URL.\n"
        f"Its git remote is {remote or '(none)'}, which is not a GitHub repository.\n"
        'Add "code_url": "https://github.com/Cosmochrony/<repo>/tree/main/code" to zenodo.json.'
    )


def build_metadata(title: str, abstract: str, keywords: list[str], web_url: str,
                   version: str | None = None,
                   publication_type: str | None = None,
                   notes: str | None = None,
                   code_url: str | None = None) -> dict:
    meta: dict = {
        "title": title,
        "description": abstract,
        "keywords": keywords,
        "creators": [CREATOR],
        "upload_type": UPLOAD_TYPE,
        "publication_type": publication_type or PUBLICATION_TYPE,
        "language": LANGUAGE,
        "license": LICENSE_ID,
    }
    if version:
        meta["version"] = version
    if notes:
        meta["notes"] = notes
    related: list[dict] = []
    if web_url:
        related.append({
            "identifier": web_url,
            "relation": "isSupplementedBy",
            "scheme": "url",
            "resource_type": "other",
        })
    if related:
        meta["related_identifiers"] = related
    if code_url:
        # Zenodo's Software section ("Repository URL") is the CodeMeta custom field below,
        # not a related identifier.
        meta["custom"] = {"code:codeRepository": code_url}
    return meta


def load_predeposit_check():
    """Load the mandatory checker beside this script, including under python -I."""
    checker_path = Path(__file__).resolve().with_name("predeposit_check.py")
    spec = importlib.util.spec_from_file_location("_cosmochrony_predeposit_check", checker_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load pre-deposit checker: {checker_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.check


def run_predeposit_checks(paper_dir: Path, *, skip: bool = False) -> Path:
    """Persist the complete check result and refuse every unsuccessful mandatory check.

    Reports are local operational evidence, outside the paper's tracked sources.
    A report must be saved before the publisher can construct a network client.
    The historical explicit bypass is recorded as SKIPPED, never as PASS.
    """
    checker_path = Path(__file__).resolve().with_name("predeposit_check.py")
    output, errors = io.StringIO(), io.StringIO()
    report = {
        "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "paper_dir": str(paper_dir.resolve()),
        "publisher_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "checker_sha256": None,
        "paper_commit": None,
        "status": "SKIPPED" if skip else "UNAVAILABLE",
        "result": None,
    }
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=paper_dir, capture_output=True, text=True, check=False,
        )
        if head.returncode == 0:
            report["paper_commit"] = head.stdout.strip()
        if not skip:
            report["checker_sha256"] = hashlib.sha256(checker_path.read_bytes()).hexdigest()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                result = load_predeposit_check()(paper_dir, deposit=True)
            if not isinstance(result, dict):
                raise TypeError("Pre-deposit checker returned a non-dictionary result")
            for field in ("problems", "notes"):
                if not isinstance(result.get(field), list) or not all(
                    isinstance(item, str) for item in result[field]
                ):
                    raise TypeError(f"Pre-deposit checker returned an invalid {field} list")
            report["result"] = result
            report["status"] = "FAIL" if result["problems"] else "PASS"
    except (Exception, SystemExit) as exc:
        report["status"] = "UNAVAILABLE"
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
    report["stdout"] = output.getvalue()
    report["stderr"] = errors.getvalue()
    report["finished_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    report_dir = REPO_ROOT / ".codex" / "predeposit-checks"
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    report_path = report_dir / f"check-{stamp}-{uuid.uuid4().hex[:12]}.json"
    try:
        report_dir.mkdir(parents=True, exist_ok=True)
        with report_path.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except (OSError, TypeError, ValueError) as exc:
        sys.exit(f"Refusing to deposit: cannot save the pre-deposit check report ({exc}).")
    print(f"  Pre-deposit check report: {report_path}", flush=True)
    if report["stdout"]:
        print(report["stdout"], end="", flush=True)
    if report["stderr"]:
        print(report["stderr"], end="", file=sys.stderr, flush=True)
    if report["status"] == "UNAVAILABLE":
        detail = report["error"]
        sys.exit(
            f"Refusing to deposit: pre-deposit checks unavailable "
            f"({detail['type']}: {detail['message']}). Report: {report_path}"
        )
    if skip:
        print("  Pre-deposit checks: SKIPPED (--skip-checks explicitly requested)", flush=True)
        return report_path
    result = report["result"]
    for note in result["notes"]:
        print(f"  -- {note}")
    if result["problems"]:
        print("\nPre-deposit checks FAILED:")
        for problem in result["problems"]:
            print(f"  !! {problem}")
        sys.exit(f"Refusing to deposit. Fix the above. Report: {report_path}")
    print("  Pre-deposit checks: PASS", flush=True)
    return report_path


# ── CLI ────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Publish a Cosmochrony paper to Zenodo",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("paper_dir", type=Path, help="Paper directory (e.g. bell-paper/)")
    parser.add_argument("--sandbox", action="store_true", help="Use sandbox.zenodo.org for testing")
    parser.add_argument("--dry-run", action="store_true", help="Parse LaTeX only, do not upload")
    parser.add_argument("--update", action="store_true", help="Update metadata in place (same DOI, no new version — PDF unchanged; use without flag for new version with PDF)")
    parser.add_argument("--no-cascade", action="store_true", help="Skip DOI cascade after publish")
    parser.add_argument("--skip-checks", action="store_true",
                        help="Bypass the pre-deposit check battery (not recommended)")
    args = parser.parse_args()

    paper_dir = args.paper_dir.resolve()
    if not paper_dir.is_dir():
        sys.exit(f"Error: {paper_dir} is not a directory")

    config_path = paper_dir / "zenodo.json"
    if not config_path.exists():
        sys.exit(
            f"Error: {config_path} not found.\n"
            "Create it from tools/zenodo.example.json and fill in bib_key / web_url."
        )

    config = json.loads(config_path.read_text(encoding="utf-8"))

    # A retired paper has no live deposit: its content was absorbed elsewhere and its own record was
    # withdrawn. Its zenodo_id is therefore null, which would otherwise make this script create a
    # spurious NEW deposition for material that is already published under another DOI.
    if config.get("retired"):
        superseded = config.get("superseded_by")
        sys.exit(
            f"Error: {paper_dir.name} is marked retired in zenodo.json and must not be deposited.\n"
            + (f"Reason: {config['retired_reason']}\n" if config.get("retired_reason") else "")
            + (f"Cite {superseded} instead.\n" if superseded else "")
        )

    # Anchor the repo root to this script's location, not paper_dir.parent, so the
    # central pdfs/ archive and the DOI cascade work for nested paper directories
    # (e.g. condensed-matter/quantum-fisher-witness/) as well as top-level ones.
    repo_root = REPO_ROOT

    # ── Parse LaTeX ────────────────────────────────────────────────────────────
    tex_path = find_main_tex(paper_dir, config)
    print(f"Parsing  {tex_path.relative_to(repo_root)}")

    raw = resolve_inputs(
        tex_path.read_text(encoding="utf-8"),
        tex_path.parent,
        tex_path,
    )

    macros = extract_macros(raw)
    if macros:
        # Expand only in the document body to avoid corrupting preamble definitions
        doc_start = raw.find(r"\begin{document}")
        if doc_start >= 0:
            raw = raw[:doc_start] + expand_macros(raw[doc_start:], macros)

    title = extract_title(raw, macros)
    abstract = extract_abstract(raw)
    keywords = extract_keywords(raw)
    # Version label: prefer the explicit semantic version in zenodo.json ("version": "1.1");
    # fall back to the git branch only for legacy configs that lack it.
    version = config.get("version") or get_git_branch(paper_dir)
    code_url = resolve_code_url(paper_dir, config)

    print(f"  Title:    {title}")
    print(f"  Abstract: {abstract[:90].replace(chr(10), ' ')}…")
    print(f"  Keywords: {keywords}")
    print(f"  Version:  {version or '(none)'}")
    if config.get("notes"):
        print(f"  Notes:    {config['notes']}")
    if code_url:
        print(f"  Code:     {code_url}")

    if args.dry_run:
        print("\n[Dry run] Stopping here — no upload performed.")
        return

    # ── Pre-deposit gate ───────────────────────────────────────────────────────
    # Import failures, runtime failures and malformed results all stop here,
    # before authentication or any Zenodo client/network operation.
    run_predeposit_checks(paper_dir, skip=args.skip_checks)

    # ── Find PDF ───────────────────────────────────────────────────────────────
    pdf_path = find_pdf(paper_dir)
    print(f"  PDF:      {pdf_path.relative_to(repo_root)}")

    # ── Auth ───────────────────────────────────────────────────────────────────
    token = os.environ.get("ZENODO_TOKEN")
    if not token:
        sys.exit("Error: ZENODO_TOKEN environment variable is not set")

    client = ZenodoClient(token, sandbox=args.sandbox)
    env_label = "sandbox" if args.sandbox else "production"
    zenodo_id = config.get("zenodo_id")

    # ── --update: metadata-only edit in place via legacy deposit API (same DOI) ─
    # Note: file replacement in place is not possible via the Zenodo REST API;
    # the file bucket remains locked for published records. Use new version for files.
    if args.update and zenodo_id:
        # zenodo_id is the concept_recid; resolve it to the latest published version's
        # recid (the edit action requires a version-specific deposit id).
        dep_id = client.resolve_latest_version_recid(int(zenodo_id))
        if dep_id != int(zenodo_id):
            print(f"\nConcept record {zenodo_id} → latest version {dep_id} [{env_label}]")
        print(f"Editing metadata of record {dep_id} in place [{env_label}]…")
        client.edit_deposition(dep_id)

        metadata = build_metadata(title, abstract, keywords, config.get("web_url", ""), version,
                                  publication_type=config.get("publication_type"),
                                  notes=config.get("notes"),
                                  code_url=code_url)
        # Zenodo's PUT replaces the whole metadata object, so an --update built only from the
        # LaTeX and zenodo.json would silently drop every field maintained elsewhere — release
        # notes set on the record are the usual casualty. Merge over the live metadata instead:
        # rebuilt fields win, fields this script does not manage survive untouched.
        live = (client.get_deposition(dep_id).get("metadata") or {})
        dropped = sorted(set(live) - set(metadata))
        metadata = {**live, **metadata}
        if dropped:
            print(f"  Preserved fields not managed by this script: {', '.join(dropped)}")
        print("Setting metadata…")
        client.set_metadata(dep_id, metadata)

        print("Publishing…")
        result = client.publish(dep_id)
        doi = result.get("doi") or config.get("doi", "")
        host = "sandbox.zenodo.org" if args.sandbox else "zenodo.org"
        print(f"\nUpdated! (metadata only — files unchanged)")
        print(f"  DOI:    {doi}")
        print(f"  Record: https://{host}/record/{dep_id}")
        return

    # ── New version or first publication via legacy deposit API ────────────────
    if zenodo_id:
        # zenodo_id is the concept_recid; resolve it to the latest published version's recid
        # (the newversion API requires a deposit ID, which is version-specific).
        latest_recid = client.resolve_latest_version_recid(int(zenodo_id))
        if latest_recid != int(zenodo_id):
            print(f"\nConcept record {zenodo_id} → latest version {latest_recid} [{env_label}]")
        print(f"New version of record {latest_recid} [{env_label}]…")
        dep = client.new_version(latest_recid)
        dep_id = dep["id"]
        for f in dep.get("files", []):
            client.delete_file(dep_id, f["id"])
            print(f"  Removed old file: {f['filename']}")
    else:
        print(f"\nNew deposition [{env_label}]…")
        dep = client.create_deposition()
        dep_id = dep["id"]

    print(f"  Deposition ID: {dep_id}")

    print(f"Uploading {pdf_path.name} …")
    client.upload_file(dep, pdf_path)

    metadata = build_metadata(title, abstract, keywords, config.get("web_url", ""), version,
                              publication_type=config.get("publication_type"),
                              notes=config.get("notes"),
                              code_url=code_url)
    print("Setting metadata…")
    client.set_metadata(dep_id, metadata)

    print("Publishing…")
    result = client.publish(dep_id)

    doi = result["doi"]
    rec_id = result["id"]
    concept_doi = result.get("conceptdoi") or result.get("metadata", {}).get("conceptdoi")
    concept_recid = result.get("conceptrecid") or result.get("metadata", {}).get("conceptrecid")
    host = "sandbox.zenodo.org" if args.sandbox else "zenodo.org"
    print(f"\nPublished!")
    print(f"  Version DOI:   {doi} (ephemeral, not stored)")
    print(f"  Concept DOI:   {concept_doi}")
    print(f"  Concept recid: {concept_recid}")
    print(f"  Record: https://{host}/record/{rec_id}")

    if not concept_doi or not concept_recid:
        raise RuntimeError(
            "Zenodo response did not include conceptdoi/conceptrecid; refusing to overwrite "
            "zenodo.json with version-specific identifiers. Inspect the publish response and "
            "update manually."
        )

    config["zenodo_id"] = int(concept_recid)
    config["doi"] = concept_doi
    config_path.write_text(
        json.dumps(config, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"  Saved zenodo_id + concept DOI → {config_path.relative_to(repo_root)}")

    # Archive the published PDF into the central pdfs/ store (systematic, every deposit).
    archive_pdf(repo_root, pdf_path, tex_path.stem, version, rec_id)

    if not args.no_cascade:
        bib_key = config.get("bib_key")
        if bib_key:
            print(f"\nDOI cascade ({bib_key} → {concept_doi})…")
            doi_cascade(repo_root, bib_key, concept_doi)
        else:
            print("\nNo bib_key in zenodo.json — skipping DOI cascade.")


if __name__ == "__main__":
    main()
