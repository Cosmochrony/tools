"""Statement-level dependency registry for the Cosmochrony corpus (pilot).

The papers carry the contracts; this tool only gathers them.
Annotations sit next to the statements they describe:

  LaTeX     \\claimnode{<id>}{key=value; key=value; ...}%     (the macro expands to nothing)
            \\claimretired{<old-id>}{by=<new-id>; reason=...}%
  Markdown  <!-- claimnode <id> | key=value; ... -->
  HTML      <!-- claimnode <id> | key=value; ... -->

Sources that are not annotated yet are anchored by reference from a stub file (path + regex),
so that their text is still fingerprinted without editing their repository.

Keys:
  kind       result | postulate | hypothesis | closure | posit | matching | identification | definition
             | convention | interpretation | summary | open | translation | attribution
  asserts    derived | conditional | postulated | supplied | posited | matched | interpretive | attributed | open
             | withdrawn
  statement  one-line paraphrase of the contract (part of the fingerprint)
  domain     validity domain (part of the fingerprint)
  sentences  number of sentences covered by the anchor (default: the whole paragraph)
  uses, assumes, identifies, normalises, summarises, translates, limited_by, cites
             comma-separated target ids, each optionally followed by [imported object or condition]
  omits      inherited hypotheses or limits a summary deliberately does not name: id[reason], or *[reason] for a
             pure pointer or a release note (the only two accepted blanket categories)

Conventions:
  - A premise of kind hypothesis has asserts=supplied: it is taken as given, whether or not it is established.
  - A node of kind open is a limit (something not established), never a premise. It may be stated
    (summarises) or bound the domain of a statement (limited_by); using or assuming it is an error.
    Limits are collected separately from hypotheses.
  - cites is a pointer: the summary delegates the statement of conditions to the cited statement, whose own gaps
    are reported there, not repeated at every pointer.
  - For a summary, the edges record what its text states. What it requires but does not state is computed (the
    closure minus what it names) and reported as "required but not stated"; it is not added as an edge.
  - An omission is part of the contract: omits (targets and reasons) is fingerprinted, so changing it makes the
    node's links suspect. No omission is silent: an omitted premise is still reported (as a note, with its reason),
    omits=* only lists its gaps as covered by the blanket, and omitting a result or something the node names is an
    error. Gaps behind a premise the node names are reported as "upstream" notes.
  - A gap reached through cites stays a warning ("delegated"): turning a link into a pointer does not resolve it.
  - Validations carry a level: technical (checked by the implementing agent or a script), author (confirmed by
    the author), review (confirmed by an independent review, with its reference). Every action is appended to the
    validation log; a held link can only be released with --release-hold and a note (or, once its link is gone,
    closed with close-hold).
  - identifies is an identity between two premises of the same kind (one per node): it lets naming one name the
    other. Any other use is an error and is ignored for disclosure, and a premise named only through an identity
    is reported as a note, so an identity can never silently discharge a gap.
  - The validation log is the source of truth: on every build validations.json is replayed from it, and a record
    whose compared fields the log does not produce is an error. The compared fields are the two fingerprints, the
    level, the hold and the review reference (so a hand-edited level, a removed hold or a changed reference is
    detected); by, note and date are informative and not compared. --review-ref must be an existing file.
  - A hold is a persistent obligation. Its reason starts with a debt code ("D-xxx: ...") that must be a row of the
    debts file on every build, not only when the hold is written. It is released one link at a time, with a stated
    reason. If its link disappears (annotation removed, edge type changed, consumer retired), the orphaned hold is
    an error, and no validation other than --hold is accepted until it is restored or closed with close-hold,
    which is logged with its reason: correction, consumer-retired, or replaced (the obligation moves to a current
    link held with the same debt code).
  - A gap once observed does not disappear without an explicit disposition. The gap ledger (config key
    gap_ledger, created once with build --init-ledger) is append-only and hash-chained (seq, prev); its chain is
    checked on every build. Each build appends what it observes: every computed disclosure gap of a summary (per
    consumer and premise, whatever its category) and every consumer that has validation records. A consumer that
    had validations or observed gaps and is no longer a statement (annotation removed, retired) is a WARN
    consumer-gone, with its old links, holds and gaps; an observed gap that is no longer computed (the premise or the
    summary reclassified, the text or annotation changed) is a WARN gap-vanished. Each stays until acknowledge
    records a decision (resolved-in-text, reclassified, annotation-corrected, removed, retired) with a reason, one
    gap or consumer per call. A gap that reappears is observed again. The ledger completes the computed alerts; it
    is not edited by hand, and an acknowledgement does not close a hold (close-hold does).
  - A contestation is never overwritten: revising one needs a reason, and its previous versions (with any
    pending re-examination) are kept in its history and shown in the report.
  - Stubs are pinned to a full commit sha that must exist in the repository (never a branch name).
  - What the pilot does and does not guarantee: it detects inconsistencies and ordinary bypasses (a record whose
    compared fields were hand-edited, an omission or identity that changes a contract, an alert that would vanish,
    a hold whose link disappears). It does not resist an
    operator who rewrites the evidence coherently: a forged log entry together with the matching validation
    record, or a rewritten git history, is not detectable. Levels are declared, not authenticated (--by and
    --level author are taken as given), and --review-ref is only checked to name an existing file, not that
    the file is a review of that link. Releasing holds one per call in a loop is possible; each release is logged.
    The contestations file and the debts file are plain files: a hand edit of them is not compared with a log.
    The gap ledger's head (seq and hash of its last line) is recorded in the validation log after every append
    (observation or acknowledgement), so a ledger that is emptied, cut, replaced or reverted is an error
    (gap-ledger-truncated), a missing ledger is never re-created once a head is recorded, and a configuration
    without gap_ledger is an error while validations or a log exist. While the validation log is missing, malformed
    or disagrees with the validation file (validation-log-*), nothing is appended to the ledger or the log and no
    recovery is accepted. A head entry needs seq >= 1 and a 16-hex head, or it is a malformed log entry. Detection
    is not reconstruction: observations that were never committed to version control cannot be recovered from git;
    the exact file must be restored from a backup, or their loss stays an open error. The pilot has no procedure
    to accept an irrecoverable loss: the ledger error then stays open and blocks every further ledger append,
    acknowledgement and head recovery (it does not block validate or close-hold, which write only the validation
    file and log), instead of erasing the gap silently.
    An interrupted write leaves the ledger ahead of its recorded head (gap-ledger-head-behind); it is recovered only
    by an explicit, logged record-ledger-head, never by a re-initialisation. A write interrupted mid-line leaves an
    incomplete last line (gap-ledger-partial-tail): when that line is a complete entry chained onto the previous
    one (at or beyond the recorded head), only the missing newline is added and the entry is kept; when it is not a
    complete entry and lies beyond the recorded head, only that line is removed, then rerun; when fewer complete
    entries remain than the recorded head, the ledger was cut and must be restored.
    A joint rollback of the ledger and the validation log is not detected, even when an ordinary git command
    causes it (git checkout -- ., git stash or git reset --hard on the directory that holds both), nor is a
    coordinated rewrite of both or of the git history. Commit the ledger and the log together after every
    operation that changes them (build, acknowledge, validate, close-hold, record-ledger-head): uncommitted
    observations can be lost.
    The reason of omits=*[...] is self-declared: the tool records it and does not judge it.
  - Known limits: the cites check is lexical (any \\ref, \\cite, "Section", "above" counts as a reference, even one
    pointing elsewhere), and markup that does not change the normalised text (e.g. <del>) does not change a
    fingerprint.
  - Concerns that are not dependencies (a tension between two statements, a reviewer's inference) are recorded in
    the contestations file, never as edges.
  - Stubs are pinned to a commit of their repository (fields repo, commit) and read from it, not from whatever
    branch is checked out; a working tree that differs from the pin is reported.

What the tool computes is traceability, not proof: the declared hypotheses a statement depends on, the consumers of
a statement, and the links whose two ends changed since a person last validated them. It does not check that an
implication is correct, that every hypothesis was declared, or that an identification is justified.
"""

import argparse
import datetime
import fnmatch
import glob
import hashlib
import json
import os
import re
import subprocess
import sys

EDGE_TYPES = ("uses", "assumes", "identifies", "normalises", "summarises", "translates", "limited_by", "cites")
PREMISE_EDGES = ("uses", "assumes", "identifies", "normalises")
# Edge types through which hypotheses are inherited (translation inherits from its original as well).
CLOSURE_EDGES = EDGE_TYPES
HYPOTHESIS_KINDS = {"postulate", "hypothesis", "closure", "posit", "matching", "identification"}
LIMIT_KINDS = {"open"}
# Ceiling order used by the overclaim check. Inputs (postulated, supplied, posited, matched) rank with
# conditional results: restating an input as conditional is not an overclaim, restating it as derived is.
STRENGTH = {"derived": 4, "conditional": 3, "postulated": 3, "supplied": 3, "posited": 3, "matched": 3,
            "interpretive": 1, "attributed": 1, "open": 0, "withdrawn": -1}
KINDS = {"result", "postulate", "hypothesis", "closure", "posit", "matching", "identification", "definition",
         "convention", "interpretation", "summary", "open", "translation", "attribution"}
LEVELS = ("technical", "author", "review")


def is_limit(node):
    """An open item, whatever its kind: never a premise."""
    return node["kind"] in LIMIT_KINDS or node["asserts"] == "open"
FP_KEYS = ("kind", "asserts", "statement", "domain")

TEX_RE = re.compile(r"\\claimnode\{([^{}]+)\}\{")
TEX_RETIRED_RE = re.compile(r"\\claimretired\{([^{}]+)\}\{")
COMMENT_RE = re.compile(r"<!--\s*claim(node|retired)\s+([^\s|]+)\s*\|(.*?)-->", re.S)


def read_braced(text, start):
    """Return (content, end) for the brace group whose opening brace is just before `start`."""
    depth, i = 1, start
    while i < len(text) and depth:
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
        i += 1
    return text[start:i - 1], i


def split_top(s, sep):
    """Split on `sep` outside square brackets."""
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out if x.strip()]


KEYS = ("kind", "asserts", "statement", "domain", "sentences", "omits") + EDGE_TYPES
FIELD_SEP = re.compile(r";\s*(?=(?:%s)\s*=)" % "|".join(KEYS))
RETIRED_FIELD_SEP = re.compile(r";\s*(?=(?:by|reason)\s*=)")


def parse_fields(body, retired=False):
    """Split at known keys for this annotation type; preserve semicolons in field values.

    Retirement keys must not split ordinary node prose such as ``statement=...; reason=...``.
    """
    fields = {}
    separator = RETIRED_FIELD_SEP if retired else FIELD_SEP
    for item in [x.strip() for x in separator.split(body.strip().rstrip(";")) if x.strip()]:
        if "=" not in item:
            raise ValueError("annotation field without '=': %r" % item)
        k, v = item.split("=", 1)
        fields.setdefault(k.strip(), []).append(re.sub(r"\s+", " ", v).strip())
    return fields


def parse_targets(values):
    out = []
    for v in values:
        for item in split_top(v, ","):
            m = re.match(r"^([^\[\]]+?)\s*(?:\[(.*)\])?$", item, re.S)
            if not m:
                raise ValueError("bad target: %r" % item)
            out.append((m.group(1).strip(), (m.group(2) or "").strip()))
    return out


def normalise_text(s, ftype):
    if ftype == "tex":
        s = re.sub(r"(?<!\\)%.*", "", s)
        s = re.sub(r"\\claim(node|retired)\{[^{}]*\}\{[^{}]*\}", "", s)
    else:
        s = COMMENT_RE.sub("", s)
        s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
        if ftype == "html":
            s = re.sub(r"<[^>]+>", " ", s)
        if ftype == "md":
            s = re.sub(r"^\s*[-*]\s+", "", s)
    return re.sub(r"\s+", " ", s).strip()


SENT_END = re.compile(r"[.!?](\}|\)|\$|'')*\s*$")


def span_lines(lines, idx, ftype, sentences, end=None, tail=""):
    """Lines covered by an anchor that starts on line `idx` and ends on line `end`."""
    end = idx if end is None else end
    if ftype == "tex":
        # The anchor may be inside a paragraph: by default take the whole paragraph around it.
        if sentences is None:
            a = idx
            while a > 0 and lines[a - 1].strip():
                a -= 1
            b = idx
            while b + 1 < len(lines) and lines[b + 1].strip():
                b += 1
            return lines[a:b + 1]
        out, n, j = [], 0, end + 1
        while j < len(lines) and n < sentences:
            if not lines[j].strip():
                break
            out.append(lines[j])
            if SENT_END.search(re.sub(r"(?<!\\)%.*", "", lines[j]).rstrip()):
                n += 1
            j += 1
        return out
    # Markdown: a comment indented inside a list item, after its text, covers that item.
    if ftype == "md" and idx > 0 and lines[idx][:1] in (" ", "\t") and lines[idx - 1].strip():
        a = idx - 1
        while a > 0 and not re.match(r"^\s*[-*] ", lines[a]) and lines[a - 1].strip():
            a -= 1
        return lines[a:idx]
    # Markdown / HTML: the block that follows the comment, starting with what follows it on its last line.
    out, j = ([tail] if tail.strip() else []), end + 1
    first = not tail.strip()
    while j < len(lines):
        ln = lines[j]
        if not first and (not ln.strip() or re.match(r"^\s*([-*] |#)", ln) or "claimnode" in ln):
            break
        out.append(ln)
        if ftype == "html" and re.search(r"</(p|li|div)>", ln):
            break
        first = False
        j += 1
    return out


def fingerprint(node, scheme=2):
    payload = {
        "text": node["text"],
        "fields": {k: node.get(k, "") for k in FP_KEYS},
        "edges": sorted([e["type"], e["target"], e["object"]] for e in node["edges"]),
    }
    # Scheme 2: the omissions and their reasons are part of the contract (added only when present, so nodes
    # without omissions keep their scheme-1 fingerprint).
    if scheme >= 2 and node.get("omits"):
        payload["omits"] = sorted([t, r] for t, r in node["omits"])
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def make_node(nid, fields, text, location, origin):
    def one(k):
        v = fields.get(k)
        return v[0] if v else ""
    node = {"id": nid, "kind": one("kind"), "asserts": one("asserts"), "statement": one("statement"),
            "domain": one("domain"), "location": location, "origin": origin, "text": text, "edges": [],
            "omits": parse_targets(fields.get("omits", []))}
    for et in EDGE_TYPES:
        for tgt, obj in parse_targets(fields.get(et, [])):
            node["edges"].append({"type": et, "target": tgt, "object": obj})
    node["fp"] = fingerprint(node)
    return node


def scan_file(path, rel, ftype, nodes, retired, problems):
    with open(path, encoding="utf-8") as fh:
        content = fh.read()
    lines = content.split("\n")
    line_of = lambda pos: content.count("\n", 0, pos)
    found = []
    if ftype == "tex":
        for rx, what in ((TEX_RE, "node"), (TEX_RETIRED_RE, "retired")):
            for m in rx.finditer(content):
                body, stop = read_braced(content, m.end())
                found.append((what, m.group(1).strip(), body, line_of(m.start()), line_of(stop)))
    else:
        for m in COMMENT_RE.finditer(content):
            found.append(("node" if m.group(1) == "node" else "retired", m.group(2).strip(), m.group(3),
                          line_of(m.start()), line_of(m.end()), content[m.end():].split("\n", 1)[0]))
    for item in found:
        what, nid, body, ln, ln_end = item[:5]
        tail = item[5] if len(item) > 5 else ""
        try:
            fields = parse_fields(body, retired=what == "retired")
        except ValueError as exc:
            problems.append(("ERROR", "parse", nid, "%s:%d %s" % (rel, ln + 1, exc)))
            continue
        loc = "%s:%d" % (rel, ln + 1)
        if what == "retired":
            retired[nid] = {"by": (fields.get("by") or [""])[0], "reason": (fields.get("reason") or [""])[0],
                            "location": loc}
            continue
        sentences = int(fields["sentences"][0]) if "sentences" in fields else None
        text = normalise_text("\n".join(span_lines(lines, ln, ftype, sentences, ln_end, tail)), ftype)
        if nid in nodes:
            problems.append(("ERROR", "duplicate-id", nid, "%s and %s" % (nodes[nid]["location"], loc)))
            continue
        nodes[nid] = make_node(nid, fields, text, loc, "annotation")


def load_stubs(cfg, root, nodes, problems, stub_mode="pinned"):
    path = cfg.get("stubs")
    if not path:
        return
    with open(path, encoding="utf-8") as fh:
        stubs = json.load(fh)
    def span_of(content):
        lines = content.split("\n")
        hits = [i for i, ln in enumerate(lines) if re.search(st["anchor"], ln)]
        if len(hits) != 1:
            return None, len(hits)
        i = hits[0]
        # The anchor line itself starts the span.
        return (normalise_text("\n".join(span_lines(lines, i, "tex", st.get("sentences", 1), i - 1)), "tex"), i), 1

    for st in stubs:
        repo, commit = st.get("repo"), st.get("commit")
        worktree = os.path.join(root, st["source"])
        if stub_mode == "pinned" or commit:
            if not (repo and commit and re.fullmatch(r"[0-9a-f]{40}", commit)):
                problems.append(("ERROR", "stub-pin-not-sha", st["id"], "pin %r is not a full commit sha" % commit))
                continue
        if stub_mode == "pinned":
            ok = subprocess.run(["git", "-C", os.path.join(root, repo), "cat-file", "-e", commit + "^{commit}"],
                                capture_output=True).returncode == 0
            if not ok:
                problems.append(("ERROR", "stub-pin-missing", st["id"], "commit %s not in %s" % (commit, repo)))
                continue
            rel = os.path.relpath(st["source"], repo)
            try:
                content = subprocess.run(["git", "-C", os.path.join(root, repo), "show", "%s:%s" % (commit, rel)],
                                         check=True, capture_output=True, text=True).stdout
            except (subprocess.CalledProcessError, OSError) as exc:
                problems.append(("ERROR", "stub-source", st["id"], "cannot read %s at %s: %s" % (rel, commit, exc)))
                continue
        else:
            try:
                with open(worktree, encoding="utf-8") as fh:
                    content = fh.read()
            except OSError as exc:
                problems.append(("ERROR", "stub-source", st["id"], str(exc)))
                continue
        got, nhits = span_of(content)
        if not got:
            problems.append(("ERROR", "stub-anchor", st["id"],
                             "anchor matched %d lines in %s (needs exactly 1)" % (nhits, st["source"])))
            continue
        text, i = got
        if stub_mode == "pinned":
            try:
                with open(worktree, encoding="utf-8") as fh:
                    wt, _ = span_of(fh.read())
                if not wt or wt[0] != text:
                    problems.append(("WARN", "stub-worktree-differs", st["id"],
                                     "the checked-out %s differs from the pin %s on this span" % (st["source"],
                                                                                                commit[:7])))
            except OSError:
                problems.append(("WARN", "stub-worktree-missing", st["id"],
                                 "the checked-out %s is missing; the pin %s is read" % (st["source"], commit[:7])))
        fields = {k: [v] for k, v in st.items() if k in FP_KEYS}
        for et in EDGE_TYPES + ("omits",):
            if et in st:
                fields[et] = [st[et]]
        loc = "%s@%s:%d" % (st["source"], (commit or "worktree")[:7], i + 1) if stub_mode == "pinned" else \
            "%s:%d" % (st["source"], i + 1)
        nodes[st["id"]] = make_node(st["id"], fields, text, loc, "stub")


def build(cfg, root, stub_mode="pinned"):
    nodes, retired, problems = {}, {}, []
    files = []
    for src in cfg["sources"]:
        for path in sorted(glob.glob(os.path.join(root, src["glob"]), recursive=True)):
            rel = os.path.relpath(path, root)
            if any(fnmatch.fnmatch(rel, ex) for ex in src.get("exclude", [])):
                continue
            files.append(rel)
            scan_file(path, rel, src["type"], nodes, retired, problems)
    load_stubs(cfg, root, nodes, problems, stub_mode)
    return nodes, retired, problems, files


def reachable(nodes, nid):
    seen, stack = set(), [nid]
    while stack:
        for e in nodes[stack.pop()]["edges"]:
            t = e["target"]
            if t in nodes and t not in seen:
                seen.add(t)
                stack.append(t)
    seen.discard(nid)
    return seen


def hypothesis_closure(nodes, nid):
    """Declared premises reachable from `nid` (traceability, not proof)."""
    return {t for t in reachable(nodes, nid) if nodes[t]["kind"] in HYPOTHESIS_KINDS and not is_limit(nodes[t])}


def limit_closure(nodes, nid):
    """Declared limits (open items) reachable from `nid`; they are not premises."""
    return {t for t in reachable(nodes, nid) if is_limit(nodes[t])}


def valid_identity(nodes, a, e):
    """An identity holds only between two premises of the same kind."""
    t = nodes.get(e["target"])
    return (e["type"] == "identifies" and t is not None and nodes[a]["kind"] in HYPOTHESIS_KINDS
            and not is_limit(nodes[a]) and not is_limit(t) and t["kind"] == nodes[a]["kind"])


def identity_closure(nodes, ids):
    """Close a set of ids under valid 'identifies' links, in both directions."""
    ids, grew = set(ids), True
    while grew:
        grew = False
        for a, m in nodes.items():
            for e in m["edges"]:
                pair = {a, e["target"]}
                if valid_identity(nodes, a, e) and pair & ids and not pair <= ids:
                    ids |= pair
                    grew = True
    return ids


def disclosure_gaps(nodes, nid):
    """Every premise or limit a summary (or interpretation) requires, with how its text accounts for it.

    Returns a list of (target, category, detail). Categories:
      undisclosed, undisclosed-limit  required, not stated, not omitted (warning)
      delegated                       reached through cites: the pointer does not state it (warning)
      omitted, omitted-blanket        explicitly omitted, with the reason / covered by omits=* (note)
      upstream                        behind a premise the node names or omits (note)
    The walk goes through everything (named premises included), so nothing is dropped; only the category varies.
    """
    n = nodes[nid]
    direct = {e["target"] for e in n["edges"] if e["type"] != "cites"}
    named = identity_closure(nodes, direct)
    reasons = {t: r for t, r in n["omits"]}
    blanket = reasons.get("*")
    omitted = identity_closure(nodes, {t for t in reasons if t != "*"})
    out, seen = [], set()
    stack = [(e["target"], e["type"] == "cites", False, e["target"] if e["type"] == "cites" else None)
             for e in n["edges"]]
    while stack:
        t, via_cites, behind, cited = stack.pop()
        if t not in nodes or (t, via_cites, behind) in seen:
            continue
        seen.add((t, via_cites, behind))
        m = nodes[t]
        premise = m["kind"] in HYPOTHESIS_KINDS or is_limit(m)
        child_behind = behind
        if premise and t not in named:
            if t in omitted:
                out.append((t, "omitted", reasons.get(t) or next((r for x, r in n["omits"]
                                                                  if t in identity_closure(nodes, {x})), "")))
                child_behind = True
            elif behind:
                out.append((t, "upstream", "behind a premise the text names or omits"))
            elif via_cites:
                out.append((t, "delegated", "through cites of %s" % cited))
            elif blanket is not None:
                out.append((t, "omitted-blanket", blanket))
            else:
                out.append((t, "undisclosed-limit" if is_limit(m) else "undisclosed", ""))
        elif premise and t not in direct:
            out.append((t, "identity", "named only through an identity"))
        # Everything upstream of a premise is secondary to it (reported as upstream when it is not stated), and a
        # premise citing its own source is not a pointer of the statement under check.
        if premise:
            child_behind = True
        for e in m["edges"]:
            ptr = e["type"] == "cites" and not premise
            stack.append((e["target"], via_cites or ptr, child_behind,
                          cited or (e["target"] if ptr else None)))
    # One entry per target, the most severe category wins.
    rank = {"undisclosed": 0, "undisclosed-limit": 0, "delegated": 1, "omitted-blanket": 2, "omitted": 3,
            "identity": 4, "upstream": 5}
    best = {}
    for t, cat, det in out:
        if t not in best or rank[cat] < rank[best[t][0]]:
            best[t] = (cat, det)
    return sorted((t, c, d) for t, (c, d) in best.items())


def find_cycles(nodes):
    color, cycles = {}, []

    def visit(n, stack):
        color[n] = 1
        for e in nodes[n]["edges"]:
            t = e["target"]
            if t not in nodes:
                continue
            if color.get(t) == 1:
                cycles.append(stack[stack.index(t):] + [t])
            elif not color.get(t):
                visit(t, stack + [t])
        color[n] = 2

    for n in nodes:
        if not color.get(n):
            visit(n, [n])
    return cycles


def check(nodes, retired, problems, gaps_out=None):
    for nid, n in nodes.items():
        for e in n["edges"]:
            t = e["target"]
            if t in retired:
                problems.append(("ERROR", "retired-target", nid,
                                 "%s %s, retired (%s); replaced by %s" % (e["type"], t, retired[t]["reason"],
                                                                         retired[t]["by"] or "nothing")))
            elif t not in nodes:
                problems.append(("ERROR", "dangling", nid, "%s %s: unknown id" % (e["type"], t)))
            elif nodes[t]["asserts"] == "withdrawn" and n["asserts"] != "withdrawn":
                problems.append(("ERROR", "withdrawn-target", nid, "%s %s, which is withdrawn" % (e["type"], t)))
            elif is_limit(nodes[t]) and e["type"] in PREMISE_EDGES:
                problems.append(("ERROR", "open-as-premise", nid,
                                 "%s %s, an open item: a limit cannot be used as a premise (state it with "
                                 "summarises or bound the domain with limited_by)" % (e["type"], t)))
        if n["kind"] not in KINDS:
            problems.append(("ERROR", "kind", nid, "unknown kind %r" % n["kind"]))
        if n["kind"] == "hypothesis" and n["asserts"] != "supplied":
            problems.append(("ERROR", "hypothesis-status", nid, "a hypothesis is a supplied premise (asserts=supplied); "
                             "an item that is not established is kind=open"))
        if any(e["type"] == "cites" for e in n["edges"]) and not re.search(r"\\ref\{|\\cite\{|Section|Appendix|"
                                                                          r"(those|these) conditions|above",
                                                                          n["text"]):
            problems.append(("ERROR", "cites-without-reference", nid,
                             "cites a statement but its text contains no reference (\\ref, \\cite, Section)"))
        idents = [e for e in n["edges"] if e["type"] == "identifies"]
        for e in idents:
            if e["target"] in nodes and not valid_identity(nodes, nid, e):
                problems.append(("ERROR", "identity-kind", nid, "identifies %s: an identity must join two premises "
                                 "of the same kind (here %s and %s); it is ignored" % (
                                     e["target"], n["kind"], nodes[e["target"]]["kind"])))
        if len(idents) > 1:
            problems.append(("ERROR", "identity-multiple", nid, "more than one identifies edge"))
        names = {e["target"] for e in n["edges"]}
        for t, r in n["omits"]:
            if t != "*" and t not in nodes:
                problems.append(("ERROR", "omits-unknown", nid, "omits %s: unknown id" % t))
                continue
            if t == "*":
                if not re.match(r"(release note|pointer)\b", r):
                    problems.append(("ERROR", "blanket-omit-reason", nid,
                                     "omits=* is accepted only for a release note or a pointer, not %r" % r))
                elif r.startswith("pointer") and any(e["type"] != "cites" for e in n["edges"]):
                    problems.append(("ERROR", "blanket-omit-reason", nid,
                                     "omits=*[pointer] on a node that does more than cite"))
            elif t in names:
                problems.append(("ERROR", "omits-invalid", nid, "omits %s, which its own text names" % t))
            elif t in nodes and not (nodes[t]["kind"] in HYPOTHESIS_KINDS or is_limit(nodes[t])):
                problems.append(("ERROR", "omits-invalid", nid,
                                 "omits %s, a %s: only premises or limits can be omitted, never a restated result"
                                 % (t, nodes[t]["kind"])))
            elif not r:
                problems.append(("ERROR", "omits-invalid", nid, "omits %s without a reason" % t))
        if n["asserts"] not in STRENGTH:
            problems.append(("ERROR", "asserts", nid, "unknown asserts %r" % n["asserts"]))
    for cyc in find_cycles(nodes):
        problems.append(("ERROR", "cycle", cyc[0], " -> ".join(cyc)))
    closures = {nid: sorted(hypothesis_closure(nodes, nid)) for nid in nodes}
    limits = {nid: sorted(limit_closure(nodes, nid)) for nid in nodes}
    for nid, n in nodes.items():
        hyp = closures[nid]
        if n["asserts"] == "derived" and hyp:
            problems.append(("ERROR", "overclaim", nid,
                             "asserts 'derived' but depends on declared hypotheses: " + ", ".join(hyp)))
        for e in n["edges"]:
            t = nodes.get(e["target"])
            # The per-link ceiling applies to restated results; naming an input or an open item is a disclosure,
            # and a summary that asserts 'derived' over an input is caught by the closure test above.
            if (e["type"] == "summarises" and t and t["kind"] not in HYPOTHESIS_KINDS | LIMIT_KINDS
                    and STRENGTH.get(n["asserts"], 0) > STRENGTH.get(t["asserts"], 0)):
                problems.append(("ERROR", "overclaim", nid, "asserts %r, stronger than the %r of %s, which it "
                                 "summarises" % (n["asserts"], t["asserts"], t["id"])))
        if n["kind"] in ("summary", "interpretation"):
            gaps = disclosure_gaps(nodes, nid)
            if gaps_out is not None:
                gaps_out[nid] = {t: c for t, c, _ in gaps}
            for cat in ("undisclosed", "undisclosed-limit", "delegated"):
                items = [t for t, c, _ in gaps if c == cat]
                if items:
                    label = {"undisclosed": "requires hypotheses its text does not state, with no explicit omission",
                             "undisclosed-limit": "inherits limits its text does not state, with no explicit "
                                                  "omission",
                             "delegated": "requires, through a pointer, what its text does not state"}[cat]
                    problems.append(("WARN", cat, nid, label + ": " + ", ".join(items)))
            for cat in ("omitted", "omitted-blanket", "identity", "upstream"):
                items = ["%s%s" % (t, " [%s]" % d if d and cat != "upstream" else "") for t, c, d in gaps if c == cat]
                if items:
                    problems.append(("NOTE", cat, nid, "%s: %s" % ({"omitted": "explicitly omitted",
                                                                    "omitted-blanket": "covered by omits=*",
                                                                    "identity": "named only through an identity",
                                                                    "upstream": "behind a named or omitted premise"}
                                                                   [cat], ", ".join(items))))
    return closures, limits


def edge_key(nid, e):
    return "%s|%s|%s" % (nid, e["type"], e["target"])


def impact(nodes, validations):
    """Edge states against persistent validations, and transitive degrees of impact."""
    states = {}
    for nid, n in nodes.items():
        for e in n["edges"]:
            t = nodes.get(e["target"])
            if not t:
                continue
            k = edge_key(nid, e)
            v = validations.get(k)
            if not v:
                st = "unvalidated"
            elif v.get("hold") and v["consumer_fp"] == n["fp"] and v["target_fp"] == t["fp"]:
                st = "held: " + v["hold"]
            elif v["consumer_fp"] == n["fp"] and v["target_fp"] == t["fp"]:
                st = "valid"
            elif v["target_fp"] != t["fp"] and v["consumer_fp"] != n["fp"]:
                st = "suspect: both ends changed"
            elif v["target_fp"] != t["fp"]:
                st = "suspect: source changed"
            else:
                st = "suspect: consumer changed"
            states[k] = st
    # Degree 1: consumers of a suspect or unvalidated edge. Degree k+1: consumers (through valid edges) of degree k.
    consumers = {}
    for nid, n in nodes.items():
        for e in n["edges"]:
            consumers.setdefault(e["target"], []).append(nid)
    degree = {}
    # A held link is a known, recorded gap: it stays reported but does not re-seed the impact on every build.
    frontier = sorted({k.split("|")[0] for k, st in states.items() if st != "valid" and not st.startswith("held")})
    for nid in frontier:
        degree[nid] = 1
    d = 1
    while frontier:
        nxt = []
        for nid in frontier:
            for c in consumers.get(nid, []):
                if c not in degree:
                    degree[c] = d + 1
                    nxt.append(c)
        frontier, d = nxt, d + 1
    return states, degree


FIELDS = ("consumer_fp", "target_fp", "level", "hold", "review_ref")
LOG_ACTIONS = {"validate", "hold", "release-hold", "import-level", "checkpoint", "migrate-fp", "close-hold"}
HEAD_ACTION = "ledger-head"
HEAD_RE = re.compile(r"[0-9a-f]{16}")


def valid_head_entry(e):
    """A ledger-head entry of the validation log is well formed only with seq >= 1 and a 16-hex head (R9-4)."""
    return isinstance(e.get("seq"), int) and not isinstance(e.get("seq"), bool) and e["seq"] >= 1 \
        and isinstance(e.get("head"), str) and bool(HEAD_RE.fullmatch(e["head"]))


def replay_log(path):
    """Validation records as the append-only log produces them. Fingerprints set by a migration entry that did not
    record them are unknown (None) until a later entry records them."""
    state = {}
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            if not ln.strip():
                continue
            try:
                e = json.loads(ln)
            except ValueError:
                e = None
            if isinstance(e, dict) and e.get("action") == HEAD_ACTION:
                if not valid_head_entry(e):
                    state.setdefault("<malformed log entries>", {"malformed": 0})["malformed"] += 1
                continue
            ok = isinstance(e, dict) and isinstance(e.get("link"), str) and e["link"].count("|") == 2 \
                and e.get("action") in LOG_ACTIONS and (e.get("action") == "migrate-fp" or all(
                    isinstance(e.get(f), str) for f in ("consumer_fp", "target_fp", "level")))
            if not ok:
                state.setdefault("<malformed log entries>", {"malformed": 0})["malformed"] += 1
                continue
            k, act = e["link"], e["action"]
            if act in ("validate", "hold", "release-hold", "import-level", "checkpoint"):
                state[k] = {"consumer_fp": e.get("consumer_fp"), "target_fp": e.get("target_fp"),
                            "level": e.get("level"), "hold": e.get("hold") or "",
                            "review_ref": e.get("review_ref") or ""}
            elif act == "migrate-fp":
                rec = state.setdefault(k, {})
                rec["consumer_fp"], rec["target_fp"] = e.get("consumer_fp"), e.get("target_fp")
            elif act == "close-hold":
                state.pop(k, None)
    return state


def closed_holds(path):
    """The close-hold entries of the log (orphaned holds closed explicitly, with their reason)."""
    out = []
    if not path or not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("action") == "close-hold":
                out.append(e)
    return out


HOLD_CODE_RE = re.compile(r"(D-[A-Za-z0-9-]+): (.*)$", re.S)
CLOSE_REASONS = ("correction", "consumer-retired", "replaced")


def log_mismatches(validations, path):
    """Records of validations.json that the log does not produce (hand edits), and the reverse."""
    state = replay_log(path)
    if state is None:
        return None
    bad = []
    if "<malformed log entries>" in state:
        bad.append(("<log>", "%d malformed entries" % state.pop("<malformed log entries>")["malformed"]))
    for k in sorted(set(state) | set(validations)):
        a, b = state.get(k), validations.get(k)
        if a is None or b is None:
            bad.append((k, "only in the %s" % ("log" if b is None else "validation file")))
            continue
        for f in FIELDS:
            va = a.get(f, "" if f in ("hold", "review_ref") else None)
            vb = b.get(f) or ("" if f in ("hold", "review_ref") else None)
            if va is None and f in ("consumer_fp", "target_fp"):
                bad.append((k, "%s not recorded in the log" % f))
            elif va != vb:
                bad.append((k, "%s differs from the log" % f))
    return bad


def known_debt_codes(cfg):
    """Debt codes listed as rows of the debts file (config key debts_file), or None when there is none."""
    path = cfg.get("debts_file")
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return set(re.findall(r"^\| (D-[A-Za-z0-9-]+) \|", fh.read(), re.M))


LEDGER_ACTIONS = {"observe", "observe-consumer", "acknowledge"}
ACK_DECISIONS = ("resolved-in-text", "reclassified", "annotation-corrected", "removed", "retired")


def line_hash(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def replay_ledger(path):
    """Replay the gap ledger: an append-only, hash-chained record of the gaps and consumers observed by the
    builds, and of the explicit dispositions taken when they disappear.

    Returns (state, problems, last) where state holds the active observed gaps {(consumer, gap): entry}, the
    observed consumers {consumer: entry}, the acknowledged dispositions, and last is (seq, hash) of the last line.
    The ledger is not an edited registry: observations are appended by build, dispositions by acknowledge."""
    state = {"gaps": {}, "consumers": {}, "acks": [], "acked_gone": set()}
    bad, seq, prev = [], 0, ""
    with open(path, encoding="utf-8") as fh:
        raw_lines = [ln.rstrip("\n") for ln in fh if ln.strip()]
    for raw in raw_lines:
        seq += 1
        try:
            e = json.loads(raw)
        except ValueError:
            e = None
        if not isinstance(e, dict) or e.get("action") not in LEDGER_ACTIONS or not isinstance(e.get("consumer"), str):
            bad.append("line %d is not a valid ledger entry" % seq)
            prev = line_hash(raw)
            continue
        if e.get("seq") != seq or e.get("prev") != prev:
            bad.append("line %d breaks the chain (seq or prev hash differs: an entry was edited, removed or "
                       "reordered)" % seq)
        prev = line_hash(raw)
        c, act = e["consumer"], e["action"]
        if act == "observe":
            if not isinstance(e.get("gap"), str):
                bad.append("line %d: observe without a gap" % seq)
                continue
            state["gaps"][(c, e["gap"])] = e
        elif act == "observe-consumer":
            state["consumers"][c] = e
            state["acked_gone"].discard(c)
        else:
            if e.get("decision") not in ACK_DECISIONS or len(re.sub(r"\s", "", e.get("reason") or "")) < 30 \
                    or not e.get("by"):
                bad.append("line %d: acknowledgement without a known decision, a reason of 30 non-blank "
                           "characters, or its author" % seq)
                continue
            if e.get("gone"):
                state["consumers"].pop(c, None)
                state["acked_gone"].add(c)
                for k in [k for k in state["gaps"] if k[0] == c]:
                    state["gaps"].pop(k)
            else:
                if (c, e.get("gap")) not in state["gaps"]:
                    bad.append("line %d: acknowledges gap %s of %s, not observed" % (seq, e.get("gap"), c))
                state["gaps"].pop((c, e.get("gap")), None)
            state["acks"].append(e)
    return state, bad, (seq, prev)


def ledger_findings(state, nodes, retired, gaps_now, validations):
    """Consumers that disappeared and observed gaps that are no longer computed, both pending a disposition."""
    gone = {}
    # A consumer is known by its observation, its validation records or its observed gaps (R7-1).
    known = set(state["consumers"]) | ({k.split("|")[0] for k in validations} - state["acked_gone"]) \
        | {c for (c, _) in state["gaps"]}
    for c in sorted(known):
        if c in nodes:
            continue
        links = sorted(k for k in validations if k.split("|")[0] == c)
        if c in state["consumers"]:
            links = sorted(set(links) | set(state["consumers"][c].get("links", [])))
        gone[c] = {"retired": retired.get(c), "links": links,
                   "holds": sorted("%s (%s)" % (k, validations[k]["hold"]) for k in links
                                   if validations.get(k, {}).get("hold")),
                   "gaps": sorted(g for (cc, g) in state["gaps"] if cc == c)}
    vanished = sorted((c, g) for (c, g) in state["gaps"] if c in nodes and g not in gaps_now.get(c, {}))
    return gone, vanished


def ledger_new_entries(state, last, nodes, gaps_now, validations):
    """Observations a build appends: gaps computed now and not active, consumers with validations not observed."""
    out = []
    for c in sorted(gaps_now):
        for g in sorted(gaps_now[c]):
            if (c, g) not in state["gaps"]:
                out.append({"action": "observe", "consumer": c, "gap": g, "category": gaps_now[c][g],
                            "location": nodes[c]["location"]})
    with_vals = {k.split("|")[0] for k in validations}
    for c in sorted(with_vals & set(nodes)):
        if c not in state["consumers"]:
            out.append({"action": "observe-consumer", "consumer": c, "location": nodes[c]["location"],
                        "kind": nodes[c]["kind"], "links": sorted(k for k in validations if k.split("|")[0] == c)})
    return out


def append_ledger(path, last, entries, stamp):
    seq, prev = last
    with open(path, "a", encoding="utf-8") as fh:
        for e in entries:
            seq += 1
            e = {"seq": seq, "prev": prev, "time": stamp} | e
            raw = json.dumps(e, ensure_ascii=False, sort_keys=True)
            fh.write(raw + "\n")
            prev = line_hash(raw)
    return seq, prev


def log_path_of(cfg):
    return cfg.get("validation_log") or os.path.splitext(cfg["validations"])[0] + "-log.jsonl"


def recorded_head(log_path):
    """The last ledger head (seq, head) recorded in the validation log, or None."""
    head = None
    if log_path and os.path.exists(log_path):
        with open(log_path, encoding="utf-8") as fh:
            for ln in fh:
                try:
                    e = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("action") == HEAD_ACTION and valid_head_entry(e):
                    head = (e["seq"], e["head"])
    return head


def record_head(log_path, seq, head, by, cause, reason=""):
    """Anchor the ledger head in the validation log; written after the ledger, so an interruption leaves the ledger
    ahead of its recorded head (detected, recovered with record-ledger-head), never behind."""
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"time": datetime.datetime.now().isoformat(timespec="seconds"), "action": HEAD_ACTION,
                             "seq": seq, "head": head, "by": by, "cause": cause, "reason": reason},
                            ensure_ascii=False) + "\n")


def ledger_hashes(path):
    with open(path, encoding="utf-8") as fh:
        return [line_hash(ln.rstrip("\n")) for ln in fh if ln.strip()]


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default


def run(cfg_path, root_override=None, validations_override=None, stub_mode="pinned"):
    with open(cfg_path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    base = os.path.dirname(os.path.abspath(cfg_path))
    for k in ("stubs", "validations", "out_dir", "contestations", "validation_log", "debts_file", "gap_ledger"):
        if cfg.get(k):
            cfg[k] = os.path.join(base, cfg[k])
    root = root_override or cfg["root"]
    nodes, retired, problems, files = build(cfg, root, stub_mode)
    gaps_now = {}
    closures, limits = check(nodes, retired, problems, gaps_now)
    validations = validations_override if validations_override is not None else load_json(cfg["validations"], {})
    states, degree = impact(nodes, validations)
    orphans = sorted(k for k in validations if k not in states)
    # A hold is a persistent obligation: it survives the disappearance of its link (annotation removed, edge type
    # changed, consumer retired) and its debt code must stay registered.
    orphan_holds = sorted(k for k in orphans if validations[k].get("hold"))
    for k in orphan_holds:
        problems.append(("ERROR", "orphaned-hold", k, "held link no longer exists (annotation, edge or consumer "
                         "gone); its gap stays open (%s): restore the link, or close it with close-hold"
                         % validations[k]["hold"]))
    codes = known_debt_codes(cfg)
    if cfg.get("debts_file") and codes is None:
        problems.append(("ERROR", "debts-file-missing", "debts", "configured debts file %s not found"
                         % cfg["debts_file"]))
    for k, rec in sorted(validations.items()):
        if not rec.get("hold"):
            continue
        m = HOLD_CODE_RE.match(rec["hold"])
        if not m:
            problems.append(("ERROR", "hold-without-debt-code", k, "hold reason does not start with a debt code"))
        elif codes is not None and m.group(1) not in codes:
            problems.append(("ERROR", "hold-unknown-debt", k, "debt code %s is not (or no longer) a row of %s"
                             % (m.group(1), os.path.basename(cfg["debts_file"]))))
    log_path = log_path_of(cfg)
    closed = closed_holds(log_path) if validations_override is None else []
    if validations_override is None:
        mism = log_mismatches(validations, log_path)
        if mism is None and validations:
            problems.append(("ERROR", "validation-log-missing", "validations", "validations exist without a log"))
        for k, why in (mism or []):
            problems.append(("ERROR", "validation-log-mismatch", k, why))
    ledger = {"configured": bool(cfg.get("gap_ledger")), "gone": {}, "vanished": [], "acks": [], "new": [],
              "last": (0, ""), "ok": False}
    rec_head = recorded_head(log_path) if validations_override is None else None
    ledger["recorded_head"] = rec_head
    if validations_override is None and not cfg.get("gap_ledger") and (
            validations or rec_head or (os.path.exists(log_path) and os.path.getsize(log_path))):
        problems.append(("ERROR", "gap-ledger-unconfigured", "ledger", "validations or a validation log exist but no "
                         "gap_ledger is configured: observed gaps and pending dispositions would be ignored"))
    if cfg.get("gap_ledger") and validations_override is None:
        lp = cfg["gap_ledger"]
        if not os.path.exists(lp):
            problems.append(("ERROR", "gap-ledger-missing", "ledger", (
                "gap ledger %s not found, while its head (seq %d) is recorded in the validation log: restore the exact "
                "file from version control or a backup (it is never re-created)" % (lp, rec_head[0])) if rec_head
                else "configured gap ledger %s not found; create it once with build --init-ledger" % lp))
        else:
            lstate, lbad, last = replay_ledger(lp)
            for why in lbad:
                problems.append(("ERROR", "gap-ledger-inconsistent", "ledger", why))
            hashes = ledger_hashes(lp)
            with open(lp, encoding="utf-8") as fh:
                content = fh.read()
            if content and not content.endswith("\n"):
                done = [ln for ln in content.split("\n")[:-1] if ln.strip()]
                complete, tail = len(done), content.split("\n")[-1]
                try:
                    te = json.loads(tail)
                except ValueError:
                    te = None
                # A complete entry that chains onto the previous line and lacks only its newline (an append
                # interrupted just before the newline) is kept, wherever it lies (R10-1, R11-1).
                chained = isinstance(te, dict) and te.get("action") in LEDGER_ACTIONS \
                    and te.get("seq") == complete + 1 and te.get("prev") == (line_hash(done[-1]) if done else "")
                lbad.append("partial tail")
                if chained and (rec_head is None or complete + 1 >= rec_head[0]):
                    problems.append(("ERROR", "gap-ledger-partial-tail", "ledger", "the ledger's last line (entry "
                                     "%d) is a complete, chained entry without its final newline: add only the "
                                     "missing newline at the end of the file; do not remove that line%s"
                                     % (complete + 1, "" if rec_head and complete + 1 == rec_head[0] else
                                        "; then check it and record the head with record-ledger-head")))
                elif rec_head is None or complete >= rec_head[0]:
                    problems.append(("ERROR", "gap-ledger-partial-tail", "ledger", "the ledger ends with an "
                                     "incomplete line after entry %d that is not a complete chained entry: a write "
                                     "was interrupted mid-line; remove only the incomplete last line (the bytes after "
                                     "the last newline), then rerun; any other ledger error must be resolved first, "
                                     "and complete entries beyond the recorded head are then recorded with "
                                     "record-ledger-head" % complete))
                else:
                    problems.append(("ERROR", "gap-ledger-partial-tail", "ledger", "the ledger ends with an "
                                     "incomplete line, and fewer complete entries (%d) than the recorded head (seq "
                                     "%d): the ledger was cut, not only interrupted; do not trim it, restore the exact "
                                     "file" % (complete, rec_head[0])))
            if rec_head is None:
                if hashes:
                    lbad.append("head unrecorded")
                    problems.append(("ERROR", "gap-ledger-head-unrecorded", "ledger", "the ledger has %d entries but "
                                     "no head is recorded in the validation log; after checking it, record it with "
                                     "record-ledger-head" % len(hashes)))
            elif len(hashes) < rec_head[0] or hashes[rec_head[0] - 1] != rec_head[1]:
                lbad.append("truncated")
                problems.append(("ERROR", "gap-ledger-truncated", "ledger", "the ledger (%d entries) does not contain "
                                 "the head recorded in the validation log (seq %d, %s): it was emptied, cut, replaced "
                                 "or reverted, and observations may be lost; restore the exact file (version control "
                                 "or backup). Lost entries that were never committed cannot be reconstructed"
                                 % (len(hashes), rec_head[0], rec_head[1])))
            elif len(hashes) > rec_head[0]:
                lbad.append("ahead")
                problems.append(("ERROR", "gap-ledger-head-behind", "ledger", "the ledger has %d entries beyond the "
                                 "head recorded in the validation log (seq %d): a write was interrupted between the "
                                 "ledger and the log, or entries were appended by hand; check them, then record the "
                                 "head explicitly with record-ledger-head" % (len(hashes) - rec_head[0],
                                                                               rec_head[0])))
            gone, vanished = ledger_findings(lstate, nodes, retired, gaps_now, validations)
            for c, g in sorted(gone.items()):
                problems.append(("WARN", "consumer-gone", c, "a consumer with validations or observed gaps is no "
                                 "longer a statement%s; links %s; holds %s; observed gaps %s; pending an explicit "
                                 "disposition (acknowledge --gone)" % (
                                     " (retired, by=%s: %s)" % (g["retired"]["by"] or "nothing",
                                                                g["retired"]["reason"]) if g["retired"] else "",
                                     ", ".join(g["links"]) or "none", ", ".join(g["holds"]) or "none",
                                     ", ".join(g["gaps"]) or "none")))
            for c, g in vanished:
                problems.append(("WARN", "gap-vanished", c, "the gap %s (first observed %s as %s) is no longer "
                                 "computed; disappearance to examine (acknowledge --gap)"
                                 % (g, lstate["gaps"][(c, g)].get("time"), lstate["gaps"][(c, g)].get("category"))))
            ledger.update({"gone": gone, "vanished": vanished, "acks": lstate["acks"], "last": last, "ok": not lbad,
                           "state": lstate, "new": ledger_new_entries(lstate, last, nodes, gaps_now, validations)})
    levels = {k: validations[k].get("level", "unrecorded") for k, st in states.items() if st == "valid"}
    contests = load_json(cfg["contestations"], []) if cfg.get("contestations") else []
    for c in contests:
        c["changed"] = []
        for party in c["between"]:
            if party not in nodes:
                problems.append(("ERROR", "contestation", c["id"], "party %s unknown" % party))
            elif c.get("fps", {}).get(party) != nodes[party]["fp"]:
                c["changed"].append(party)
    return {"cfg": cfg, "root": root, "nodes": nodes, "retired": retired, "problems": problems, "files": files,
            "closures": closures, "limits": limits, "states": states, "degree": degree, "validations": validations,
            "contests": contests, "stub_mode": stub_mode, "orphans": orphans, "levels": levels,
            "orphan_holds": orphan_holds, "closed_holds": closed, "gaps_now": gaps_now, "ledger": ledger}


def consumers_of(nodes, target):
    return sorted({nid for nid, n in nodes.items() for e in n["edges"] if e["target"] == target})


def write_outputs(res):
    nodes, out = res["nodes"], res["cfg"]["out_dir"]
    os.makedirs(out, exist_ok=True)
    reg = {"generated": datetime.date.today().isoformat(), "root": res["root"],
           "files_scanned": len(res["files"]),
           "stub_mode": res["stub_mode"],
           "nodes": {nid: {k: v for k, v in n.items() if k != "text"} | {"hypotheses": res["closures"][nid],
                                                                        "limits": res["limits"][nid],
                                                                        "consumers": consumers_of(nodes, nid)}
                     for nid, n in sorted(nodes.items())},
           "contestations": res["contests"],
           "retired": res["retired"], "edge_states": res["states"],
           "problems": [list(p) for p in res["problems"]]}
    with open(os.path.join(out, "registry.json"), "w", encoding="utf-8") as fh:
        json.dump(reg, fh, indent=2, ensure_ascii=False)
    with open(os.path.join(out, "REPORT.md"), "w", encoding="utf-8") as fh:
        fh.write(report(res))


def report(res):
    nodes, problems, states, degree = res["nodes"], res["problems"], res["states"], res["degree"]
    L = ["# Claim registry report (generated)", ""]
    L.append("Generated %s from %d scanned files under `%s`. Do not edit: regenerate with `claims.py build`."
             % (datetime.date.today().isoformat(), len(res["files"]), res["root"]))
    L.append("")
    L.append("This is traceability, not proof: the hypotheses listed are the declared ones, the consumers are the "
             "annotated ones, and a valid link means a person confirmed it for those two versions.")
    L.append("")
    L.append("Stubs are read %s." % ("from their pinned commits" if res["stub_mode"] == "pinned"
                                     else "from the working tree (test mode, not a reference reading)"))
    L.append("")
    kinds, etypes = {}, {}
    for n in nodes.values():
        kinds[n["kind"]] = kinds.get(n["kind"], 0) + 1
        for e in n["edges"]:
            etypes[e["type"]] = etypes.get(e["type"], 0) + 1
    L.append("## Inventory")
    L.append("")
    L.append("- Nodes: %d (%s)." % (len(nodes), ", ".join("%s %d" % kv for kv in sorted(kinds.items()))))
    L.append("- Annotated in sources: %d; anchored by stub: %d."
             % (sum(n["origin"] == "annotation" for n in nodes.values()),
                sum(n["origin"] == "stub" for n in nodes.values())))
    L.append("- Edges: %d (%s)." % (sum(etypes.values()), ", ".join("%s %d" % kv for kv in sorted(etypes.items()))))
    L.append("- Retired ids: %d." % len(res["retired"]))
    L.append("")
    errs = [p for p in problems if p[0] == "ERROR"]
    warns = [p for p in problems if p[0] == "WARN"]
    notes = [p for p in problems if p[0] == "NOTE"]
    L.append("## Checks: %d errors, %d warnings, %d notes" % (len(errs), len(warns), len(notes)))
    L.append("")
    for p in errs + warns + notes:
        L.append("- **%s** `%s` on `%s`: %s" % (p[0], p[1], p[2], p[3]))
    if not problems:
        L.append("None.")
    L.append("")
    cats = ("undisclosed", "undisclosed-limit", "delegated", "omitted-blanket", "omitted", "identity", "upstream")
    gaps = [p for p in problems if p[1] in cats]
    L.append("## Required but not stated: %d statements" % len({p[2] for p in gaps}))
    L.append("")
    L.append("What a statement's sources require and its own text does not state. Nothing is dropped: an explicit "
             "omission or a blanket only changes the category (warnings: undisclosed, undisclosed-limit, delegated; "
             "notes: omitted-blanket, omitted, identity, upstream). Adding an edge instead would make the text look as if it "
             "said it.")
    L.append("")
    for p in sorted(gaps, key=lambda p: (p[2], cats.index(p[1]))):
        L.append("- `%s` %s: %s" % (p[2], p[1], p[3].split(": ", 1)[1]))
    if not gaps:
        L.append("None.")
    L.append("")
    L.append("## Contestations: %d" % len(res["contests"]))
    L.append("")
    L.append("Recorded concerns that are not dependencies (tensions, reviewers' inferences). They do not enter any "
             "closure.")
    L.append("")
    for c in res["contests"]:
        L.append("- **%s** (%s, %s, raised by %s on %s) between %s: %s%s" % (
            c["id"], c["kind"], c["status"], c["raised_by"], c["date"], ", ".join("`%s`" % b for b in c["between"]),
            c["text"], "" if not c["changed"] else " **Re-examine: changed since recorded: %s.**"
            % ", ".join(c["changed"])))
        for hst in c.get("history", []):
            L.append("  - superseded version of %s (raised by %s on %s), revised by %s on %s: %s.%s Previous text: %s"
                     % (c["id"], hst.get("raised_by"), hst.get("date"), hst.get("revised_by"), hst.get("revised_on"),
                        hst.get("revision_reason"),
                        " **It was due for re-examination (changed: %s).**" % ", ".join(hst["changed_at_revision"])
                        if hst.get("changed_at_revision") else "", hst.get("text")))
    if not res["contests"]:
        L.append("None.")
    L.append("")
    led = res["ledger"]
    if led["configured"]:
        L.append("## Gap dispositions")
        L.append("")
        L.append("A gap or consumer once observed does not disappear without an explicit disposition. The gap ledger "
                 "(appended by build, hash-chained) records what was observed; acknowledge records a decision.")
        L.append("")
        L.append("- Consumers gone, pending: %d%s" % (len(led["gone"]), "".join(
            "\n  - `%s`: links %s; holds %s; observed gaps %s" % (c, ", ".join(g["links"]) or "none",
                                                             ", ".join(g["holds"]) or "none",
                                                             ", ".join(g["gaps"]) or "none")
            for c, g in sorted(led["gone"].items()))))
        L.append("- Gaps vanished, to examine: %d%s" % (len(led["vanished"]), "".join(
            "\n  - `%s`: %s" % (c, g) for c, g in led["vanished"])))
        L.append("- Dispositions recorded: %d%s" % (len(led["acks"]), "".join(
            "\n  - `%s` %s, %s by %s on %s: %s" % (a["consumer"], "(gone)" if a.get("gone") else a.get("gap"),
                                                 a["decision"], a["by"], a.get("time"), a["reason"])
            for a in led["acks"])))
        L.append("")
    counts = {}
    for st in states.values():
        counts[st] = counts.get(st, 0) + 1
    L.append("## Links: %s" % ", ".join("%s %d" % kv for kv in sorted(counts.items())))
    L.append("")
    lv = {}
    for x in res["levels"].values():
        lv[x] = lv.get(x, 0) + 1
    L.append("Valid links by validation level: %s. A technical validation is not an author's confirmation, and "
             "neither is an independent review." % (", ".join("%s %d" % kv for kv in sorted(lv.items())) or "none"))
    L.append("")
    plain_orphans = [o for o in res["orphans"] if o not in res["orphan_holds"]]
    if plain_orphans:
        L.append("Orphan validations without a hold (links that no longer exist; kept; a re-created link would be "
                 "compared with its old record, debt D-orphan): %d: %s."
                 % (len(plain_orphans), ", ".join("`%s`" % o for o in plain_orphans)))
        L.append("")
    if res["orphan_holds"]:
        L.append("**Orphaned holds (errors: the gap stays open until the link is restored or the hold is closed "
                 "with close-hold): %d: %s.**" % (len(res["orphan_holds"]),
                                                    ", ".join("`%s`" % o for o in res["orphan_holds"])))
        L.append("")
    if res["closed_holds"]:
        L.append("Holds closed after their link disappeared (from the log):")
        L.append("")
        for e in res["closed_holds"]:
            L.append("- `%s` (%s) closed %s by %s, reason %s%s: %s" % (
                e["link"], e.get("hold", ""), e.get("time", ""), e.get("by", ""), e.get("close_reason", ""),
                " (replaced by `%s`)" % e["replaced_by"] if e.get("replaced_by") else "", e.get("note", "")))
        L.append("")
    bad = sorted(k for k, st in states.items() if st != "valid")
    for k in bad:
        c, t, tg = k.split("|")
        L.append("- `%s` %s `%s`: %s (%s)" % (c, t, tg, states[k], nodes[c]["location"]))
    if not bad:
        L.append("Every link is validated for the current versions of both ends.")
    L.append("")
    L.append("## Impact")
    L.append("")
    if degree:
        for d in sorted(set(degree.values())):
            ids = sorted(n for n, v in degree.items() if v == d)
            label = "to revalidate (direct)" if d == 1 else "potentially affected, degree %d" % d
            L.append("- %s, %d: %s" % (label, len(ids), ", ".join("`%s`" % i for i in ids)))
    else:
        L.append("Nothing to revalidate.")
    L.append("")
    L.append("## Statements")
    L.append("")
    L.append("| id | kind | asserts | location | declared hypotheses (closure) | limits | consumers |")
    L.append("|---|---|---|---|---|---|---|")
    for nid, n in sorted(nodes.items()):
        L.append("| `%s` | %s | %s | %s | %s | %s | %d |" % (nid, n["kind"], n["asserts"], n["location"],
                                                         ", ".join(res["closures"][nid]) or "none",
                                                         ", ".join(res["limits"][nid]) or "none",
                                                         len(consumers_of(nodes, nid))))
    L.append("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="extract, check, compute impact; write registry.json and REPORT.md")
    b.add_argument("--config", required=True)
    b.add_argument("--init-ledger", action="store_true", help="create the gap ledger once (refused if it exists)")
    v = sub.add_parser("validate", help="record a confirmation of links for the current versions of both ends")
    v.add_argument("--config", required=True)
    v.add_argument("--by", required=True)
    v.add_argument("--level", required=True, choices=LEVELS)
    v.add_argument("--note", required=True)
    v.add_argument("--review-ref", default="", help="report file of the independent review (level review)")
    v.add_argument("--hold", default="", help="record the link as held (not valid) for this reason")
    v.add_argument("--release-hold", default="", help="reason for releasing a held link (required to change it)")
    g = v.add_mutually_exclusive_group(required=True)
    g.add_argument("--edge", action="append", help="consumer|type|target")
    g.add_argument("--all-current", action="store_true",
                   help="every link in its current state: only for a first baseline (refused once any validation "
                        "or log entry exists)")
    rh = sub.add_parser("record-ledger-head", help="record the current ledger head after an interrupted write "
                                                   "(explicit recovery, logged)")
    rh.add_argument("--config", required=True)
    rh.add_argument("--by", required=True)
    rh.add_argument("--reason", required=True, help="what was checked, in at least 30 non-blank characters")
    a = sub.add_parser("acknowledge", help="record an explicit disposition for a vanished gap or a gone consumer")
    a.add_argument("--config", required=True)
    a.add_argument("--consumer", required=True)
    ag = a.add_mutually_exclusive_group(required=True)
    ag.add_argument("--gap", help="the observed gap of that consumer that is no longer computed")
    ag.add_argument("--gone", action="store_true", help="the consumer itself is no longer a statement")
    a.add_argument("--decision", required=True, choices=ACK_DECISIONS)
    a.add_argument("--reason", required=True, help="why, in at least 30 non-blank characters")
    a.add_argument("--by", required=True)
    h = sub.add_parser("close-hold", help="close a hold whose link no longer exists (one per call, logged)")
    h.add_argument("--config", required=True)
    h.add_argument("--edge", required=True, help="the orphaned held link, consumer|type|target")
    h.add_argument("--by", required=True)
    h.add_argument("--reason", required=True, choices=CLOSE_REASONS,
                   help="correction (the annotated edge was wrong), consumer-retired (the consumer is gone), "
                        "replaced (the obligation moves to a current link held with the same debt code)")
    h.add_argument("--replaced-by", default="", help="the current held link that carries the obligation (replaced)")
    h.add_argument("--note", required=True, help="why, in at least 30 non-blank characters")
    k = sub.add_parser("contest", help="record a concern between statements (not a dependency)")
    k.add_argument("--config", required=True)
    k.add_argument("--id", required=True)
    k.add_argument("--kind", required=True, choices=["tension", "inference"])
    k.add_argument("--between", required=True, help="comma-separated ids")
    k.add_argument("--text", required=True)
    k.add_argument("--by", required=True)
    k.add_argument("--revise", default="", help="reason for revising an existing contestation (its previous "
                                                "versions are kept in its history)")
    c = sub.add_parser("consumers", help="list the consumers of an id, transitively")
    c.add_argument("--config", required=True)
    c.add_argument("id")
    args = ap.parse_args()
    if args.cmd == "build" and args.init_ledger:
        with open(args.config, encoding="utf-8") as fh:
            lp = json.load(fh).get("gap_ledger")
        if not lp:
            sys.exit("refused: no gap_ledger in the config")
        lp = os.path.join(os.path.dirname(os.path.abspath(args.config)), lp)
        if os.path.exists(lp):
            sys.exit("refused: the gap ledger already exists")
        with open(args.config, encoding="utf-8") as fh:
            c0 = json.load(fh)
        logp = os.path.join(os.path.dirname(os.path.abspath(args.config)),
                            c0.get("validation_log") or os.path.splitext(c0["validations"])[0] + "-log.jsonl")
        if recorded_head(logp):
            sys.exit("refused: a ledger head is recorded in the validation log; restore the exact ledger from "
                     "version control or a backup instead of creating a new one")
        open(lp, "w").close()
    res = run(args.config)
    nodes = res["nodes"]
    # A validation log that is missing, malformed or disagrees with the validation file blocks every write to the
    # log and to the gap ledger, and every recovery (R9-3, R9-6).
    log_errs = [p for p in res["problems"] if p[1].startswith("validation-log-")]
    if log_errs and args.cmd in ("validate", "close-hold", "acknowledge", "record-ledger-head"):
        sys.exit("refused: the validation log is inconsistent (%d problems: %s); restore it first, nothing is written"
                 % (len(log_errs), ", ".join(sorted({p[1] for p in log_errs}))))
    if args.cmd == "build":
        led = res["ledger"]
        if led["configured"] and led["new"] and log_errs:
            print("gap ledger: nothing appended, the validation log is inconsistent (%d problems)" % len(log_errs))
        if led["configured"] and led["ok"] and led["new"] and not log_errs:
            seq, head = append_ledger(res["cfg"]["gap_ledger"], led["last"], led["new"],
                                      datetime.datetime.now().isoformat(timespec="seconds"))
            record_head(log_path_of(res["cfg"]), seq, head, "build", "observe")
            print("gap ledger: %d observations appended" % len(led["new"]))
        write_outputs(res)
        errs = sum(p[0] == "ERROR" for p in res["problems"])
        print("nodes %d, edges %d, errors %d, warnings %d, notes %d, links not valid %d"
              % (len(nodes), sum(len(n["edges"]) for n in nodes.values()), errs,
                 sum(p[0] == "WARN" for p in res["problems"]), sum(p[0] == "NOTE" for p in res["problems"]),
                 sum(st != "valid" for st in res["states"].values())))
        sys.exit(1 if errs else 0)
    if args.cmd == "validate":
        vals = res["validations"]
        log_path = res["cfg"].get("validation_log") or os.path.splitext(res["cfg"]["validations"])[0] + "-log.jsonl"
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        entries = []
        if True:
            mism = log_mismatches(vals, log_path)
            if mism:
                sys.exit("refused: the validation log and file disagree or the log is malformed (%d problems); "
                         "fix that first" % len(mism))
            if args.all_current:
                if vals or os.path.exists(res["cfg"]["validations"]) or (os.path.exists(log_path)
                                                                        and os.path.getsize(log_path)):
                    sys.exit("refused: a validation file or log already exists; validate links one by one with "
                             "--edge")
            if args.level == "review":
                ref = args.review_ref
                base_dir = os.path.dirname(res["cfg"]["validations"])
                if not ref or not (os.path.isfile(ref) or os.path.isfile(os.path.join(base_dir, ref))):
                    sys.exit("refused: level review needs --review-ref naming an existing review file")
            if args.hold:
                m = HOLD_CODE_RE.match(args.hold)
                codes = known_debt_codes(res["cfg"])
                if not m or len(re.sub(r"\s", "", m.group(2))) < 20:
                    sys.exit("refused: a hold reason starts with a debt code and states the gap in at least 20 "
                             "non-blank characters ('D-xxx: ...')")
                if codes is not None and m.group(1) not in codes:
                    sys.exit("refused: unknown debt code %s (known: %s)" % (m.group(1), ", ".join(sorted(codes))))
            if args.release_hold and (len(re.sub(r"\s", "", args.release_hold)) < 30 or len(args.edge or []) != 1):
                sys.exit("refused: a hold is released one link at a time, with a reason of at least 30 characters")
            if res["orphan_holds"] and not args.hold:
                sys.exit("refused: %d held link(s) lost their link and stay open (%s); restore them, or close each "
                         "with close-hold, before any validation other than --hold"
                         % (len(res["orphan_holds"]), ", ".join(res["orphan_holds"])))
            keys = list(res["states"]) if args.all_current else args.edge
            today = datetime.date.today().isoformat()
            for k in keys:
                if k not in res["states"]:
                    sys.exit("no such link: " + k)
                if vals.get(k, {}).get("hold") and not args.release_hold and not args.hold:
                    sys.exit("refused: %s carries a hold (%s), whatever its current state; pass --release-hold "
                             "with a reason, or --hold to renew it" % (k, vals[k]["hold"]))
            for k in keys:
                c, t, tg = k.split("|")
                prev = vals.get(k, {})
                vals[k] = {"consumer_fp": nodes[c]["fp"], "target_fp": nodes[tg]["fp"], "by": args.by,
                           "level": args.level, "date": today, "note": args.note, "fp_scheme": 2}
                if args.review_ref:
                    vals[k]["review_ref"] = args.review_ref
                if args.hold:
                    vals[k]["hold"] = args.hold
                action = "hold" if args.hold else ("release-hold" if prev.get("hold") else "validate")
                entries.append({"time": stamp, "action": action, "link": k, "by": args.by, "level": args.level,
                                "review_ref": args.review_ref,
                                "note": args.note, "hold": args.hold, "release_reason": args.release_hold,
                                "previous": prev or None, "consumer_fp": nodes[c]["fp"],
                                "target_fp": nodes[tg]["fp"]})
            print("recorded %d links" % len(keys))
        with open(res["cfg"]["validations"], "w", encoding="utf-8") as fh:
            json.dump(vals, fh, indent=2, ensure_ascii=False, sort_keys=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            for e in entries:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    if args.cmd == "close-hold":
        vals = res["validations"]
        log_path = res["cfg"].get("validation_log") or os.path.splitext(res["cfg"]["validations"])[0] + "-log.jsonl"
        k = args.edge
        if log_mismatches(vals, log_path):
            sys.exit("refused: the validation log and file disagree or the log is malformed; fix that first")
        if k in res["states"]:
            sys.exit("refused: %s still exists; release its hold with validate --release-hold" % k)
        if not vals.get(k, {}).get("hold"):
            sys.exit("refused: %s is not an orphaned hold" % k)
        if len(re.sub(r"\s", "", args.note)) < 30:
            sys.exit("refused: the note must state why in at least 30 non-blank characters")
        prev = vals[k]
        code = HOLD_CODE_RE.match(prev["hold"])
        if args.reason != "replaced" and args.replaced_by:
            sys.exit("refused: --replaced-by goes with --reason replaced")
        if args.reason == "consumer-retired" and k.split("|")[0] in nodes:
            sys.exit("refused: the consumer %s is still a live statement" % k.split("|")[0])
        if args.reason == "replaced":
            r = args.replaced_by
            rh = vals.get(r, {}).get("hold", "")
            if r not in res["states"] or not rh or (code and not rh.startswith(code.group(1) + ":")):
                sys.exit("refused: --replaced-by must name a current link already held with the same debt code "
                         "(validate --hold it first)")
        entry = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "action": "close-hold", "link": k,
                 "by": args.by, "level": prev.get("level") or "technical", "close_reason": args.reason,
                 "replaced_by": args.replaced_by, "note": args.note, "hold": prev["hold"], "previous": prev,
                 "consumer_fp": prev.get("consumer_fp") or "", "target_fp": prev.get("target_fp") or ""}
        del vals[k]
        with open(res["cfg"]["validations"], "w", encoding="utf-8") as fh:
            json.dump(vals, fh, indent=2, ensure_ascii=False, sort_keys=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        print("closed", k)
    if args.cmd == "contest":
        path = res["cfg"]["contestations"]
        items = load_json(path, [])
        old = next((c for c in items if c["id"] == args.id), None)
        if old is not None and len(re.sub(r"\s", "", args.revise)) < 20:
            sys.exit("refused: %s exists; revise it with --revise and a reason of at least 20 non-blank "
                     "characters (its previous version is kept)" % args.id)
        if old is None and args.revise:
            sys.exit("refused: nothing to revise, %s does not exist" % args.id)
        between = [b.strip() for b in args.between.split(",")]
        for b in between:
            if b not in nodes:
                sys.exit("unknown id: " + b)
        new = {"id": args.id, "kind": args.kind, "between": between, "text": args.text, "raised_by": args.by,
               "date": datetime.date.today().isoformat(), "status": "open",
               "fps": {b: nodes[b]["fp"] for b in between}}
        if old is not None:
            prior = {x: y for x, y in old.items() if x not in ("history", "changed")}
            prior["revised_by"], prior["revised_on"], prior["revision_reason"] = (
                args.by, datetime.datetime.now().isoformat(timespec="seconds"), args.revise)
            prior["changed_at_revision"] = [b for b in old["between"]
                                            if b not in nodes or old.get("fps", {}).get(b) != nodes[b]["fp"]]
            new["history"] = old.get("history", []) + [prior]
            items = [new if c["id"] == args.id else c for c in items]
        else:
            items.append(new)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(items, fh, indent=2, ensure_ascii=False)
        print("recorded", args.id)
    if args.cmd == "acknowledge":
        led = res["ledger"]
        if not led["configured"] or not led["ok"]:
            sys.exit("refused: no consistent gap ledger")
        if len(re.sub(r"\s", "", args.reason)) < 30:
            sys.exit("refused: the reason must state why in at least 30 non-blank characters")
        c = args.consumer
        if args.gone:
            if c not in led["gone"]:
                sys.exit("refused: %s is not a gone consumer pending a disposition" % c)
            g = led["gone"][c]
            entry = {"action": "acknowledge", "consumer": c, "gone": True, "decision": args.decision,
                     "reason": args.reason, "by": args.by, "links": g["links"], "holds": g["holds"], "gaps": g["gaps"],
                     "retired": g["retired"]}
        else:
            if (c, args.gap) not in led["vanished"]:
                sys.exit("refused: %s of %s is not a vanished gap pending a disposition" % (args.gap, c))
            entry = {"action": "acknowledge", "consumer": c, "gap": args.gap, "decision": args.decision,
                     "reason": args.reason, "by": args.by,
                     "observed": led["state"]["gaps"][(c, args.gap)].get("time"),
                     "category": led["state"]["gaps"][(c, args.gap)].get("category"),
                     "consumer_kind": nodes[c]["kind"], "consumer_fp": nodes[c]["fp"]}
        seq, head = append_ledger(res["cfg"]["gap_ledger"], led["last"], [entry],
                                  datetime.datetime.now().isoformat(timespec="seconds"))
        record_head(log_path_of(res["cfg"]), seq, head, args.by, "acknowledge")
        print("acknowledged", c, args.gap or "(gone)")
    if args.cmd == "record-ledger-head":
        led, lp = res["ledger"], res["cfg"].get("gap_ledger")
        if not lp or not os.path.exists(lp):
            sys.exit("refused: no gap ledger")
        trunc = [p for p in res["problems"] if p[1] == "gap-ledger-truncated"]
        partial = [p for p in res["problems"] if p[1] == "gap-ledger-partial-tail"]
        if trunc or partial:
            sys.exit("refused: " + (trunc or partial)[0][3])
        if any(p[1] in ("gap-ledger-inconsistent", "gap-ledger-truncated") for p in res["problems"]):
            sys.exit("refused: the ledger is inconsistent or does not contain the recorded head; restore the exact "
                     "file first")
        if len(re.sub(r"\s", "", args.reason)) < 30:
            sys.exit("refused: the reason must state what was checked in at least 30 non-blank characters")
        hashes = ledger_hashes(lp)
        rec = led.get("recorded_head")
        if not hashes or (rec and len(hashes) == rec[0]):
            sys.exit("refused: nothing to record (the recorded head is current)")
        record_head(log_path_of(res["cfg"]), len(hashes), hashes[-1], args.by, "recovery", args.reason)
        print("recorded ledger head seq %d (previous: %s)" % (len(hashes), rec[0] if rec else "none"))
    if args.cmd == "consumers":
        seen, frontier, d = {}, [args.id], 0
        while frontier:
            d += 1
            nxt = []
            for t in frontier:
                for c in consumers_of(nodes, t):
                    if c not in seen:
                        seen[c] = d
                        nxt.append(c)
            frontier = nxt
        for c, d in sorted(seen.items(), key=lambda kv: (kv[1], kv[0])):
            print("%d  %-45s %s" % (d, c, nodes[c]["location"]))


if __name__ == "__main__":
    main()
