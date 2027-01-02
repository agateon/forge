"""Project-local ``.agents/.gitattributes`` LF enforcement."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from agateon_forge.domain.entrypoints import AGENTS_GITATTRIBUTES_CONTENT


def _normalize_rule(line: str) -> str:
    return " ".join(line.strip().split())


_C_ESCAPES = {
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    '"': '"',
}


def _unquote_c_style(token: str) -> str | None:
    if len(token) < 2 or token[0] != '"' or token[-1] != '"':
        return None
    out: list[str] = []
    i = 1
    end = len(token) - 1
    while i < end:
        ch = token[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= end:
            return None
        esc = token[i]
        if esc in _C_ESCAPES:
            out.append(_C_ESCAPES[esc])
            i += 1
            continue
        if "0" <= esc <= "7":
            digits = ""
            while i < end and len(digits) < 3 and "0" <= token[i] <= "7":
                digits += token[i]
                i += 1
            out.append(chr(int(digits, 8)))
            continue
        return None
    return "".join(out)


def _split_attr_line(line: str) -> list[str]:
    """Split an attributes line into tokens, honouring C-style double-quoted tokens."""
    tokens: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        if line[i] == '"':
            start = i
            i += 1
            while i < n:
                if line[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if line[i] == '"':
                    i += 1
                    break
                i += 1
            token = line[start:i]
            unquoted = _unquote_c_style(token)
            tokens.append(unquoted if unquoted is not None else token)
            continue
        start = i
        while i < n and line[i] not in " \t\r\n":
            i += 1
        tokens.append(line[start:i])
    return tokens


def _parse_rule_lines(content: str) -> list[tuple[str, list[str]]]:
    parsed: list[tuple[str, list[str]]] = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = _split_attr_line(line)
        if not tokens:
            continue
        pattern = tokens[0]
        if pattern.startswith("[attr]"):
            continue
        attrs = [tok for tok in tokens[1:] if tok]
        if attrs:
            parsed.append((pattern, attrs))
    return parsed


def _parse_macro_definitions(text: str) -> dict[str, list[str]]:
    macros: dict[str, list[str]] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = _split_attr_line(line)
        if len(tokens) < 2 or not tokens[0].startswith("[attr]"):
            continue
        name = tokens[0][len("[attr]") :].strip()
        if name:
            macros[name] = [tok for tok in tokens[1:] if tok]
    return macros


def _git_common_dir(repo_root: Path) -> Path | None:
    git_entry = repo_root / ".git"
    if git_entry.is_dir():
        git_dir = git_entry
    elif git_entry.is_file():
        try:
            line = git_entry.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        if not line.startswith("gitdir:"):
            return None
        raw = line.split(":", 1)[1].strip()
        if not raw:
            return None
        git_dir = Path(raw)
        if not git_dir.is_absolute():
            git_dir = (repo_root / git_dir).resolve()
    else:
        return None
    commondir_file = git_dir / "commondir"
    if commondir_file.is_file():
        try:
            common_raw = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            common_raw = ""
        if common_raw:
            common_dir = Path(common_raw)
            if not common_dir.is_absolute():
                common_dir = (git_dir / common_dir).resolve()
            return common_dir
    return git_dir


def _git_info_attributes(repo_root: Path) -> Path | None:
    common_dir = _git_common_dir(repo_root)
    if common_dir is None:
        return None
    return common_dir / "info" / "attributes"


def _load_repo_macros(repo_root: Path | str | None) -> dict[str, list[str]]:
    """Collect Git ``[attr]name`` macro definitions inherited by ``.agents/`` paths.

    Git only honours custom macro definitions in top-level attribute files
    (``<repo>/.gitattributes`` and ``<gitdir>/info/attributes``), not in the
    subdirectory ``.agents/.gitattributes``. A macro can expand an attribute
    invocation into LF-disabling tokens (for example ``[attr]nolf -text -eol``)
    even though the literal token in ``.agents/.gitattributes`` looks harmless.
    """
    if repo_root is None:
        return {}
    root = Path(repo_root)
    sources: list[Path] = [root / ".gitattributes"]
    info = _git_info_attributes(root)
    if info is not None:
        sources.append(info)
    macros: dict[str, list[str]] = {}
    for path in sources:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        macros.update(_parse_macro_definitions(text))
    return macros


def _expand_macros(attrs: list[str], macros: dict[str, list[str]]) -> list[str]:
    expanded: list[str] = []

    def _visit(tokens: list[str], seen: frozenset[str]) -> None:
        for tok in tokens:
            if tok in macros:
                if tok in seen:
                    continue
                _visit(macros[tok], seen | {tok})
            else:
                expanded.append(tok)

    _visit(attrs, frozenset())
    return expanded


def _strip_pattern_prefix(pattern: str) -> str:
    pat = pattern.strip()
    if pat.startswith("/"):
        pat = pat[1:]
    return pat


def _pattern_matches(pattern: str, path: str) -> bool:
    return _wildmatch(pattern, path)


Predicate = Callable[[str], bool]


def _find_class_end(pat: str, start: int) -> int:
    """Return the closing ``]`` index for a bracket expression beginning at ``start``.

    Git wildmatch supports POSIX character classes such as ``[[:alpha:]]`` inside
    bracket expressions, so the first ``]`` may terminate ``[:name:]`` rather than
    the outer bracket. A leading ``]`` (after optional ``!``/``^``) is a literal.
    Backslash escapes the next character inside the bracket expression.
    """
    i = start + 1
    if i < len(pat) and pat[i] in "!^":
        i += 1
    if i < len(pat) and pat[i] == "]":
        i += 1
    while i < len(pat):
        if pat[i] == "\\" and i + 1 < len(pat):
            i += 2
            continue
        if pat[i] == "[" and i + 1 < len(pat) and pat[i + 1] == ":":
            end = pat.find(":]", i + 2)
            if end == -1:
                return -1
            i = end + 2
            continue
        if pat[i] == "]":
            return i
        i += 1
    return -1


def _tokens_for_pattern(pattern: str) -> list[tuple[str, object]]:
    anchored = pattern.strip().startswith("/")
    pat = _strip_pattern_prefix(pattern)
    if not pat:
        return []
    if not anchored and "/" not in pat:
        pat = "**/" + pat
    # Git 2.56 tightened match_pathname prefix handling: a ``**`` run is a
    # cross-segment globstar only at the start of a pattern or immediately
    # after ``/``, never merely because it follows the literal prefix at a
    # mid-segment position (e.g. ``a/b**`` no longer matches ``a/b/c``).
    tokens: list[tuple[str, object]] = []
    i = 0
    n = len(pat)
    while i < n:
        ch = pat[i]
        if ch == "\\":
            if i + 1 < n:
                tokens.append(("literal", pat[i + 1]))
                i += 2
            else:
                tokens.append(("literal", "\\"))
                i += 1
            continue
        if ch == "*":
            j = i
            while j < n and pat[j] == "*":
                j += 1
            run_len = j - i
            at_segment_end = j >= n or pat[j] == "/"
            globstar_capable = at_segment_end and (
                i == 0 or (i > 0 and pat[i - 1] == "/")
            )
            if run_len >= 2 and globstar_capable:
                if j < n and pat[j] == "/":
                    tokens.append(("globstar_dir", None))
                    i = j + 1
                    continue
                tokens.append(("globstar", None))
                i = j
                continue
            tokens.append(("star", None))
            i = j
            continue
        if ch == "?":
            tokens.append(("question", None))
            i += 1
        elif ch == "[":
            end = _find_class_end(pat, i)
            if end == -1:
                tokens.append(("literal", ch))
                i += 1
            else:
                tokens.append(("class", pat[i + 1 : end]))
                i = end + 1
        else:
            tokens.append(("literal", ch))
            i += 1
    return tokens


def _ascii_class_predicate(name: str) -> Predicate | None:
    def _is_alpha(ch: str) -> bool:
        return ("a" <= ch <= "z") or ("A" <= ch <= "Z")

    def _is_digit(ch: str) -> bool:
        return "0" <= ch <= "9"

    def _is_alnum(ch: str) -> bool:
        return _is_alpha(ch) or _is_digit(ch)

    def _is_upper(ch: str) -> bool:
        return "A" <= ch <= "Z"

    def _is_lower(ch: str) -> bool:
        return "a" <= ch <= "z"

    def _is_space(ch: str) -> bool:
        return ch in " \t\n\r\f\v"

    def _is_blank(ch: str) -> bool:
        return ch in " \t"

    def _is_cntrl(ch: str) -> bool:
        code = ord(ch)
        return code < 32 or code == 127

    def _is_print(ch: str) -> bool:
        code = ord(ch)
        return 32 <= code < 127

    def _is_graph(ch: str) -> bool:
        code = ord(ch)
        return 33 <= code < 127

    def _is_punct(ch: str) -> bool:
        return _is_graph(ch) and not _is_alnum(ch)

    def _is_xdigit(ch: str) -> bool:
        return _is_digit(ch) or ("a" <= ch <= "f") or ("A" <= ch <= "F")

    table: dict[str, Predicate] = {
        "alnum": _is_alnum,
        "alpha": _is_alpha,
        "blank": _is_blank,
        "cntrl": _is_cntrl,
        "digit": _is_digit,
        "graph": _is_graph,
        "lower": _is_lower,
        "print": _is_print,
        "punct": _is_punct,
        "space": _is_space,
        "upper": _is_upper,
        "xdigit": _is_xdigit,
    }
    return table.get(name)


_POSIX_CLASS_REPRESENTATIVES = (
    "0",
    "a",
    "A",
    " ",
    "!",
    "\x01",
)


def _class_predicate(spec: str) -> Predicate:
    negate = spec.startswith(("!", "^"))
    body = spec[1:] if negate else spec
    matchers: list[Predicate] = []

    def _read_atom(index: int) -> tuple[str | None, int]:
        if index < len(body) and body[index] == "\\" and index + 1 < len(body):
            return body[index + 1], index + 2
        if index < len(body):
            return body[index], index + 1
        return None, index

    j = 0
    while j < len(body):
        if body[j] == "[" and j + 1 < len(body) and body[j + 1] == ":":
            end = body.find(":]", j + 2)
            if end != -1:
                name = body[j + 2 : end]
                matchers.append(_ascii_class_predicate(name) or (lambda _ch: False))
                j = end + 2
                continue
        first, after_first = _read_atom(j)
        if first is None:
            break
        if after_first < len(body) and body[after_first] == "-" and after_first + 1 < len(body):
            second, after_second = _read_atom(after_first + 1)
            if second is not None:
                matchers.append(lambda ch, _lo=first, _hi=second: _lo <= ch <= _hi)
                j = after_second
                continue
        matchers.append(lambda ch, _literal=first: ch == _literal)
        j = after_first

    def _pred(ch: str) -> bool:
        if ch == "/":
            return False
        matched = any(matcher(ch) for matcher in matchers)
        return not matched if negate else matched

    return _pred


class _NFA:
    def __init__(self, pattern: str) -> None:
        self.transitions: list[list[tuple[Predicate, int]]] = []
        self.epsilons: list[list[int]] = []

        def _new_state() -> int:
            self.transitions.append([])
            self.epsilons.append([])
            return len(self.transitions) - 1

        tokens = _tokens_for_pattern(pattern)
        cur = _new_state()
        self.start = cur
        for kind, value in tokens:
            nxt = _new_state()
            if kind == "literal":
                ch = str(value)

                def _lit(symbol: str, _ch: str = ch) -> bool:
                    return symbol == _ch

                self.transitions[cur].append((_lit, nxt))
            elif kind == "question":
                self.transitions[cur].append((lambda symbol: symbol != "/", nxt))
            elif kind == "star":
                self.transitions[cur].append((lambda symbol: symbol != "/", cur))
                self.epsilons[cur].append(nxt)
            elif kind == "globstar":
                self.transitions[cur].append((lambda symbol: True, cur))
                self.epsilons[cur].append(nxt)
            elif kind == "globstar_dir":
                # A ``**/`` segment matches nothing, a lone separator, or any
                # prefix ending with a path separator. The suffix therefore
                # starts only at a directory boundary, never mid-segment.
                self.epsilons[cur].append(nxt)
                loop = _new_state()
                self.transitions[cur].append((lambda symbol: symbol == "/", nxt))
                self.transitions[cur].append((lambda symbol: True, loop))
                self.transitions[loop].append((lambda symbol: True, loop))
                self.transitions[loop].append((lambda symbol: symbol == "/", nxt))
            else:
                pred = _class_predicate(str(value))
                self.transitions[cur].append((pred, nxt))
            cur = nxt
        self.accept = cur

    def closure(self, states: set[int]) -> set[int]:
        out = set(states)
        stack = list(states)
        while stack:
            state = stack.pop()
            for nxt in self.epsilons[state]:
                if nxt not in out:
                    out.add(nxt)
                    stack.append(nxt)
        return out


def _pattern_alphabet(left: str, right: str, *extra: str) -> list[str]:
    chars: set[str] = {"/", *_POSIX_CLASS_REPRESENTATIVES}
    for text in (left, right, *extra):
        for ch in text:
            if ch != "\x00":
                chars.add(ch)
    filler = "\u0001"
    while filler in chars:
        filler += "\u0001"
    chars.add(filler)
    return sorted(chars)


def _nfa_step(nfa: _NFA, states: frozenset[int], symbol: str) -> set[int]:
    nxt: set[int] = set()
    for state in states:
        for pred, target in nfa.transitions[state]:
            if pred(symbol):
                nxt.add(target)
    if not nxt:
        return set()
    return nfa.closure(nxt)


def _wildmatch(pattern: str, path: str) -> bool:
    nfa = _NFA(pattern)
    states = frozenset(nfa.closure({nfa.start}))
    for symbol in path:
        states = frozenset(_nfa_step(nfa, states, symbol))
        if not states:
            return False
    return nfa.accept in states


def _pattern_overlap_avoiding(
    left: str,
    right: str,
    avoid_patterns: list[str] | tuple[str, ...],
) -> bool:
    """Return True when a path matches both patterns while matching none of avoid_patterns."""
    nfa_a = _NFA(left)
    nfa_b = _NFA(right)
    avoids = [_NFA(pattern) for pattern in avoid_patterns if pattern]
    alphabet = _pattern_alphabet(left, right, *avoid_patterns)
    start_a = frozenset(nfa_a.closure({nfa_a.start}))
    start_b = frozenset(nfa_b.closure({nfa_b.start}))
    start_avoids = tuple(frozenset(item.closure({item.start})) for item in avoids)
    queue: list[tuple[frozenset[int], frozenset[int], tuple[frozenset[int], ...], bool]] = [
        (start_a, start_b, start_avoids, False)
    ]
    seen: set[tuple[frozenset[int], frozenset[int], tuple[frozenset[int], ...], bool]] = set()
    while queue:
        states_a, states_b, states_avoids, used = queue.pop()
        key = (states_a, states_b, states_avoids, used)
        if key in seen:
            continue
        seen.add(key)
        if len(seen) > 200_000:
            # Fail closed: a complex pattern still warrants override detection.
            return True
        if used and nfa_a.accept in states_a and nfa_b.accept in states_b:
            if not any(
                item.accept in avoid_state
                for item, avoid_state in zip(avoids, states_avoids)
            ):
                return True
        for symbol in alphabet:
            next_a = _nfa_step(nfa_a, states_a, symbol)
            if not next_a:
                continue
            next_b = _nfa_step(nfa_b, states_b, symbol)
            if not next_b:
                continue
            next_avoids = tuple(
                frozenset(_nfa_step(item, avoid_state, symbol))
                for item, avoid_state in zip(avoids, states_avoids)
            )
            queue.append(
                (
                    frozenset(next_a),
                    frozenset(next_b),
                    next_avoids,
                    True,
                )
            )
    return False


def _patterns_overlap(left: str, right: str) -> bool:
    """Return True when two gitattributes patterns can match at least one common path."""
    nfa_a = _NFA(left)
    nfa_b = _NFA(right)
    alphabet = _pattern_alphabet(left, right)
    start_a = nfa_a.closure({nfa_a.start})
    start_b = nfa_b.closure({nfa_b.start})
    queue: list[tuple[frozenset[int], frozenset[int], bool]] = [
        (frozenset(start_a), frozenset(start_b), False)
    ]
    seen: set[tuple[frozenset[int], frozenset[int], bool]] = set()
    while queue:
        states_a, states_b, used = queue.pop()
        key = (states_a, states_b, used)
        if key in seen:
            continue
        seen.add(key)
        if used and nfa_a.accept in states_a and nfa_b.accept in states_b:
            return True
        for symbol in alphabet:
            next_a: set[int] = set()
            for state in states_a:
                for pred, target in nfa_a.transitions[state]:
                    if pred(symbol):
                        next_a.add(target)
            if not next_a:
                continue
            next_b: set[int] = set()
            for state in states_b:
                for pred, target in nfa_b.transitions[state]:
                    if pred(symbol):
                        next_b.add(target)
            if not next_b:
                continue
            queue.append(
                (
                    frozenset(nfa_a.closure(next_a)),
                    frozenset(nfa_b.closure(next_b)),
                    True,
                )
            )
    return False


_KNOWN_NON_LF_ATTR_NAMES = frozenset(
    {
        "binary",
        "text",
        "eol",
        "diff",
        "merge",
        "filter",
        "ident",
        "whitespace",
        "export-ignore",
        "export-subst",
        "working-tree-encoding",
        "conflict-marker-size",
    }
)


def _attributes_disable_lf(attrs: list[str], *, unknown_as_disabling: bool = False) -> bool:
    text_state: bool | None = None
    eol_state: str | None = None
    for tok in attrs:
        if tok == "binary":
            text_state = False
            eol_state = ""
        elif tok in {"-text", "!text"}:
            text_state = False
        elif tok == "text":
            text_state = True
        elif tok.startswith("text="):
            value = tok.split("=", 1)[1].lower()
            text_state = value not in {"false", "0", "no"}
        elif tok in {"-eol", "!eol"}:
            eol_state = ""
        elif tok.startswith("eol="):
            eol_state = tok.split("=", 1)[1].lower()
        elif (
            unknown_as_disabling
            and tok
            and tok[0] not in "-!="
            and "=" not in tok
            and tok not in _KNOWN_NON_LF_ATTR_NAMES
        ):
            # Without repository context an unknown bare attribute could be a
            # top-level Git macro expanding to LF-disabling tokens; fail closed.
            return True
    if text_state is False:
        return True
    return eol_state not in {None, "lf"}


def _effective_attrs(parsed: list[tuple[str, list[str]]], path: str) -> tuple[object, str]:
    text_attr: object = None
    eol_attr: str = ""
    for pattern, attrs in parsed:
        if not _pattern_matches(pattern, path):
            continue
        for tok in attrs:
            if tok == "binary":
                text_attr = False
                eol_attr = ""
            elif tok == "-text":
                text_attr = False
            elif tok == "!text":
                text_attr = None
            elif tok == "text":
                text_attr = True
            elif tok.startswith("text="):
                text_attr = tok.split("=", 1)[1]
            elif tok == "-eol" or tok == "!eol":
                eol_attr = ""
            elif tok.startswith("eol="):
                eol_attr = tok.split("=", 1)[1].lower()
    return text_attr, eol_attr


def _representative_path(pattern: str) -> str:
    pat = _strip_pattern_prefix(pattern)
    base = pat.rsplit("/", 1)[-1]
    if base == "*":
        return "sample"
    if base.startswith("*."):
        return "sample" + base[1:]
    if "*" in base or "?" in base or "[" in base:
        return base.replace("*", "sample").replace("?", "x")
    if pat == base and "." in base:
        return base
    return f"{base}.sample"


def required_lf_rules() -> list[str]:
    """Return the complete managed set of LF enforcement rules."""
    rules: list[str] = []
    for raw in AGENTS_GITATTRIBUTES_CONTENT.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "eol=lf" in line:
            rules.append(_normalize_rule(line))
    return rules


def _canonical_non_lf_rules() -> set[str]:
    return {
        _normalize_rule(raw)
        for raw in AGENTS_GITATTRIBUTES_CONTENT.splitlines()
        if raw.strip() and not raw.strip().startswith("#") and "eol=lf" not in raw
    }


def _managed_repo_pattern(pattern: str) -> str:
    pat = pattern.strip().lstrip("/")
    if not pat:
        return pat
    if "/" in pat:
        return f".agents/{pat}"
    if pat == "*":
        return ".agents/**"
    return f".agents/**/{pat}"


def _scoped_canonical_non_lf_rules() -> set[str]:
    rules: set[str] = set()
    for raw in AGENTS_GITATTRIBUTES_CONTENT.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "eol=lf" in line:
            continue
        tokens = line.split()
        if len(tokens) < 2 or tokens[0].startswith("[attr]"):
            continue
        scoped = _managed_repo_pattern(tokens[0])
        rules.add(_normalize_rule(" ".join([scoped, *tokens[1:]])))
    return rules


def _info_repair_rules() -> list[str]:
    rules: list[str] = []
    for raw in AGENTS_GITATTRIBUTES_CONTENT.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = line.split()
        if len(tokens) < 2 or tokens[0].startswith("[attr]"):
            continue
        scoped = _managed_repo_pattern(tokens[0])
        rules.append(_normalize_rule(" ".join([scoped, *tokens[1:]])))
    return rules


def _attr_effects(attrs: list[str]) -> tuple[object, object]:
    text_effect: object = None
    eol_effect: object = None
    for tok in attrs:
        if tok == "binary":
            text_effect = False
            eol_effect = ""
        elif tok in {"-text", "!text"}:
            text_effect = False
        elif tok == "text":
            text_effect = True
        elif tok.startswith("text="):
            text_effect = tok.split("=", 1)[1].lower()
        elif tok in {"-eol", "!eol"}:
            eol_effect = ""
        elif tok.startswith("eol="):
            eol_effect = tok.split("=", 1)[1].lower()
    return text_effect, eol_effect


def _text_effect_disables(value: object) -> bool:
    if value is False:
        return True
    return isinstance(value, str) and value in {"false", "0", "no"}


def _text_effect_enables(value: object) -> bool:
    if value is True:
        return True
    return isinstance(value, str) and value not in {"", "false", "0", "no"}


def _info_attribute_overrides(content: str, repo_root: Path | str | None) -> list[str]:
    if repo_root is None:
        return []
    info_path = _git_info_attributes(Path(repo_root))
    if info_path is None or not info_path.is_file():
        return []
    try:
        info_text = info_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    repo_macros = _load_repo_macros(repo_root)
    allowed = _canonical_non_lf_rules() | _scoped_canonical_non_lf_rules()
    info_rules: list[tuple[str, list[str], str]] = []
    for pattern, attrs in _parse_rule_lines(info_text):
        normalized = _normalize_rule(" ".join([pattern, *attrs]))
        info_rules.append((pattern, _expand_macros(attrs, repo_macros), normalized))
    required = required_lf_rules()
    present_rules = {
        _normalize_rule(raw)
        for raw in content.splitlines()
        if raw.strip() and not raw.strip().startswith("#")
    }
    overridden: list[str] = []
    for rule in required:
        if rule not in present_rules:
            continue
        managed_pattern = _managed_repo_pattern(rule.split()[0])
        for idx, (rule_pattern, attrs, normalized) in enumerate(info_rules):
            if normalized in allowed:
                continue
            text_effect, eol_effect = _attr_effects(attrs)
            later_text_enablers = [
                later_pattern
                for later_pattern, later_attrs, _ in info_rules[idx + 1 :]
                if _text_effect_enables(_attr_effects(later_attrs)[0])
            ]
            later_eol_enablers = [
                later_pattern
                for later_pattern, later_attrs, _ in info_rules[idx + 1 :]
                if _attr_effects(later_attrs)[1] == "lf"
            ]
            text_disables = _text_effect_disables(text_effect)
            eol_disables = eol_effect is not None and eol_effect != "lf"
            if text_disables and _pattern_overlap_avoiding(
                managed_pattern, rule_pattern, later_text_enablers
            ):
                overridden.append(rule)
                break
            if eol_disables and _pattern_overlap_avoiding(
                managed_pattern, rule_pattern, later_eol_enablers
            ):
                overridden.append(rule)
                break
    return overridden


def _nested_gitattributes_files(repo_root: Path | str | None) -> list[tuple[str, Path]]:
    if repo_root is None:
        return []
    base = Path(repo_root) / ".agents"
    if not base.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for path in sorted(base.rglob(".gitattributes")):
        if path == base / ".gitattributes" or not path.is_file():
            continue
        try:
            rel_dir = path.parent.relative_to(base).as_posix()
        except ValueError:
            continue
        if rel_dir in {"", "."}:
            continue
        found.append((rel_dir, path))
    return found


def _scope_nested_pattern(pattern: str, rel_dir: str) -> str:
    pat = pattern.strip()
    if pat.startswith("/"):
        rest = pat[1:]
        return f"{rel_dir}/{rest}" if rest else ""
    if "/" in pat:
        return f"{rel_dir}/{pat}"
    return f"{rel_dir}/**/{pat}"


def _nested_file_overridden_rules(
    nested_content: str,
    rel_dir: str,
    *,
    present_required: set[str],
    macros: dict[str, list[str]],
) -> list[str]:
    required = required_lf_rules()
    allowed = _canonical_non_lf_rules()
    entries: list[tuple[str, object, object]] = []
    for pattern, attrs in _parse_rule_lines(nested_content):
        raw_norm = _normalize_rule(" ".join([pattern, *attrs]))
        if raw_norm in allowed:
            continue
        scoped = _scope_nested_pattern(pattern, rel_dir)
        if not scoped:
            continue
        expanded = _expand_macros(attrs, macros)
        text_effect, eol_effect = _attr_effects(expanded)
        entries.append((scoped, text_effect, eol_effect))
    overridden: list[str] = []
    for rule in required:
        if rule not in present_required:
            continue
        managed_pattern = rule.split()[0]
        for idx, (scoped_pattern, text_effect, eol_effect) in enumerate(entries):
            later_text_enablers = [
                later_pattern
                for later_pattern, later_text, _ in entries[idx + 1 :]
                if _text_effect_enables(later_text)
            ]
            later_eol_enablers = [
                later_pattern
                for later_pattern, _, later_eol in entries[idx + 1 :]
                if later_eol == "lf"
            ]
            if _text_effect_disables(text_effect) and _pattern_overlap_avoiding(
                managed_pattern, scoped_pattern, later_text_enablers
            ):
                overridden.append(rule)
                break
            if (
                eol_effect is not None
                and eol_effect != "lf"
                and _pattern_overlap_avoiding(
                    managed_pattern, scoped_pattern, later_eol_enablers
                )
            ):
                overridden.append(rule)
                break
    return overridden


def _present_lf_rules(content: str) -> set[str]:
    return {
        _normalize_rule(raw)
        for raw in content.splitlines()
        if raw.strip() and not raw.strip().startswith("#")
    }


def _nested_overridden_lf_rules(content: str, repo_root: Path | str | None) -> list[str]:
    nested = _nested_gitattributes_files(repo_root)
    if not nested:
        return []
    present_required = _present_lf_rules(content)
    macros = _load_repo_macros(repo_root)
    overridden: list[str] = []
    for rel_dir, path in nested:
        try:
            nested_content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for rule in _nested_file_overridden_rules(
            nested_content,
            rel_dir,
            present_required=present_required,
            macros=macros,
        ):
            if rule not in overridden:
                overridden.append(rule)
    return overridden


def missing_lf_rules(content: str) -> list[str]:
    """Return managed LF rules absent from existing .gitattributes content."""
    present: set[str] = set()
    for raw in content.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        present.add(_normalize_rule(line))
    return [rule for rule in required_lf_rules() if rule not in present]


def _local_overridden_lf_rules(content: str, repo_root: Path | str | None) -> list[str]:
    rule_lines: list[tuple[int, str, str, list[str]]] = []
    for idx, (pattern, attrs) in enumerate(_parse_rule_lines(content)):
        normalized = _normalize_rule(" ".join([pattern, *attrs]))
        rule_lines.append((idx, normalized, pattern, attrs))
    required = required_lf_rules()
    allowed = _canonical_non_lf_rules()
    macros = _load_repo_macros(repo_root)
    last_index: dict[str, int] = {}
    for position, (_, normalized, _, _) in enumerate(rule_lines):
        last_index[normalized] = position
    overridden: list[str] = []
    for rule in required:
        pos = last_index.get(rule)
        if pos is None:
            continue
        pattern = rule.split()[0]
        for _, normalized, later_pattern, later_attrs in rule_lines[pos + 1 :]:
            if normalized in allowed:
                continue
            effective_attrs = _expand_macros(later_attrs, macros)
            if not _attributes_disable_lf(
                effective_attrs, unknown_as_disabling=repo_root is None
            ):
                continue
            if _patterns_overlap(pattern, later_pattern):
                overridden.append(rule)
                break
    return overridden


def overridden_lf_rules(content: str, repo_root: Path | str | None = None) -> list[str]:
    """Return present managed LF rules whose effective Git attributes are later disabled/overridden."""
    overridden = _local_overridden_lf_rules(content, repo_root)
    for rule in _info_attribute_overrides(content, repo_root):
        if rule not in overridden:
            overridden.append(rule)
    for rule in _nested_overridden_lf_rules(content, repo_root):
        if rule not in overridden:
            overridden.append(rule)
    return overridden


def lf_rules_complete(content: str, repo_root: Path | str | None = None) -> bool:
    return not missing_lf_rules(content) and not overridden_lf_rules(content, repo_root)


def _repair_info_attributes(target_dir: Path, *, dry_run: bool) -> bool:
    info_path = _git_info_attributes(target_dir)
    if info_path is None or not info_path.is_file():
        return False
    try:
        existing = info_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    ga_path = target_dir / ".agents" / ".gitattributes"
    try:
        ga_content = ga_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        ga_content = AGENTS_GITATTRIBUTES_CONTENT
    if not _info_attribute_overrides(ga_content, target_dir):
        return False
    if not dry_run:
        prefix = existing
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        addition = "\n".join(_info_repair_rules()) + "\n"
        info_path.write_bytes((prefix + addition).encode("utf-8"))
    return True


def _repair_nested_attributes(
    target_dir: Path,
    *,
    ga_content: str,
    dry_run: bool,
) -> bool:
    nested = _nested_gitattributes_files(target_dir)
    if not nested:
        return False
    present_required = _present_lf_rules(ga_content)
    macros = _load_repo_macros(target_dir)
    changed = False
    for rel_dir, path in nested:
        try:
            nested_content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not _nested_file_overridden_rules(
            nested_content,
            rel_dir,
            present_required=present_required,
            macros=macros,
        ):
            continue
        changed = True
        if not dry_run:
            prefix = nested_content
            if prefix and not prefix.endswith("\n"):
                prefix += "\n"
            path.write_bytes((prefix + AGENTS_GITATTRIBUTES_CONTENT).encode("utf-8"))
    return changed


def ensure_agents_gitattributes(target_dir: Path, *, dry_run: bool = False) -> bool:
    """Ensure project-local .agents/.gitattributes enforces the complete managed LF rule set."""
    ga_path = target_dir / ".agents" / ".gitattributes"
    changed = False
    planned_content = AGENTS_GITATTRIBUTES_CONTENT
    if ga_path.is_file():
        existing = ga_path.read_text(encoding="utf-8", errors="replace")
        needs_local_repair = bool(missing_lf_rules(existing)) or bool(
            _local_overridden_lf_rules(existing, target_dir)
        )
        if needs_local_repair:
            prefix = existing
            if prefix and not prefix.endswith("\n"):
                prefix += "\n"
            addition = "\n".join(required_lf_rules()) + "\n"
            planned_content = prefix + addition
            changed = True
            if not dry_run:
                ga_path.write_bytes(planned_content.encode("utf-8"))
        else:
            planned_content = existing
    else:
        changed = True
        if not dry_run:
            ga_path.parent.mkdir(parents=True, exist_ok=True)
            ga_path.write_bytes(AGENTS_GITATTRIBUTES_CONTENT.encode("utf-8"))
    if _repair_nested_attributes(target_dir, ga_content=planned_content, dry_run=dry_run):
        changed = True
    if _repair_info_attributes(target_dir, dry_run=dry_run):
        changed = True
    return changed


__all__ = [
    "ensure_agents_gitattributes",
    "lf_rules_complete",
    "missing_lf_rules",
    "overridden_lf_rules",
    "required_lf_rules",
]
