#!/usr/bin/env python3
"""Supply-chain pinning gate for klaw-web (#17, klaw-lean4#1001).

Enforces INV-08 (supply-chain pinning), INV-03 (no vacuous pass), and INV-10
(positive/negative control self-tests):

1. `.github/workflows/*.{yml,yaml}`: every `uses:` reference must be pinned to a
   40-char lowercase commit SHA. Local composite actions under `.github/actions/`
   are checked recursively and local reusable workflows must exist. `docker://`
   images must carry an `@sha256:` digest. `gh pr merge` / `--auto` /
   `enableAutoMerge` / `auto-merge` constructs are rejected (no automatic merges).
2. `.github/dependabot.yml`: `version: 2` with exactly the `github-actions`
   (`directory: "/"`) and `npm` (`directory: "/web"`) entries, each pinned to
   `target-branch: "develop"`, `schedule.interval: "weekly"`, a bounded
   `open-pull-requests-limit`, and the expected `commit-message.prefix`. Only
   allowlisted keys are accepted and any auto-merge key is rejected. The
   klaw-spec#45 allowlist extension is supported: `schedule.day` (`monday`..`sunday`),
   `schedule.time` (24h `HH:MM`), `schedule.timezone` (`Asia/Seoul` only),
   `groups.<name>.update-types` (`minor`/`patch` only; `major` rejected), and
   `ignore` (`dependency-name` only, value `klaw-*`/`ksem-*` only).
3. Node contract: `.nvmrc` pins an exact `x.y.z` version, `web/package.json`
   declares exactly `engines.node = ">=x.y.z <major+1"`, every `setup-node` step
   (case-insensitively across workflows and local composite actions under
   `.github/actions/`) pins the same exact `node-version` (no `node-version-file`
   in block or flow mappings), and the root package entry of
   `web/package-lock.json` matches `engines`.
4. Governance binary contract (#50): `.github/workflows/*.{yml,yaml}` must install
   `klaw-gov` as a standalone simple `cargo install` command pinned to
   `--locked --force --git https://github.com/klaw-lean4/klaw-spec --rev 279ada60fc04653824f82a2191eab00d3f2f5e2d klaw-gov`
   (no `--tag`/`--branch` or shell control-operator bypasses), and `SPEC.md` must
   document the same `klaw-lean4/klaw-spec@v2.0.0` (`279ada60fc04653824f82a2191eab00d3f2f5e2d`) baseline.
   Stale pre-v2 `klaw-spec@v0.*`/`klaw-spec@v1.*` references and every other non-pinned
   `klaw-spec` pin spelling (`.git` suffix, missing or uppercase `v`, dot-less major,
   pre-release drift, backtick-split `@`, floating branches, short SHAs, prose
   `` `klaw-spec` (`vX`) `` forms including annotated and multi-line parentheses, GitHub
   `/tree`/`/releases/tag`/`/commit` URL paths, `--tag`/`--branch` flags (including
   quoted and backticked values — slash branch/tag values included — with optional
   backslash-newline continuation between flag and value, bound per command segment), and non-pinned
   40-hex revisions) are rejected anywhere in `SPEC.md`, not only inside the Governance
   bullet (#53 item 3). A 40-hex revision explicitly bound to a non-`klaw-spec` `owner/repo`
   reference (`actions/checkout@<sha>`, `` `owner/repo@tag` (`<sha>`) ``) belongs to that
   repository and is not flagged (validNB-1).

Self-tests seed a temporary fixture from the real tree, prove the positive
baseline passes, prove every negative mutation fails with its expected message,
and prove valid additions still pass. The `klaw-gov` install self-test seeds are
located and mutated at token level from the live workflow, so equivalent
`--git=`/`--rev=` reformatting or flag reordering keeps every control effective (#53).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import shlex
import shutil
import sys
import tempfile
from typing import Any, Callable

PINNED_KLAW_GOV_REPO = "https://github.com/klaw-lean4/klaw-spec"
PINNED_KLAW_GOV_TAG = "v2.0.0"
PINNED_KLAW_GOV_REV = "279ada60fc04653824f82a2191eab00d3f2f5e2d"
# Non-canonical `klaw-spec` reference spellings (`.git` suffix, missing/uppercase `v`,
# dot-less major, pre-release drift, backtick-split `@`, floating branch or short SHA,
# prose `` `klaw-spec` (`vX`) `` forms with annotations or line breaks, GitHub URL paths,
# and `--tag`/`--branch` CLI flags) are captured and then validated against
# PINNED_KLAW_GOV_TAG so every stale or non-pinned reference fails closed (#53, validNB-2).
_LINE_CONT = r"\\[ \t]*\r?\n"  # shell line continuation (backslash-newline)
_SPEC_GAP = r"[ \t]*(?:(?:\\[ \t]*\r?\n|\r?\n)[ \t]*)?"  # same line, or one line break/continuation
_SPEC_TAG_TOKEN = r"[0-9A-Za-z][0-9A-Za-z._+-]*"
# Quoted/backticked CLI flag values may name slash branches/tags (`feature/foo`, `release/v1`);
# the unquoted token scope is unchanged (validNB-1, #issuecomment-8309896171).
_SPEC_QUOTED_TAG_TOKEN = r"[0-9A-Za-z][0-9A-Za-z._+/-]*"
KLAW_SPEC_TAG_REF_RES = (
    # `klaw-spec@v0.1.0`, `klaw-spec.git@v0.1.0`, `klaw-spec/klaw-gov@v0.1.0`,
    # `` `klaw-spec` @ `v0.1.0` ``, `klaw-spec@develop`, `klaw-spec@a670d295`
    re.compile(
        rf"klaw-spec(?:\.git)?(?:/[A-Za-z0-9_.-]+)*`?{_SPEC_GAP}@{_SPEC_GAP}`?(?P<tag>{_SPEC_TAG_TOKEN})",
        re.IGNORECASE,
    ),
    # `` `klaw-spec` (`v0.1.0`) ``, `` `klaw-spec` (`@v0.1.0`) ``,
    # `` `klaw-spec` (`v0.1.0`, deprecated) ``, `` `klaw-spec`(@v0.1.0) ``,
    # unbackticked `` `klaw-spec` (develop) ``, and line-broken parentheses
    re.compile(
        rf"klaw-spec(?:\.git)?(?:/[A-Za-z0-9_.-]+)*`?{_SPEC_GAP}\({_SPEC_GAP}@?{_SPEC_GAP}"
        rf"(?:`@?(?P<btag>{_SPEC_TAG_TOKEN})`|(?P<tag>(?:[vV]?\d[0-9A-Za-z._+-]*|develop|main|master|HEAD|[0-9a-fA-F]{{7,40}}\b)))",
        re.IGNORECASE,
    ),
    # GitHub URL paths: .../klaw-spec/releases/tag/v0.1.0, .../klaw-spec/tree/v1.0.0,
    # .../klaw-spec/commit/<sha>, .../klaw-spec/archive/refs/heads/develop.tar.gz
    re.compile(
        rf"klaw-spec(?:\.git)?/(?:releases/tag|releases/download|tree|blob|commit|archive/refs/(?:tags|heads))"
        rf"/`?(?P<tag>{_SPEC_TAG_TOKEN})",
        re.IGNORECASE,
    ),
)
KLAW_SPEC_COMPARE_URL_RE = re.compile(
    rf"klaw-spec(?:\.git)?/compare/`?(?P<base>{_SPEC_TAG_TOKEN}?)\.\.\.?(?P<head>{_SPEC_TAG_TOKEN})",
    re.IGNORECASE,
)
# Whitespace between a CLI flag and its value, admitting shell backslash-newline continuations
# (`--tag \` + newline + `v0.1.0`) as well as `=` (validNB-1, #issuecomment-8309896171).
_CLI_FLAG_WS = rf"(?:[ \t]|{_LINE_CONT})"
_CLI_FLAG_SEP = rf"(?:{_CLI_FLAG_WS}+(?:={_CLI_FLAG_WS}*)?|={_CLI_FLAG_WS}*)"
KLAW_SPEC_CLI_FLAG_RE = re.compile(
    rf"""(?P<flag>--tag|--branch|--rev){_CLI_FLAG_SEP}(?:"""
    rf"""'(?P<sval>{_SPEC_QUOTED_TAG_TOKEN})'"""
    rf"""|"(?P<dval>{_SPEC_QUOTED_TAG_TOKEN})\""""
    rf"""|`(?P<bval>{_SPEC_QUOTED_TAG_TOKEN})`"""
    rf"""|(?P<val>{_SPEC_TAG_TOKEN})"""
    rf""")""",
    re.IGNORECASE,
)
# A backticked CLI flag value (for example --tag `v0.1.0`) is a value, not a markdown
# span boundary: `_command_segments` keeps the backtick pair inside the flag's segment
# so the `bval` alternative above is reachable (validNB-1).
_CLI_FLAG_BEFORE_BACKTICK_RE = re.compile(
    rf"(?:--tag|--branch|--rev)(?:{_CLI_FLAG_WS}+(?:={_CLI_FLAG_WS}*)?|={_CLI_FLAG_WS}*)$",
    re.IGNORECASE,
)
_BACKTICKED_CLI_FLAG_VALUE_RE = re.compile(rf"`{_SPEC_QUOTED_TAG_TOKEN}`")
_SPEC_ARCHIVE_EXTS = (".tar.gz", ".tgz", ".zip")
HEX40_REF_RE = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{40}(?![0-9A-Fa-f])")
# 40-hex revisions explicitly bound to another `owner/repo` reference (`actions/checkout@<sha>`,
# `` `owner/repo@tag` (`<sha>`) ``, `` `owner/repo` (`tag`, `<sha>`) ``, GitHub `/commit/<sha>`
# URLs, or `--git .../owner/repo ... --rev <sha>` within the same command segment) are that
# repository's pins, not klaw-spec revisions (validNB-1, validNB-2). Lookbehind includes `/`
# (`(?<![A-Za-z0-9_./-])`) and every `/`-separated segment is checked so 3-segment
# `klaw-lean4/klaw-spec/klaw-gov` references never match a suffix after `/` as an independent
# `owner/repo` and remain judged by HEX40_REF_RE.
_OTHER_REPO_PREFIX = r"(?<![A-Za-z0-9_./-])(?:https?://github\.com/)?(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"
_REPO_MENTION_RE = re.compile(_OTHER_REPO_PREFIX, re.IGNORECASE)
_BARE_KLAW_SPEC_RE = re.compile(r"(?<![A-Za-z0-9_.-])klaw-spec(?:\.git)?(?![A-Za-z0-9_.-])", re.IGNORECASE)
OTHER_REPO_REV_RES = (
    re.compile(rf"{_OTHER_REPO_PREFIX}@(?P<rev>[0-9A-Fa-f]{{40}})(?![0-9A-Fa-f])", re.IGNORECASE),
    re.compile(
        rf"{_OTHER_REPO_PREFIX}(?:@[0-9A-Za-z._+-]+)?`?{_SPEC_GAP}\({_SPEC_GAP}"
        rf"(?:`?{_SPEC_TAG_TOKEN}`?{_SPEC_GAP},{_SPEC_GAP})?`?"
        rf"(?P<rev>[0-9A-Fa-f]{{40}})`?{_SPEC_GAP}\)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"{_OTHER_REPO_PREFIX}/(?:commit|tree|blob)/(?P<rev>[0-9A-Fa-f]{{40}})(?![0-9A-Fa-f])",
        re.IGNORECASE,
    ),
)

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
ACTION_REF_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
DOCKER_DIGEST_RE = re.compile(r"^docker://[^\s@]+@sha256:[0-9a-f]{64}$")
EXACT_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
SETUP_NODE_RE = re.compile(r"^actions/setup-node(?:/[^@]*)?(?:@|$)", re.IGNORECASE)
NODE_PROPS_RE = re.compile(r"^(?:(?:&[A-Za-z0-9_.-]+|![!<>\w./:-]*)(?:\s+|$))+")
GHA_EXPR_RE = re.compile(r"\$\{\{.*?\}\}")
AUTO_MERGE_RE = re.compile(r"(?i)(?:--auto\b|auto[-_]?merge|automerge)")
GH_PR_MERGE_RE = re.compile(r"(?<![\w-])gh\s+pr\s+merge\b")

ALLOWED_ECOSYSTEMS = {
    "github-actions": {"directory": "/", "prefix": "ci(deps)"},
    "npm": {"directory": "/web", "prefix": "chore(deps)"},
}
ALLOWED_UPDATE_KEYS = {
    "package-ecosystem",
    "directory",
    "target-branch",
    "schedule",
    "open-pull-requests-limit",
    "commit-message",
    "groups",
    "ignore",
}
FORBIDDEN_KEY_TOKENS = ("auto", "merge")
# klaw-spec#45 allowlist extension (parity with klaw-gov supply-chain-check).
DEPENDABOT_ALLOWED_DAYS = {
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
}
DEPENDABOT_ALLOWED_UPDATE_TYPES = {"minor", "patch"}
DEPENDABOT_ALLOWED_IGNORE_DEPENDENCIES = {"klaw-*", "ksem-*"}
DEPENDABOT_ALLOWED_TIMEZONES = {"Asia/Seoul"}
SCHEDULE_TIME_RE = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")


class YamlSubsetError(Exception):
    """Raised when dependabot.yml leaves the strict block-YAML subset."""


def strip_yaml_comment(line: str) -> str:
    """Strip a YAML comment (`#` at start of line or after whitespace) outside quotes."""
    quote: str | None = None
    prev_ws = True
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                i += 2
                prev_ws = False
                continue
            if ch == '"':
                quote = None
            prev_ws = False
            i += 1
            continue
        if quote == "'":
            if ch == "'":
                if i + 1 < n and line[i + 1] == "'":
                    i += 2
                    prev_ws = False
                    continue
                quote = None
            prev_ws = False
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            prev_ws = False
            i += 1
            continue
        if ch == "#" and prev_ws:
            return line[:i]
        prev_ws = ch.isspace()
        i += 1
    return line


def _has_unquoted_brackets(s: str) -> bool:
    quote: str | None = None
    escaped = False
    for ch in s:
        if quote is not None:
            if escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch in "{}[]":
            return True
    return False


def _strip_node_props(s: str) -> str:
    """Strip leading YAML 1.2 node properties (`&anchor`, `!tag`) from a node token."""
    return NODE_PROPS_RE.sub("", s.strip()).strip()


def _mask_gha_exprs(s: str) -> str:
    """Replace `${{ ... }}` expressions so their braces are not mistaken for YAML flow maps."""
    return GHA_EXPR_RE.sub("__GHA_EXPR__", s)


def _strip_quoted_and_exprs(s: str) -> str:
    """Replace single/double-quoted spans and `${{ ... }}` with neutral placeholders."""
    masked = _mask_gha_exprs(s)
    out: list[str] = []
    quote: str | None = None
    escaped = False
    for ch in masked:
        if quote is not None:
            if escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
                out.append("Q")
            continue
        if ch in ('"', "'"):
            quote = ch
            continue
        out.append(ch)
    return "".join(out)


def _has_yaml_flow_brace(s: str) -> bool:
    unq = _strip_quoted_and_exprs(s)
    return "{" in unq or "}" in unq


def _flow_containers_balanced(s: str) -> bool:
    """True when all YAML `{...}` and `[...]` outside quotes and `${{ ... }}` balance on one line."""
    masked = _mask_gha_exprs(s)
    quote: str | None = None
    escaped = False
    stack: list[str] = []
    for ch in masked:
        if quote is not None:
            if escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]":
            if not stack or stack[-1] != ch:
                return False
            stack.pop()
    return not stack and quote is None


def _extract_flow_mappings(s: str) -> list[str]:
    """Return every balanced `{...}` YAML flow-mapping substring on `s` (outer and nested)."""
    out: list[str] = []
    quote: str | None = None
    escaped = False
    starts: list[int] = []
    gha_depth = 0
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if quote is not None:
            if escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            i += 1
            continue
        if gha_depth > 0:
            if ch == "}" and i + 1 < n and s[i + 1] == "}":
                gha_depth -= 1
                i += 2
                continue
            i += 1
            continue
        if ch == "$" and i + 2 < n and s[i + 1] == "{" and s[i + 2] == "{":
            gha_depth += 1
            i += 3
            continue
        if ch == "{":
            starts.append(i)
        elif ch == "}" and starts:
            st = starts.pop()
            out.append(s[st : i + 1])
        i += 1
    return out


def _has_yaml_alias_or_merge(s: str) -> bool:
    """Detect YAML alias (`*name`) or merge key (`<<:`) outside quotes and `${{ ... }}`."""
    unq = _strip_quoted_and_exprs(s)
    if re.search(r"(?:^\s*(?:-\s+)?|[{,]\s*)<<\s*:", unq):
        return True
    if re.match(r"^\s*-\s+(?:![^\s]+\s+)*\*[A-Za-z0-9_.-]+(?:\s|$)", unq):
        return True
    if re.search(r":\s+(?:![^\s]+\s+)*\*[A-Za-z0-9_.-]+(?:\s*[,}\]]|\s*$)", unq):
        return True
    if re.search(r"[\[{,]\s*(?:![^\s]+\s+)*\*[A-Za-z0-9_.-]+(?:\s*[,}\]]|\s*$)", unq):
        return True
    return False


def _flow_braces_balanced(s: str) -> bool:
    """True when `{...}` flow mapping braces are balanced on a single line, no `[`/`]`."""
    quote: str | None = None
    escaped = False
    depth = 0
    for ch in s:
        if quote is not None:
            if escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
        elif ch in "[]":
            return False
    return depth == 0 and quote is None


def _unquote_scalar(raw: str, where: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    if s[0] == '"':
        if len(s) < 2 or s[-1] != '"':
            raise YamlSubsetError(f"{where}: unterminated double-quoted scalar {raw!r}")
        inner = s[1:-1]
        if "\\" in inner or '"' in inner:
            raise YamlSubsetError(f"{where}: unsupported double-quoted scalar {raw!r}")
        return inner
    if s[0] == "'":
        if len(s) < 2 or s[-1] != "'":
            raise YamlSubsetError(f"{where}: unterminated single-quoted scalar {raw!r}")
        return s[1:-1].replace("''", "'")
    if s[-1] in ('"', "'"):
        raise YamlSubsetError(f"{where}: stray quote in scalar {raw!r}")
    if s[0] in "&*!|>%@`":
        raise YamlSubsetError(
            f"{where}: YAML indicator {s[0]!r} is forbidden in unquoted scalar {raw!r}"
        )
    return s


def _split_kv(text: str, where: str) -> tuple[str, str] | None:
    quote: str | None = None
    escaped = False
    colon = -1
    for i, ch in enumerate(text):
        if quote is not None:
            if escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == ":" and (i + 1 == len(text) or text[i + 1].isspace()):
            colon = i
            break
    if colon == -1:
        return None
    key = text[:colon].strip()
    value = text[colon + 1:].strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
        raise YamlSubsetError(f"{where}: unsupported mapping key {key!r}")
    return key, value


def parse_yaml_subset(text: str, rel: str) -> Any:
    """Parse the strict block-YAML subset used by `.github/dependabot.yml`."""
    tokens: list[tuple[int, str, int]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        if "\r" in raw:
            raise YamlSubsetError(f"{rel}:{lineno}: CRLF line endings are not supported")
        if "\t" in raw:
            raise YamlSubsetError(f"{rel}:{lineno}: tab indentation is forbidden")
        line = strip_yaml_comment(raw).rstrip()
        if not line.strip():
            continue
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if stripped in ("---", "..."):
            raise YamlSubsetError(f"{rel}:{lineno}: YAML document markers are forbidden")
        if stripped[0] in "&*!|>%@`":
            raise YamlSubsetError(f"{rel}:{lineno}: YAML indicator {stripped[0]!r} is forbidden")
        if _has_unquoted_brackets(stripped):
            raise YamlSubsetError(f"{rel}:{lineno}: flow-style brackets are forbidden (block style only)")
        tokens.append((indent, stripped, lineno))

    def parse_scalar(raw: str, where: str) -> str:
        return _unquote_scalar(raw, where)

    def parse_map(tokens_: list[tuple[int, str, int]], pos: int, indent: int) -> tuple[dict[str, Any], int]:
        mapping: dict[str, Any] = {}
        while pos < len(tokens_):
            ind, content, ln = tokens_[pos]
            if ind < indent:
                break
            if ind > indent:
                raise YamlSubsetError(f"{rel}:{ln}: unexpected indentation")
            if content == "-" or content.startswith("- "):
                break
            kv = _split_kv(content, f"{rel}:{ln}")
            if kv is None:
                raise YamlSubsetError(f"{rel}:{ln}: expected `key: value` mapping entry")
            key, valstr = kv
            pos += 1
            if valstr == "":
                if pos < len(tokens_) and tokens_[pos][0] > indent:
                    val, pos = parse_block(tokens_, pos, tokens_[pos][0])
                else:
                    val = ""
            else:
                val = parse_scalar(valstr, f"{rel}:{ln}")
            if key in mapping:
                raise YamlSubsetError(f"{rel}:{ln}: duplicate key `{key}`")
            mapping[key] = val
        return mapping, pos

    def parse_seq(tokens_: list[tuple[int, str, int]], pos: int, indent: int) -> tuple[list[Any], int]:
        seq: list[Any] = []
        while pos < len(tokens_):
            ind, content, ln = tokens_[pos]
            if ind < indent:
                break
            if ind > indent:
                raise YamlSubsetError(f"{rel}:{ln}: unexpected indentation")
            if not (content == "-" or content.startswith("- ")):
                break
            rest = content[1:].strip()
            pos += 1
            if rest == "":
                if pos < len(tokens_) and tokens_[pos][0] > indent:
                    val, pos = parse_block(tokens_, pos, tokens_[pos][0])
                else:
                    val = ""
                seq.append(val)
                continue
            kv = _split_kv(rest, f"{rel}:{ln}")
            if kv is None:
                seq.append(parse_scalar(rest, f"{rel}:{ln}"))
                continue
            key, valstr = kv
            item: dict[str, Any] = {}
            if valstr == "":
                if pos < len(tokens_) and tokens_[pos][0] > indent:
                    sub_indent = tokens_[pos][0]
                    # A nested mapping/list that belongs to this key.
                    sub, pos = parse_block(tokens_, pos, sub_indent)
                    item[key] = sub
                else:
                    item[key] = ""
            else:
                item[key] = parse_scalar(valstr, f"{rel}:{ln}")
            if pos < len(tokens_) and tokens_[pos][0] > indent:
                child_indent = tokens_[pos][0]
                extra, pos = parse_map(tokens_, pos, child_indent)
                for k2, v2 in extra.items():
                    if k2 in item:
                        raise YamlSubsetError(f"{rel}:{ln}: duplicate key `{k2}`")
                    item[k2] = v2
            seq.append(item)
        return seq, pos

    def parse_block(tokens_: list[tuple[int, str, int]], pos: int, indent: int) -> tuple[Any, int]:
        content = tokens_[pos][1]
        if content == "-" or content.startswith("- "):
            return parse_seq(tokens_, pos, indent)
        return parse_map(tokens_, pos, indent)

    if not tokens:
        raise YamlSubsetError(f"{rel}: file is empty")
    root, pos = parse_block(tokens, 0, tokens[0][0])
    if pos != len(tokens):
        ln = tokens[pos][2]
        raise YamlSubsetError(f"{rel}:{ln}: trailing content after document root")
    return root


def check_dependabot(root: pathlib.Path, errors: list[str]) -> None:
    path = root / ".github" / "dependabot.yml"
    rel = ".github/dependabot.yml"
    if not path.is_file():
        errors.append(f"{rel}: missing (Dependabot config cannot be verified; INV-03)")
        return
    try:
        doc = parse_yaml_subset(path.read_text(encoding="utf-8"), rel)
    except YamlSubsetError as exc:
        errors.append(f"{rel}: {exc}")
        return
    if not isinstance(doc, dict):
        errors.append(f"{rel}: top-level document must be a mapping")
        return
    extra_top = sorted(set(doc) - {"version", "updates"})
    if extra_top:
        errors.append(f"{rel}: unsupported top-level key(s) {extra_top}")
    if doc.get("version") != "2":
        errors.append(f"{rel}: `version` must be 2 (found {doc.get('version')!r})")
    updates = doc.get("updates")
    if not isinstance(updates, list) or not updates:
        errors.append(f"{rel}: `updates` must be a non-empty list")
        return
    seen: dict[str, int] = {}
    for idx, entry in enumerate(updates, 1):
        where = f"{rel}: updates[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{where}: entry must be a mapping")
            continue
        for key in entry:
            lowered = str(key).lower()
            if any(tok in lowered for tok in FORBIDDEN_KEY_TOKENS):
                errors.append(f"{where}: automatic-merge/forbidden key `{key}` is not allowed")
            elif key not in ALLOWED_UPDATE_KEYS:
                errors.append(f"{where}: unsupported key `{key}` (allowlist: {sorted(ALLOWED_UPDATE_KEYS)})")
        eco = entry.get("package-ecosystem")
        if not isinstance(eco, str) or eco not in ALLOWED_ECOSYSTEMS:
            errors.append(
                f"{where}: `package-ecosystem` must be one of {sorted(ALLOWED_ECOSYSTEMS)} (found {eco!r})"
            )
            continue
        seen[eco] = seen.get(eco, 0) + 1
        spec = ALLOWED_ECOSYSTEMS[eco]
        if entry.get("directory") != spec["directory"]:
            errors.append(
                f"{where} ({eco}): `directory` must be {spec['directory']!r} (found {entry.get('directory')!r})"
            )
        if entry.get("target-branch") != "develop":
            errors.append(
                f"{where} ({eco}): `target-branch` must be 'develop' (found {entry.get('target-branch')!r})"
            )
        schedule = entry.get("schedule")
        if (
            not isinstance(schedule, dict)
            or "interval" not in schedule
            or not set(schedule) <= {"interval", "day", "time", "timezone"}
        ):
            errors.append(
                f"{where} ({eco}): `schedule` must define `interval` and only optional "
                "`day`/`time`/`timezone`"
            )
        else:
            if schedule.get("interval") != "weekly":
                errors.append(
                    f"{where} ({eco}): `schedule.interval` must be 'weekly' (found {schedule.get('interval')!r})"
                )
            if "day" in schedule:
                day = schedule.get("day")
                if not isinstance(day, str) or day not in DEPENDABOT_ALLOWED_DAYS:
                    errors.append(
                        f"{where} ({eco}): `schedule.day` must be a lowercase weekday "
                        f"monday..sunday (found {day!r})"
                    )
            if "time" in schedule:
                tm = schedule.get("time")
                if not isinstance(tm, str) or not SCHEDULE_TIME_RE.fullmatch(tm):
                    errors.append(
                        f"{where} ({eco}): `schedule.time` must be 24h `HH:MM` in 00:00..23:59 "
                        f"(found {tm!r})"
                    )
            if "timezone" in schedule:
                tz = schedule.get("timezone")
                if not isinstance(tz, str) or tz not in DEPENDABOT_ALLOWED_TIMEZONES:
                    errors.append(
                        f"{where} ({eco}): `schedule.timezone` must be 'Asia/Seoul' (found {tz!r})"
                    )
        if "groups" in entry:
            groups = entry.get("groups")
            if not isinstance(groups, dict) or not groups:
                errors.append(f"{where} ({eco}): `groups` must be a non-empty mapping")
            else:
                for gname, gdef in groups.items():
                    gwhere = f"{where} ({eco}): groups.{gname}"
                    if not isinstance(gdef, dict):
                        errors.append(f"{gwhere} must be a mapping")
                        continue
                    extra_gkeys = sorted(set(gdef) - {"patterns", "update-types"})
                    if extra_gkeys:
                        errors.append(
                            f"{gwhere}: unsupported key(s) {extra_gkeys} "
                            "(allowlist: patterns, update-types)"
                        )
                    pats = gdef.get("patterns")
                    if (
                        not isinstance(pats, list)
                        or not pats
                        or any(not isinstance(p, str) or not p.strip() for p in pats)
                    ):
                        errors.append(
                            f"{gwhere}: `patterns` must be a non-empty list of strings"
                        )
                    if "update-types" in gdef:
                        uts = gdef.get("update-types")
                        if not isinstance(uts, list) or not uts:
                            errors.append(
                                f"{gwhere}: `update-types` must be a non-empty list of strings"
                            )
                        else:
                            for ut in uts:
                                if (
                                    not isinstance(ut, str)
                                    or ut not in DEPENDABOT_ALLOWED_UPDATE_TYPES
                                ):
                                    errors.append(
                                        f"{gwhere}: `update-types` value {ut!r} is not allowed "
                                        "(allowlist: minor, patch; major rejected)"
                                    )
        if "ignore" in entry:
            ignore = entry.get("ignore")
            if not isinstance(ignore, list) or not ignore:
                errors.append(f"{where} ({eco}): `ignore` must be a non-empty list")
            else:
                for item in ignore:
                    if not isinstance(item, dict) or set(item) != {"dependency-name"}:
                        errors.append(
                            f"{where} ({eco}): `ignore` item must define only `dependency-name` "
                            f"(found {item!r})"
                        )
                        continue
                    dep_name = item.get("dependency-name")
                    if (
                        not isinstance(dep_name, str)
                        or dep_name not in DEPENDABOT_ALLOWED_IGNORE_DEPENDENCIES
                    ):
                        errors.append(
                            f"{where} ({eco}): `ignore.dependency-name` value {dep_name!r} is not "
                            "allowed (allowlist: klaw-*, ksem-*)"
                        )
        limit = entry.get("open-pull-requests-limit")
        if not isinstance(limit, str) or not re.fullmatch(r"[1-5]", limit):
            errors.append(
                f"{where} ({eco}): `open-pull-requests-limit` must be an integer from 1 to 5 (found {limit!r})"
            )
        commit_message = entry.get("commit-message")
        if not isinstance(commit_message, dict) or set(commit_message) != {"prefix"}:
            errors.append(f"{where} ({eco}): `commit-message` must define only `prefix`")
        elif commit_message.get("prefix") != spec["prefix"]:
            errors.append(
                f"{where} ({eco}): `commit-message.prefix` must be {spec['prefix']!r} "
                f"(found {commit_message.get('prefix')!r})"
            )
    for eco in sorted(ALLOWED_ECOSYSTEMS):
        count = seen.get(eco, 0)
        if count != 1:
            errors.append(f"{rel}: expected exactly one `{eco}` update entry (found {count})")
    if len(updates) != len(ALLOWED_ECOSYSTEMS):
        errors.append(f"{rel}: `updates` must contain exactly {len(ALLOWED_ECOSYSTEMS)} entries (found {len(updates)})")


def _collect_workflow_refs(
    text: str, rel: str, errors: list[str]
) -> list[tuple[int, str]]:
    """Return (line number, uses ref) pairs outside block scalars and comments."""
    refs: list[tuple[int, str]] = []
    lines = text.splitlines()
    in_block = False
    block_parent_indent = 0
    block_content_indent: int | None = None
    block_re = re.compile(r":\s*[|>][+-]?\d*\s*$")
    block_uses_re = re.compile(r"^['\"]?uses['\"]?\s*:(.*)$")
    for lineno, raw in enumerate(lines, 1):
        stripped = strip_yaml_comment(raw).rstrip()
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        if in_block:
            if block_content_indent is None:
                if indent > block_parent_indent:
                    block_content_indent = indent
                    continue
                in_block = False
            elif indent >= block_content_indent:
                continue
            else:
                in_block = False
                block_content_indent = None
        if block_re.search(stripped):
            dm = re.match(r"^(\s*)-\s+", stripped)
            block_parent_indent = len(dm.group(1)) if dm else indent
            in_block = True
            block_content_indent = None
            continue
        if _has_yaml_alias_or_merge(stripped):
            errors.append(
                f"{rel}:{lineno}: YAML alias/merge indirection is forbidden; inline pinned steps explicitly (INV-08)"
            )
        if _has_yaml_flow_brace(stripped):
            # Multi-line flow mappings could hide a `uses:` value on a continuation
            # line; reject them outright (block style only, fail closed; INV-08).
            if not _flow_containers_balanced(stripped):
                errors.append(
                    f"{rel}:{lineno}: multi-line flow mapping is forbidden (block style only; INV-08)"
                )
                continue
            for fmap in _extract_flow_mappings(stripped):
                parsed_fmap = _parse_flow_mapping(fmap)
                if parsed_fmap is None:
                    if re.search(r"[{,]\s*(?:(?:&[A-Za-z0-9_.-]+|![^\s:]+)\s+)*['\"]?uses['\"]?\s*:", fmap):
                        refs.append((lineno, ""))
                    continue
                if "uses" in parsed_fmap:
                    refs.append((lineno, _unquote_uses(_strip_node_props(parsed_fmap["uses"]))))
            continue
        cand = stripped.lstrip(" ")
        if cand == "-":
            cand = ""
        elif cand.startswith("- "):
            cand = cand[2:].lstrip(" ")
        cand = _strip_node_props(cand)
        m = block_uses_re.match(cand)
        if m:
            raw_val = _strip_node_props(m.group(1).strip())
            refs.append((lineno, _unquote_uses(raw_val) if raw_val else ""))
    return refs


def _unquote_uses(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        s = s[1:-1]
    return s.strip()


def _check_uses_ref(
    root: pathlib.Path,
    ref: str,
    rel: str,
    lineno: int,
    errors: list[str],
    seen_local: frozenset[str],
    counter: list[int],
) -> None:
    counter[0] += 1
    where = f"{rel}:{lineno}" if lineno else rel
    if not ref:
        errors.append(f"{where}: empty `uses:` reference")
        return
    if ref.startswith("./"):
        local_rel = ref[2:].split("@", 1)[0].rstrip("/")
        parts = local_rel.split("/")
        if ".." in parts or local_rel.startswith("/") or "" in parts:
            errors.append(f"{where}: local `uses: {ref}` must be a normalized repository-relative path")
            return
        if local_rel.startswith(".github/workflows/"):
            if "@" in ref:
                errors.append(f"{where}: local reusable workflow `{ref}` must not carry a ref")
                return
            if not (root / local_rel).is_file():
                errors.append(f"{where}: local reusable workflow `{ref}` does not exist")
            return
        if not local_rel.startswith(".github/actions/"):
            errors.append(f"{where}: local `uses: {ref}` must live under .github/actions/ or .github/workflows/")
            return
        if local_rel in seen_local:
            errors.append(f"{where}: local action `{ref}` recurses")
            return
        action_file = next(
            (
                root / local_rel / name
                for name in ("action.yml", "action.yaml")
                if (root / local_rel / name).is_file()
            ),
            None,
        )
        if action_file is None:
            errors.append(f"{where}: local action `{ref}` has no action.yml/action.yaml")
            return
        action_rel = str(action_file.relative_to(root))
        for sub_ln, sub_ref in _collect_workflow_refs(action_file.read_text(encoding="utf-8"), action_rel, errors):
            _check_uses_ref(root, sub_ref, action_rel, sub_ln, errors, seen_local | {local_rel}, counter)
        return
    if ref.startswith("docker://"):
        if not DOCKER_DIGEST_RE.fullmatch(ref):
            errors.append(f"{where}: container action `{ref}` must be pinned to `@sha256:<64 lowercase hex>`")
        return
    if not ACTION_REF_RE.fullmatch(ref):
        errors.append(
            f"{where}: action `{ref}` must be pinned to a 40-char lowercase commit SHA "
            "(mutable tags/branches/short SHAs are forbidden; INV-08)"
        )


def check_workflows(root: pathlib.Path, errors: list[str]) -> tuple[int, int]:
    wf_dir = root / ".github" / "workflows"
    wf_files = sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml")) if wf_dir.is_dir() else []
    if not wf_files:
        errors.append(".github/workflows: no workflow files found (pinning gate cannot run; INV-03)")
        return 0, 0
    counter = [0]
    for path in wf_files:
        rel = f".github/workflows/{path.name}"
        raw = path.read_text(encoding="utf-8")
        for lineno, ref in _collect_workflow_refs(raw, rel, errors):
            _check_uses_ref(root, ref, rel, lineno, errors, frozenset(), counter)
        # Automatic merge is forbidden: no workflow may merge Dependabot/agent PRs.
        for lineno, line in enumerate(raw.splitlines(), 1):
            code = strip_yaml_comment(line)
            if AUTO_MERGE_RE.search(code) or GH_PR_MERGE_RE.search(code):
                errors.append(f"{rel}:{lineno}: automatic merge (`{line.strip()}`) is forbidden (#17)")
    actions_dir = root / ".github" / "actions"
    if actions_dir.is_dir():
        action_files = sorted(actions_dir.rglob("action.yml")) + sorted(actions_dir.rglob("action.yaml"))
        for action_file in action_files:
            action_rel = action_file.relative_to(root).as_posix()
            action_raw = action_file.read_text(encoding="utf-8")
            for lineno, line in enumerate(action_raw.splitlines(), 1):
                code = strip_yaml_comment(line)
                if AUTO_MERGE_RE.search(code) or GH_PR_MERGE_RE.search(code):
                    errors.append(f"{action_rel}:{lineno}: automatic merge (`{line.strip()}`) is forbidden (#17)")
    if counter[0] == 0:
        errors.append(".github/workflows: no `uses:` references found (vacuous pinning gate; INV-03)")
    return len(wf_files), counter[0]


def _read_node_version(root: pathlib.Path, errors: list[str]) -> str | None:
    nvmrc = root / ".nvmrc"
    if not nvmrc.is_file():
        errors.append(".nvmrc: missing (Node toolchain contract cannot be verified; INV-03)")
        return None
    lines = [line.strip() for line in nvmrc.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(lines) != 1 or not EXACT_VERSION_RE.fullmatch(lines[0]):
        errors.append(".nvmrc: must contain exactly one exact `x.y.z` Node version")
        return None
    return lines[0]


def _workflow_code_lines(raw: str) -> list[tuple[int, str]]:
    """(1-based line number, comment-stripped line) outside YAML block scalars and blank lines."""
    out: list[tuple[int, str]] = []
    block_re = re.compile(r":\s*[|>][+-]?\d*\s*$")
    in_block = False
    block_parent_indent = 0
    block_content_indent: int | None = None
    for lineno, raw_line in enumerate(raw.splitlines(), 1):
        stripped = strip_yaml_comment(raw_line).rstrip()
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        if in_block:
            if block_content_indent is None:
                if indent > block_parent_indent:
                    block_content_indent = indent
                    continue
                in_block = False
            elif indent >= block_content_indent:
                continue
            else:
                in_block = False
                block_content_indent = None
        if block_re.search(stripped):
            dm = re.match(r"^(\s*)-\s+", stripped)
            block_parent_indent = len(dm.group(1)) if dm else indent
            in_block = True
            block_content_indent = None
            continue
        out.append((lineno, stripped))
    return out


def _split_flow_items(text: str) -> list[str]:
    """Split the inner body of a flow mapping on top-level commas."""
    items: list[str] = []
    depth = 0
    quote: str | None = None
    escaped = False
    start = 0
    for i, ch in enumerate(text):
        if quote is not None:
            if escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
        elif ch == "," and depth == 0:
            items.append(text[start:i])
            start = i + 1
    items.append(text[start:])
    return [item.strip() for item in items if item.strip()]


def _split_flow_kv(item: str) -> tuple[str, str] | None:
    """Split `key: value` outside quotes; returns (unquoted key, raw value) or None."""
    cleaned = _strip_node_props(item)
    quote: str | None = None
    escaped = False
    for i, ch in enumerate(cleaned):
        if quote is not None:
            if escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == ":":
            key = _unquote_uses(_strip_node_props(cleaned[:i]))
            if not key:
                return None
            return key, _strip_node_props(cleaned[i + 1:].strip())
    return None


def _parse_flow_mapping(text: str) -> dict[str, str] | None:
    """Parse a single-line flow mapping `{k: v, ...}`; None when malformed or multi-line."""
    s = _strip_node_props(text.strip())
    if not (s.startswith("{") and s.endswith("}")) or not _flow_containers_balanced(s):
        return None
    result: dict[str, str] = {}
    for item in _split_flow_items(s[1:-1]):
        kv = _split_flow_kv(item)
        if kv is None:
            return None
        result[kv[0]] = kv[1]
    return result


def _collect_setup_node_steps(raw: str) -> list[tuple[int, str, list[tuple[int, str]]]]:
    """Collect every `actions/setup-node` step regardless of YAML step form.

    Handles dash-inline (`- uses: ...`), non-dash (`- name:` + `uses: ...`), flow mapping
    (`- {uses: ..., with: {...}}`) and nested block `with:` mappings. Returns tuples of
    (uses line number, uses reference, [(node-version line number, raw value), ...]).
    """
    lines = _workflow_code_lines(raw)
    found: list[tuple[int, str, list[tuple[int, str]]]] = []
    i = 0
    total = len(lines)
    while i < total:
        lineno, code = lines[i]
        m = re.match(r"^(\s*)-\s+(.*)$", code)
        dash_only = re.match(r"^(\s*)-\s*$", code)
        if not m and not dash_only:
            i += 1
            continue
        dash_indent = len(m.group(1)) if m else len(dash_only.group(1))
        raw_rest = m.group(2).strip() if m else ""
        rest = _strip_node_props(raw_rest) if raw_rest else ""
        rest_col = (m.start(2) if rest else None) if m else None
        # Step span: following lines indented deeper than the dash.
        end = i + 1
        while end < total:
            nxt = lines[end][1]
            if len(nxt) - len(nxt.lstrip(" ")) <= dash_indent:
                break
            end += 1
        item_lines = lines[i + 1:end]
        uses_ref: str | None = None
        uses_lineno = lineno
        node_versions: list[tuple[int, str]] = []
        if rest.startswith("{"):
            flow = _parse_flow_mapping(rest)
            if flow is None:
                # Multi-line/malformed flow mappings are rejected by check_workflows (INV-08).
                i = end
                continue
            if "uses" in flow:
                uses_ref = _unquote_uses(_strip_node_props(flow["uses"]))
                uses_lineno = lineno
            if "with" in flow:
                with_flow = _parse_flow_mapping(flow["with"])
                if with_flow is not None and "node-version" in with_flow:
                    node_versions.append((lineno, _strip_node_props(with_flow["node-version"])))
        else:
            if rest:
                map_indent = rest_col
                entries: list[tuple[int, str]] = [(lineno, rest)]
            else:
                map_indent = None
                entries = []
            for ln, sub in item_lines:
                sub_indent = len(sub) - len(sub.lstrip(" "))
                if map_indent is None:
                    map_indent = sub_indent
                if sub_indent == map_indent and not re.match(r"^\s*-\s", sub):
                    entries.append((ln, _strip_node_props(sub.strip())))
            if map_indent is not None:
                for entry_lineno, entry in entries:
                    km = re.match(
                        r"^(?:\"([^\"]*)\"|'([^']*)'|([A-Za-z0-9_.-]+))\s*:\s*(.*)$", entry
                    )
                    if not km:
                        continue
                    key = km.group(1) if km.group(1) is not None else (
                        km.group(2) if km.group(2) is not None else km.group(3)
                    )
                    val = _strip_node_props(km.group(4).strip())
                    if key == "uses":
                        uses_ref = _unquote_uses(val)
                        uses_lineno = entry_lineno
                    elif key == "with":
                        if val.startswith("{"):
                            with_flow = _parse_flow_mapping(val)
                            if with_flow is not None and "node-version" in with_flow:
                                node_versions.append((entry_lineno, _strip_node_props(with_flow["node-version"])))
                        elif val == "":
                            child_lines = [
                                (ln, sub)
                                for ln, sub in item_lines
                                if ln > entry_lineno
                            ]
                            child_indent: int | None = None
                            for ln, sub in child_lines:
                                sub_indent = len(sub) - len(sub.lstrip(" "))
                                if sub_indent <= map_indent:
                                    break
                                if child_indent is None:
                                    child_indent = sub_indent
                                if sub_indent != child_indent:
                                    continue
                                vm = re.match(r"^\s*node-version\s*:\s*(.*)$", sub)
                                if vm:
                                    node_versions.append((ln, _strip_node_props(vm.group(1).strip())))
        if uses_ref is not None and SETUP_NODE_RE.match(uses_ref):
            found.append((uses_lineno, uses_ref, node_versions))
        i = end
    return found


def check_node_contract(root: pathlib.Path, errors: list[str]) -> str | None:
    version = _read_node_version(root, errors)
    pkg_rel = "web/package.json"
    pkg_path = root / "web" / "package.json"
    engines: Any = None
    if not pkg_path.is_file():
        errors.append(f"{pkg_rel}: missing")
    else:
        try:
            pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{pkg_rel}: invalid JSON ({exc})")
            pkg = None
        if isinstance(pkg, dict):
            engines = pkg.get("engines")
            if not isinstance(engines, dict) or set(engines) != {"node"}:
                errors.append(f"{pkg_rel}: `engines` must define exactly one `node` key")
            elif version is not None:
                major = version.split(".", 1)[0]
                expected = f">={version} <{int(major) + 1}"
                if engines.get("node") != expected:
                    errors.append(
                        f"{pkg_rel}: `engines.node` must be {expected!r} to match .nvmrc {version} "
                        f"(found {engines.get('node')!r})"
                    )
    lock_rel = "web/package-lock.json"
    lock_path = root / "web" / "package-lock.json"
    if lock_path.is_file():
        try:
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{lock_rel}: invalid JSON ({exc})")
            lock = None
        if isinstance(lock, dict):
            lock_root = lock.get("packages", {}).get("", {})
            if isinstance(lock_root, dict):
                if "engines" not in lock_root:
                    errors.append(
                        f"{lock_rel}: root package (packages['']) must record `engines` "
                        "matching web/package.json"
                    )
                elif lock_root.get("engines") != engines:
                    errors.append(
                        f"{lock_rel}: root package `engines` {lock_root.get('engines')!r} does not match "
                        f"{pkg_rel} `engines` {engines!r}"
                    )

    wf_dir = root / ".github" / "workflows"
    wf_files = sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml")) if wf_dir.is_dir() else []
    reachable_actions: set[pathlib.Path] = set()

    def _walk_local_actions(text: str, rel: str, seen: frozenset[str]) -> None:
        for _, ref in _collect_workflow_refs(text, rel, []):
            if not ref.startswith("./"):
                continue
            local_rel = ref[2:].split("@", 1)[0].rstrip("/")
            parts = local_rel.split("/")
            if ".." in parts or local_rel.startswith("/") or "" in parts:
                continue
            if not local_rel.startswith(".github/actions/") or local_rel in seen:
                continue
            for name in ("action.yml", "action.yaml"):
                cand = root / local_rel / name
                if cand.is_file():
                    reachable_actions.add(cand)
                    _walk_local_actions(
                        cand.read_text(encoding="utf-8"),
                        cand.relative_to(root).as_posix(),
                        seen | {local_rel},
                    )
                    break

    for wf_path in wf_files:
        _walk_local_actions(wf_path.read_text(encoding="utf-8"), f".github/workflows/{wf_path.name}", frozenset())

    actions_dir = root / ".github" / "actions"
    action_files = (
        sorted(actions_dir.rglob("action.yml")) + sorted(actions_dir.rglob("action.yaml"))
        if actions_dir.is_dir()
        else []
    )
    scan_targets: list[tuple[pathlib.Path, str, bool]] = [
        (p, f".github/workflows/{p.name}", True) for p in wf_files
    ] + [
        (p, p.relative_to(root).as_posix(), p in reachable_actions) for p in action_files
    ]

    setup_node_steps = 0
    for path, rel, counts_for_non_vacuous in scan_targets:
        raw = path.read_text(encoding="utf-8")
        for lineno, code in _workflow_code_lines(raw):
            if _has_yaml_flow_brace(code) and _flow_containers_balanced(code):
                for fmap in _extract_flow_mappings(code):
                    parsed_fmap = _parse_flow_mapping(fmap)
                    if parsed_fmap is None:
                        continue
                    if "node-version-file" in parsed_fmap:
                        errors.append(
                            f"{rel}:{lineno}: `node-version-file` is not allowed; pin `node-version` explicitly"
                        )
                    if "node-version" in parsed_fmap and version is not None:
                        found = _unquote_uses(_strip_node_props(parsed_fmap["node-version"]))
                        if not EXACT_VERSION_RE.fullmatch(found):
                            errors.append(f"{rel}:{lineno}: `node-version` `{found}` must pin an exact x.y.z")
                        elif found != version:
                            errors.append(
                                f"{rel}:{lineno}: `node-version` `{found}` must match .nvmrc `{version}`"
                            )
            else:
                nm = re.match(r"^(\s*)(?:-\s+)?node-version\s*:\s*(.+?)\s*$", code)
                if nm and version is not None:
                    found = _unquote_uses(_strip_node_props(nm.group(2)))
                    if not EXACT_VERSION_RE.fullmatch(found):
                        errors.append(f"{rel}:{lineno}: `node-version` `{found}` must pin an exact x.y.z")
                    elif found != version:
                        errors.append(
                            f"{rel}:{lineno}: `node-version` `{found}` must match .nvmrc `{version}`"
                        )
                if re.match(r"^\s*(?:-\s+)?(?:(?:&[A-Za-z0-9_.-]+|![^\s]+)\s+)*['\"]?node-version-file['\"]?\s*:", code):
                    errors.append(f"{rel}:{lineno}: `node-version-file` is not allowed; pin `node-version` explicitly")
        collected = _collect_setup_node_steps(raw)
        collected_lines = {u_ln for u_ln, _, _ in collected}
        for uses_lineno, uses_ref, node_versions in collected:
            if counts_for_non_vacuous:
                setup_node_steps += 1
            if not node_versions:
                errors.append(
                    f"{rel}:{uses_lineno}: setup-node step must pin `with.node-version` (found `{uses_ref}`)"
                )
                continue
            for v_lineno, raw_value in node_versions:
                found = _unquote_uses(_strip_node_props(raw_value))
                if not EXACT_VERSION_RE.fullmatch(found):
                    errors.append(
                        f"{rel}:{v_lineno}: setup-node `node-version` `{found}` must pin an exact x.y.z"
                    )
                elif version is not None and found != version:
                    errors.append(
                        f"{rel}:{v_lineno}: setup-node `node-version` `{found}` must match .nvmrc `{version}`"
                    )
        for ref_lineno, ref_val in _collect_workflow_refs(raw, rel, []):
            if SETUP_NODE_RE.match(ref_val) and ref_lineno not in collected_lines:
                errors.append(
                    f"{rel}:{ref_lineno}: setup-node step must pin `with.node-version` (found `{ref_val}`)"
                )
    if setup_node_steps == 0:
        errors.append(".github/workflows: no `actions/setup-node` step found (Node contract vacuous; INV-03)")
    return version


def _collect_workflow_run_shell_lines(raw: str, rel: str, errors: list[str]) -> list[tuple[int, str]]:
    """Extract `(lineno, shell_line)` entries from every `run:` step in a workflow/action YAML file."""
    out: list[tuple[int, str]] = []
    lines = raw.splitlines()
    in_run_block = False
    run_parent_indent = -1
    run_content_indent: int | None = None
    in_other_block = False
    other_parent_indent = -1
    other_content_indent: int | None = None
    run_key_re = re.compile(r"^['\"]?run['\"]?\s*:(.*)$")
    any_block_re = re.compile(r":\s*[|>][-+0-9]*\s*$")

    for lineno, line in enumerate(lines, 1):
        if in_run_block:
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip(" "))
            if run_content_indent is None:
                if indent > run_parent_indent:
                    run_content_indent = indent
                    out.append((lineno, line[run_content_indent:]))
                    continue
                in_run_block = False
            elif indent >= run_content_indent:
                out.append((lineno, line[run_content_indent:]))
                continue
            else:
                in_run_block = False
                run_content_indent = None

        stripped = strip_yaml_comment(line).rstrip()
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))

        if in_other_block:
            if other_content_indent is None:
                if indent > other_parent_indent:
                    other_content_indent = indent
                    continue
                in_other_block = False
            elif indent >= other_content_indent:
                continue
            else:
                in_other_block = False
                other_content_indent = None

        if _has_yaml_flow_brace(stripped) and _flow_containers_balanced(stripped):
            for fmap in _extract_flow_mappings(stripped):
                parsed_fmap = _parse_flow_mapping(fmap)
                if parsed_fmap is not None and "run" in parsed_fmap:
                    out.append((lineno, _unquote_uses(_strip_node_props(parsed_fmap["run"]))))
            continue

        cand = stripped.lstrip(" ")
        dm = re.match(r"^(\s*)-\s+", stripped)
        parent_indent = len(dm.group(1)) if dm else indent
        if cand == "-":
            cand = ""
        elif cand.startswith("- "):
            cand = cand[2:].lstrip(" ")
        cand = _strip_node_props(cand)
        m = run_key_re.match(cand)
        if m:
            raw_val = _strip_node_props(m.group(1).strip())
            if re.match(r"^[|>][-+0-9]*$", raw_val):
                in_run_block = True
                run_parent_indent = parent_indent
                run_content_indent = None
            else:
                out.append((lineno, _unquote_uses(raw_val) if raw_val else ""))
            continue
        if any_block_re.search(stripped):
            in_other_block = True
            other_parent_indent = parent_indent
            other_content_indent = None

    return out


def _validate_klaw_gov_install_line(where: str, shell_line: str, errors: list[str]) -> bool:
    """Validate a shell line installing `klaw-gov` or referencing `klaw-lean4/klaw-spec`."""
    raw = shell_line.strip()
    if not raw or raw.startswith("#"):
        return False
    try:
        tokens = shlex.split(raw, comments=True)
    except ValueError as exc:
        if "klaw-gov" in raw or "klaw-spec" in raw:
            errors.append(f"{where}: malformed `klaw-gov` shell quoting: {exc}")
        return False
    if not tokens:
        return False

    mentions_spec_or_install = (
        any("klaw-spec" in t for t in tokens)
        or ("klaw-gov" in tokens and ("cargo" in tokens or "install" in tokens))
        or (len(tokens) >= 2 and tokens[0] != "klaw-gov" and any("klaw-gov" in t for t in tokens))
    )
    if not mentions_spec_or_install:
        return False

    if shell_line.rstrip().endswith("\\"):
        errors.append(
            f"{where}: `cargo install ... klaw-gov` must run on a single standalone line without backslash continuation (INV-08)"
        )
        return False
    if "${{" in raw or "$(" in raw or "`" in raw or any(op in raw for op in ("||", "&&", ";", "|", ">", "<")):
        errors.append(
            f"{where}: `cargo install ... klaw-gov` must run as a standalone simple command without shell control operators or substitutions (INV-08)"
        )
        return False
    for tok in tokens:
        if tok == "&" or tok.endswith("&"):
            errors.append(
                f"{where}: `cargo install ... klaw-gov` must not run in background (`&` is forbidden; INV-08)"
            )
            return False

    if len(tokens) < 2 or tokens[0] != "cargo" or tokens[1] != "install":
        errors.append(
            f"{where}: `klaw-gov` installation must invoke `cargo install` directly as a standalone simple command (found `{tokens[0]}`; INV-08)"
        )
        return False

    seen_locked = False
    seen_force = False
    git_url: str | None = None
    rev_val: str | None = None
    crates: list[str] = []
    i = 2
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--locked":
            if seen_locked:
                errors.append(f"{where}: duplicate `--locked` in `cargo install ... klaw-gov`")
                return False
            seen_locked = True
            i += 1
        elif tok == "--force":
            if seen_force:
                errors.append(f"{where}: duplicate `--force` in `cargo install ... klaw-gov`")
                return False
            seen_force = True
            i += 1
        elif tok == "--git" or tok.startswith("--git="):
            if git_url is not None:
                errors.append(f"{where}: duplicate `--git` in `cargo install ... klaw-gov`")
                return False
            if tok == "--git":
                if i + 1 >= len(tokens):
                    errors.append(f"{where}: `--git` missing repository URL in `cargo install ... klaw-gov`")
                    return False
                git_url = tokens[i + 1]
                i += 2
            else:
                git_url = tok.split("=", 1)[1]
                i += 1
        elif tok == "--rev" or tok.startswith("--rev="):
            if rev_val is not None:
                errors.append(f"{where}: duplicate `--rev` in `cargo install ... klaw-gov`")
                return False
            if tok == "--rev":
                if i + 1 >= len(tokens):
                    errors.append(f"{where}: `--rev` missing 40-char commit SHA in `cargo install ... klaw-gov`")
                    return False
                rev_val = tokens[i + 1]
                i += 2
            else:
                rev_val = tok.split("=", 1)[1]
                i += 1
        elif any(tok == f or tok.startswith(f + "=") for f in ("--tag", "--branch", "--path", "--version")):
            errors.append(
                f"{where}: `cargo install ... klaw-gov` must pin `--rev {PINNED_KLAW_GOV_REV}`, not `{tok}` (#50, INV-08)"
            )
            return False
        elif tok.startswith("-"):
            errors.append(
                f"{where}: unallowlisted flag `{tok}` in `cargo install ... klaw-gov` (#50, INV-08)"
            )
            return False
        else:
            crates.append(tok)
            i += 1

    ok = True
    if not seen_locked:
        errors.append(f"{where}: `cargo install ... klaw-gov` must include `--locked` (#50, INV-08)")
        ok = False
    if not seen_force:
        errors.append(f"{where}: `cargo install ... klaw-gov` must include `--force` (#50, INV-08)")
        ok = False
    if git_url != PINNED_KLAW_GOV_REPO:
        errors.append(
            f"{where}: `cargo install ... klaw-gov` must pin `--git {PINNED_KLAW_GOV_REPO}` (found `{git_url}`; #50, INV-08)"
        )
        ok = False
    if rev_val != PINNED_KLAW_GOV_REV:
        errors.append(
            f"{where}: `cargo install ... klaw-gov` must pin exact `--rev {PINNED_KLAW_GOV_REV}` "
            f"(`klaw-spec@{PINNED_KLAW_GOV_TAG}`, found `{rev_val}`; #50, INV-08)"
        )
        ok = False
    if crates != ["klaw-gov"]:
        errors.append(
            f"{where}: `cargo install ... klaw-gov` must install exactly `klaw-gov` (found {crates!r}; #50, INV-08)"
        )
        ok = False
    return ok


def _line_number(text: str, offset: int) -> int:
    """Return the 1-based line number of a character offset in `text`."""
    return text.count("\n", 0, offset) + 1


def _strip_spec_archive_ext(raw_tag: str) -> str:
    tag = raw_tag.rstrip(".")
    lower = tag.lower()
    for ext in _SPEC_ARCHIVE_EXTS:
        if lower.endswith(ext) and len(tag) > len(ext):
            return tag[: -len(ext)]
    return tag


def _classify_spec_tag(tag: str) -> str:
    major = tag.lstrip("vV").split(".", 1)[0]
    return "stale pre-v2" if major in ("0", "1") else "non-pinned"


def _is_hex40(token: str) -> bool:
    return len(token) == 40 and all(c in "0123456789abcdefABCDEF" for c in token)


def _logical_shell_spans(text: str) -> list[tuple[int, str]]:
    """Return `(start_offset, span_text)` for each logical line (joining `\\`-continued lines)."""
    spans: list[tuple[int, str]] = []
    pos = 0
    n = len(text)
    while pos < n:
        start = pos
        while True:
            nl = text.find("\n", pos)
            if nl == -1:
                pos = n
                break
            line_slice = text[pos:nl].rstrip(" \t\r")
            pos = nl + 1
            if not line_slice.endswith("\\"):
                break
        spans.append((start, text[start:pos]))
    return spans


def _backticked_cli_flag_value_end(span: str, i: int) -> int | None:
    """Return the index after a backticked CLI flag value opening at `i` (for example
    --tag `v0.1.0`), else `None`.
    """
    if not _CLI_FLAG_BEFORE_BACKTICK_RE.search(span[:i]):
        return None
    match = _BACKTICKED_CLI_FLAG_VALUE_RE.match(span, i)
    return match.end() if match else None


def _is_word_char(ch: str) -> bool:
    return bool(re.match(r"\w", ch))


def _quote_closes_later(span: str, i: int) -> bool:
    """True when `span[i]` (`'` or `"`) has a matching closing quote later in `span`.

    Quotes without a closing partner (for example a markdown prose quote or an inch mark) are
    literal characters, not shell quoting; prose apostrophes inside a word (`repo's`, `Don't`)
    are never closing quotes (validNB-1).
    """
    quote = span[i]
    j = i + 1
    n = len(span)
    while j < n:
        ch = span[j]
        if quote == '"':
            if ch == "\\":
                j += 2
                continue
            if ch == '"':
                return True
        elif ch == "'" and not (
            j > 0 and _is_word_char(span[j - 1]) and j + 1 < n and _is_word_char(span[j + 1])
        ):
            return True
        j += 1
    return False


def _command_segments(span: str) -> list[tuple[int, str]]:
    """Split a logical shell span on unquoted shell command separators and prose/invocation boundaries.

    A backtick pair immediately after a CLI flag (for example --tag `v0.1.0` or
    --tag=`v0.1.0`) is part of that flag's value and stays in the flag's segment instead of
    splitting the span as markdown prose delimiters do (validNB-1).

    Single/double quotes only open a shell quote span when the quote is not preceded by a word
    character (markdown prose apostrophes such as `repo's` / `Don't` are not shell quotes) and a
    matching closing quote exists later in the span; an unpaired prose apostrophe therefore never
    swallows the separators of the rest of the line (validNB-1, ADV_A1..ADV_A3).
    """
    segs: list[tuple[int, str]] = []
    cur = 0
    quote: str | None = None
    esc = False
    i = 0
    n = len(span)
    while i < n:
        ch = span[i]
        if quote in ('"', "'"):
            if esc and quote == '"':
                esc = False
            elif quote == '"' and ch == "\\":
                esc = True
            elif ch == quote:
                if quote == '"' or not (
                    i > 0 and _is_word_char(span[i - 1]) and i + 1 < n and _is_word_char(span[i + 1])
                ):
                    quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            if (i == 0 or not _is_word_char(span[i - 1])) and _quote_closes_later(span, i):
                quote = ch
            i += 1
            continue
        if ch == "`":
            value_end = _backticked_cli_flag_value_end(span, i)
            if value_end is not None:
                i = value_end
                continue
        if ch in ("`", ";", "|", "&", "\r") or (
            ch == ":" and (i + 1 >= n or span[i + 1].isspace())
        ):
            if i > cur:
                segs.append((cur, span[cur:i]))
            step = 2 if (span.startswith("&&", i) or span.startswith("||", i)) else 1
            cur = i + step
            i += step
            continue
        if i > cur and (i == 0 or span[i - 1].isspace()):
            m_conj = re.match(r"(?:and|or|then|vs\.?)(?=\s)", span[i:], re.IGNORECASE)
            if m_conj:
                segs.append((cur, span[cur:i]))
                cur = i + m_conj.end()
                i += m_conj.end()
                continue
            m_inv = re.match(r"(?:cargo\s+install|git\s+(?:clone|fetch|checkout))\b", span[i:], re.IGNORECASE)
            if m_inv and span[cur:i].strip():
                segs.append((cur, span[cur:i]))
                cur = i
                i += m_inv.end()
                continue
        i += 1
    if cur < n:
        segs.append((cur, span[cur:]))
    return segs


def _segment_nearest_repo_is_klaw_spec(seg: str, flag_pos: int, flag_end: int) -> bool | None:
    """Resolve which repository a CLI flag inside `seg` binds to (`True` = klaw-spec, `False` = other repo, `None` = unbound)."""
    mentions: list[tuple[int, int, bool]] = []
    for m in _REPO_MENTION_RE.finditer(seg):
        mentions.append((m.start(), m.end(), _repo_mentions_klaw_spec(m.group("repo"))))
    for m in _BARE_KLAW_SPEC_RE.finditer(seg):
        if any(s <= m.start() and m.end() <= e for s, e, _ in mentions):
            continue
        mentions.append((m.start(), m.end(), True))
    if not mentions:
        return None
    before = [item for item in mentions if item[1] <= flag_pos]
    if before:
        nearest = max(before, key=lambda item: item[1])
        return nearest[2]
    after = [item for item in mentions if item[0] >= flag_end]
    if after:
        nearest = min(after, key=lambda item: item[0])
        return nearest[2]
    return None


def _extract_cli_flag_value(flag_match: re.Match[str]) -> tuple[str, int]:
    for gname in ("sval", "dval", "bval", "val"):
        v = flag_match.group(gname)
        if v is not None:
            return v.rstrip("."), flag_match.start(gname)
    raise AssertionError("KLAW_SPEC_CLI_FLAG_RE matched without value group")


def _non_pinned_klaw_spec_refs(text: str) -> list[tuple[int, str, str]]:
    """Return `(lineno, kind, ref)` for each non-pinned `klaw-spec` reference in SPEC.md text.

    Scans the whole document so cross-line parenthetical/`@` spellings, `/compare/` ranges, and
    command-scoped `klaw-spec` CLI flags (unquoted, `'...'`, `"..."`, or `` `...` ``) are caught;
    each `(line, ref)` pair is reported once even if the same spelling repeats on that line.
    """
    refs: list[tuple[int, str, str]] = []
    seen: set[tuple[int, str]] = set()

    def record(offset: int, tag: str, *, allow_pinned_tag: bool = True) -> None:
        if allow_pinned_tag and tag == PINNED_KLAW_GOV_TAG:
            return
        if _is_hex40(tag):
            return  # 40-hex revisions are judged by HEX40_REF_RE below (with repo context)
        lineno = _line_number(text, offset)
        ref = f"klaw-spec@{tag}"
        if (lineno, ref) in seen:
            return
        seen.add((lineno, ref))
        refs.append((lineno, _classify_spec_tag(tag), ref))

    for pattern in KLAW_SPEC_TAG_REF_RES:
        for match in pattern.finditer(text):
            groups = match.groupdict()
            raw_tag = groups.get("btag") or groups.get("tag")
            tag = _strip_spec_archive_ext(raw_tag)
            record(match.start(), tag)

    for match in KLAW_SPEC_COMPARE_URL_RE.finditer(text):
        for group_name in ("base", "head"):
            tag = _strip_spec_archive_ext(match.group(group_name))
            record(match.start(group_name), tag)

    for span_start, span in _logical_shell_spans(text):
        if "klaw-spec" not in span.lower():
            continue
        for seg_rel_start, seg in _command_segments(span):
            for flag_match in KLAW_SPEC_CLI_FLAG_RE.finditer(seg):
                if _segment_nearest_repo_is_klaw_spec(seg, flag_match.start(), flag_match.end()) is not True:
                    continue
                flag = flag_match.group("flag").lower()
                val, _ = _extract_cli_flag_value(flag_match)
                flag_offset = span_start + seg_rel_start + flag_match.start()
                if flag == "--rev":
                    if not _is_hex40(val):
                        record(flag_offset, val, allow_pinned_tag=False)
                else:
                    # `--tag` and `--branch` are mutable even when naming PINNED_KLAW_GOV_TAG (#50).
                    record(flag_offset, val, allow_pinned_tag=False)

    return refs


def _repo_mentions_klaw_spec(repo: str) -> bool:
    for seg in repo.split("/"):
        name = seg.lower()
        if name.endswith(".git"):
            name = name[:-4]
        if name == "klaw-spec":
            return True
    return False


def _other_repo_rev_offsets(text: str) -> set[int]:
    """Offsets of 40-hex revisions explicitly bound to a non-`klaw-spec` `owner/repo` reference."""
    offsets: set[int] = set()
    for pattern in OTHER_REPO_REV_RES:
        for match in pattern.finditer(text):
            if not _repo_mentions_klaw_spec(match.group("repo")):
                offsets.add(match.start("rev"))
    for span_start, span in _logical_shell_spans(text):
        for seg_rel_start, seg in _command_segments(span):
            for flag_match in KLAW_SPEC_CLI_FLAG_RE.finditer(seg):
                if flag_match.group("flag").lower() != "--rev":
                    continue
                if _segment_nearest_repo_is_klaw_spec(seg, flag_match.start(), flag_match.end()) is not False:
                    continue
                val, val_rel_offset = _extract_cli_flag_value(flag_match)
                if _is_hex40(val):
                    offsets.add(span_start + seg_rel_start + val_rel_offset)
    return offsets

def _find_klaw_gov_install_shell_line(raw: str, rel: str) -> tuple[int, str]:
    """Locate the single validated `cargo install ... klaw-gov` shell line in a workflow (#53).

    Discovery reuses `_collect_workflow_run_shell_lines` and `_validate_klaw_gov_install_line`
    so self-test seed mutation never depends on literal flag order or `--flag=value` spelling.
    """
    matches: list[tuple[int, str]] = []
    candidate_errors: list[str] = []
    for lineno, shell_line in _collect_workflow_run_shell_lines(raw, rel, []):
        line_errors: list[str] = []
        if _validate_klaw_gov_install_line(f"{rel}:{lineno}", shell_line, line_errors):
            matches.append((lineno, shell_line))
        else:
            candidate_errors.extend(line_errors)
    if len(matches) != 1:
        detail = f"; validator errors: {candidate_errors}" if candidate_errors else ""
        raise AssertionError(
            f"mutation seed not found in {rel}: expected exactly 1 valid `cargo install ... klaw-gov` "
            f"shell line, found {len(matches)}{detail}"
        )
    return matches[0]


def check_klaw_gov_contract(root: pathlib.Path, errors: list[str]) -> str:
    """Enforce `klaw-gov` `--rev`/`--locked`/`--force` CI pin and `SPEC.md` baseline parity (#50)."""
    wf_dir = root / ".github" / "workflows"
    scan_files: list[tuple[str, pathlib.Path]] = []
    if wf_dir.is_dir():
        for p in sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml")):
            scan_files.append((f".github/workflows/{p.name}", p))
    actions_dir = root / ".github" / "actions"
    if actions_dir.is_dir():
        for p in sorted(actions_dir.rglob("action.yml")) + sorted(actions_dir.rglob("action.yaml")):
            scan_files.append((p.relative_to(root).as_posix(), p))

    install_steps = 0
    for rel, path in scan_files:
        raw = path.read_text(encoding="utf-8")
        for lineno, shell_line in _collect_workflow_run_shell_lines(raw, rel, errors):
            if _validate_klaw_gov_install_line(f"{rel}:{lineno}", shell_line, errors):
                install_steps += 1

    if install_steps == 0:
        errors.append(
            ".github/workflows: no valid `cargo install --locked --force --git "
            f"{PINNED_KLAW_GOV_REPO} --rev {PINNED_KLAW_GOV_REV} klaw-gov` step found "
            "(governance pin gate vacuous; #50, INV-03)"
        )

    spec_path = root / "SPEC.md"
    if not spec_path.is_file():
        errors.append("SPEC.md: missing (governance specification contract cannot be verified; #50, INV-03)")
        return PINNED_KLAW_GOV_REV

    spec_text = spec_path.read_text(encoding="utf-8")
    spec_lines = spec_text.splitlines()
    # Stale/non-pinned klaw-spec references are rejected in the whole file, not only in the
    # Governance bullet (#53 item 3); non-canonical spellings (backtick-split `@`, floating
    # branches, short SHAs, URL paths, `--tag` flags, annotated/multi-line parentheticals) and
    # stray klaw-spec 40-hex revisions fail closed too (validNB-1, validNB-2).
    findings: list[tuple[int, str]] = []
    for lineno, kind, ref in _non_pinned_klaw_spec_refs(spec_text):
        findings.append(
            (
                lineno,
                f"SPEC.md:{lineno}: {kind} `{ref}` reference "
                f"(expected `klaw-lean4/klaw-spec@{PINNED_KLAW_GOV_TAG}` "
                f"(`{PINNED_KLAW_GOV_REV}`); #50, #53)",
            )
        )
    other_repo_offsets = _other_repo_rev_offsets(spec_text)
    for rev_match in HEX40_REF_RE.finditer(spec_text):
        if rev_match.start() in other_repo_offsets:
            continue  # another owner/repo's pinned revision, not a klaw-spec revision (validNB-1)
        rev = rev_match.group(0)
        if rev.lower() == PINNED_KLAW_GOV_REV:
            continue
        lineno = _line_number(spec_text, rev_match.start())
        findings.append(
            (
                lineno,
                f"SPEC.md:{lineno}: non-pinned klaw-spec revision `{rev}` reference "
                f"(expected `klaw-lean4/klaw-spec@{PINNED_KLAW_GOV_TAG}` "
                f"(`{PINNED_KLAW_GOV_REV}`); #50, #53)",
            )
        )
    findings.sort(key=lambda item: item[0])
    errors.extend(message for _, message in findings)
    gov_lines = [
        (idx, line.strip())
        for idx, line in enumerate(spec_lines, 1)
        if line.lstrip().startswith("- **Governance**:")
    ]
    if len(gov_lines) != 1:
        errors.append(
            f"SPEC.md: expected exactly 1 `- **Governance**:` contract bullet (found {len(gov_lines)}; #50, INV-03)"
        )
    else:
        lineno, gov_line = gov_lines[0]
        expected_tag_ref = f"`klaw-lean4/klaw-spec@{PINNED_KLAW_GOV_TAG}`"
        expected_rev_ref = f"`{PINNED_KLAW_GOV_REV}`"
        if (
            "`klaw-gov`" not in gov_line
            or expected_tag_ref not in gov_line
            or expected_rev_ref not in gov_line
            or "klaw-spec@v0." in gov_line
            or "klaw-spec@v1." in gov_line
        ):
            errors.append(
                f"SPEC.md:{lineno}: Governance contract must match {expected_tag_ref} ({expected_rev_ref}) "
                f"without stale pre-v2 references (found `{gov_line}`; #50)"
            )

    return PINNED_KLAW_GOV_REV


def check_root(root: pathlib.Path) -> list[str]:
    errors: list[str] = []
    check_workflows(root, errors)
    check_dependabot(root, errors)
    check_node_contract(root, errors)
    check_klaw_gov_contract(root, errors)
    return errors


def run_self_tests(real_root: pathlib.Path) -> tuple[list[str], int, int]:
    """Fixture-based positive/negative self-tests (INV-03/INV-10)."""
    failures: list[str] = []
    counts = {"negative": 0, "positive": 0}
    seed_files = [
        ".github/dependabot.yml",
        ".nvmrc",
        "SPEC.md",
        "web/package.json",
        "web/package-lock.json",
    ]
    wf_dir = real_root / ".github" / "workflows"
    wf_files = sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml")) if wf_dir.is_dir() else []
    if not wf_files:
        return ["self-test seed missing: .github/workflows/*.yml"], 0, 0
    for rel in seed_files:
        if not (real_root / rel).is_file():
            return [f"self-test seed missing: {rel}"], 0, 0

    def seed_fixture(dst: pathlib.Path) -> None:
        for rel in seed_files:
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(real_root / rel, target)
        (dst / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
        for wf in wf_files:
            shutil.copyfile(wf, dst / ".github" / "workflows" / wf.name)
        actions_dir = real_root / ".github" / "actions"
        if actions_dir.is_dir():
            shutil.copytree(actions_dir, dst / ".github" / "actions")

    with tempfile.TemporaryDirectory(prefix="klaw-web-supply-chain-") as base_str:
        base = pathlib.Path(base_str)
        pos_dir = base / "pos"
        seed_fixture(pos_dir)
        pos_errs = check_root(pos_dir)
        if pos_errs:
            return [f"self-test positive baseline failed: {e}" for e in pos_errs], 0, 0

        def expect_fail(
            case: str,
            mutate: Callable[[pathlib.Path], None],
            expect: str | tuple[str, ...],
            spec_errors: int | None = None,
            expect_ordered: bool = False,
        ) -> None:
            counts["negative"] += 1
            wants = (expect,) if isinstance(expect, str) else tuple(expect)
            case_dir = base / case
            try:
                shutil.copytree(pos_dir, case_dir)
                mutate(case_dir)
            except Exception as exc:  # noqa: BLE001 - report fixture mutation drift as failure
                failures.append(f"self-test negative control `{case}` mutation failed: {exc}")
                return
            errs = check_root(case_dir)
            if not errs:
                failures.append(f"self-test negative control `{case}` unexpectedly passed")
                return
            missing = [want for want in wants if not any(want in e for e in errs)]
            if missing:
                failures.append(
                    f"self-test negative control `{case}` failed without expected error {missing!r}: {errs}"
                )
                return
            if expect_ordered:
                positions = [next(idx for idx, e in enumerate(errs) if want in e) for want in wants]
                if positions != sorted(positions):
                    failures.append(
                        f"self-test negative control `{case}` errors out of line order {positions}: {errs}"
                    )
                    return
            if spec_errors is not None:
                spec_errs = [e for e in errs if e.startswith("SPEC.md")]
                if len(spec_errs) != spec_errors:
                    failures.append(
                        f"self-test negative control `{case}` expected exactly {spec_errors} "
                        f"SPEC.md error(s), got {len(spec_errs)}: {spec_errs}"
                    )

        def expect_pass(case: str, mutate: Callable[[pathlib.Path], None]) -> None:
            counts["positive"] += 1
            case_dir = base / case
            try:
                shutil.copytree(pos_dir, case_dir)
                mutate(case_dir)
            except Exception as exc:  # noqa: BLE001 - report fixture mutation drift as failure
                failures.append(f"self-test positive control `{case}` mutation failed: {exc}")
                return
            errs = check_root(case_dir)
            if errs:
                failures.append(f"self-test positive control `{case}` failed: {errs}")

        ci_rel = ".github/workflows/ci.yml"
        # Seeds are derived from the live tree so Dependabot bumps (new pinned SHAs or
        # Node versions) never break the self-tests (NB-1).
        seed_version = _read_node_version(real_root, [])
        if seed_version is None:
            return ["self-test seed missing: valid .nvmrc"], 0, 0
        ci_text = (real_root / ci_rel).read_text(encoding="utf-8") if (real_root / ci_rel).is_file() else ""
        checkout_match = re.search(r"actions/checkout@([0-9a-f]{40})\b", ci_text, re.IGNORECASE)
        setup_node_match = re.search(r"actions/setup-node@([0-9a-f]{40})\b", ci_text, re.IGNORECASE)
        if not checkout_match:
            return ["self-test seed missing: pinned actions/checkout SHA in ci.yml"], 0, 0
        if not setup_node_match:
            return ["self-test seed missing: pinned actions/setup-node SHA in ci.yml"], 0, 0
        first_sha = checkout_match.group(1)
        setup_node_sha = setup_node_match.group(1)
        v_parts = seed_version.split(".")
        drift_version = f"{v_parts[0]}.{v_parts[1]}.{int(v_parts[2]) + 1}"
        try:
            seed_pkg = json.loads((real_root / "web" / "package.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            seed_pkg = None
        seed_engines = seed_pkg.get("engines") if isinstance(seed_pkg, dict) else None
        if not isinstance(seed_engines, dict) or not isinstance(seed_engines.get("node"), str):
            return ["self-test seed missing: web/package.json engines.node"], 0, 0

        spec_seed_lines = (real_root / "SPEC.md").read_text(encoding="utf-8").rstrip("\n").splitlines()

        def spec_anchor_line(needle: str) -> int:
            for i, seed_line in enumerate(spec_seed_lines, 1):
                if needle in seed_line:
                    return i
            raise AssertionError(f"SPEC.md seed anchor not found: {needle!r}")

        def append_spec_lines(d: pathlib.Path, *new_lines: str) -> None:
            p = d / "SPEC.md"
            text = p.read_text(encoding="utf-8").rstrip("\n")
            p.write_text(text + "\n" + "\n".join(new_lines) + "\n", encoding="utf-8")

        def replace_in(path: pathlib.Path, old: str, new: str, count: int = -1) -> None:
            text = path.read_text(encoding="utf-8")
            if old not in text:
                raise AssertionError(f"mutation seed not found in {path.name}: {old!r}")
            path.write_text(text.replace(old, new, count), encoding="utf-8")

        def regex_sub_in(path: pathlib.Path, pattern: str, repl: str, count: int = 1, flags: int = re.M) -> None:
            text = path.read_text(encoding="utf-8")
            updated, n = re.subn(pattern, repl, text, count=count, flags=flags)
            if n == 0 or updated == text:
                raise AssertionError(f"mutation regex not matched in {path.name}: {pattern!r}")
            path.write_text(updated, encoding="utf-8")

        def append_wf(d: pathlib.Path, line: str) -> None:
            p = d / ci_rel
            p.write_text(p.read_text(encoding="utf-8") + line, encoding="utf-8")

        def write_composite_action(d: pathlib.Path, rel_dir: str, steps_yaml: str) -> None:
            action_file = d / ".github" / "actions" / rel_dir / "action.yml"
            action_file.parent.mkdir(parents=True, exist_ok=True)
            action_file.write_text(
                "name: Test Composite\n"
                "description: Fixture composite action\n"
                "runs:\n"
                "  using: composite\n"
                "  steps:\n"
                + steps_yaml,
                encoding="utf-8",
            )
            append_wf(d, f"      - uses: ./.github/actions/{rel_dir}\n")

        # 1-6: workflow action pinning
        expect_fail(
            "neg_unpinned_tag_action",
            lambda d: append_wf(d, "      - uses: actions/checkout@v4\n"),
            "40-char lowercase commit SHA",
        )
        expect_fail(
            "neg_moving_branch_action",
            lambda d: replace_in(d / ci_rel, first_sha, "main", 1),
            "40-char lowercase commit SHA",
        )
        expect_fail(
            "neg_uppercase_sha_action",
            lambda d: replace_in(d / ci_rel, first_sha, first_sha.upper(), 1),
            "40-char lowercase commit SHA",
        )
        expect_fail(
            "neg_short_sha_action",
            lambda d: replace_in(d / ci_rel, first_sha, first_sha[:39], 1),
            "40-char lowercase commit SHA",
        )
        expect_fail(
            "neg_flow_unpinned_uses",
            lambda d: append_wf(d, "      - {uses: actions/checkout@v4}\n"),
            "40-char lowercase commit SHA",
        )
        expect_fail(
            "neg_yaml_anchor_flow_unpinned_uses",
            lambda d: append_wf(d, "      - &s {uses: actions/checkout@v4}\n"),
            "40-char lowercase commit SHA",
        )
        expect_fail(
            "neg_yaml_anchor_value_unpinned_uses",
            lambda d: append_wf(d, "      - uses: &u actions/checkout@v4\n"),
            "40-char lowercase commit SHA",
        )
        expect_fail(
            "neg_yaml_alias_step_indirection",
            lambda d: append_wf(
                d,
                f"      - &s {{uses: actions/checkout@{first_sha}}}\n      - *s\n",
            ),
            "YAML alias/merge indirection is forbidden",
        )
        expect_fail(
            "neg_multiline_flow_uses",
            lambda d: append_wf(d, "      - {uses:\n          actions/checkout@v4}\n"),
            "multi-line flow mapping",
        )
        expect_fail(
            "neg_missing_workflows",
            lambda d: [p.unlink() for p in (d / ".github" / "workflows").glob("*.yml")],
            "no workflow files",
        )
        expect_fail(
            "neg_workflow_auto_merge",
            lambda d: append_wf(d, "      - run: gh pr merge 123 --auto\n"),
            "automatic merge",
        )
        expect_fail(
            "neg_workflow_graphql_enable_auto_merge",
            lambda d: append_wf(
                d,
                "      - run: gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {pullRequestId: \"x\"}) { clientMutationId } }'\n",
            ),
            "automatic merge",
        )
        expect_fail(
            "neg_local_action_missing",
            lambda d: append_wf(d, "      - uses: ./.github/actions/missing\n"),
            "has no action.yml",
        )

        # 7-12: dependabot.yml contract
        expect_fail(
            "neg_missing_dependabot",
            lambda d: (d / ".github" / "dependabot.yml").unlink(),
            "dependabot.yml: missing",
        )
        expect_fail(
            "neg_dependabot_target_main",
            lambda d: replace_in(d / ".github" / "dependabot.yml", 'target-branch: "develop"', 'target-branch: "main"', 1),
            "target-branch",
        )
        expect_fail(
            "neg_dependabot_interval_daily",
            lambda d: replace_in(d / ".github" / "dependabot.yml", 'interval: "weekly"', 'interval: "daily"', 1),
            "schedule.interval",
        )
        expect_fail(
            "neg_dependabot_auto_merge",
            lambda d: replace_in(
                d / ".github" / "dependabot.yml",
                '    schedule:\n',
                '    auto-merge: true\n    schedule:\n',
                1,
            ),
            "auto-merge",
        )
        expect_fail(
            "neg_dependabot_missing_npm",
            lambda d: replace_in(d / ".github" / "dependabot.yml", '"npm"', '"pip"', 1),
            "package-ecosystem",
        )
        expect_fail(
            "neg_dependabot_wrong_directory",
            lambda d: replace_in(d / ".github" / "dependabot.yml", 'directory: "/web"', 'directory: "/"', 1),
            "directory",
        )
        expect_fail(
            "neg_dependabot_unbounded_limit",
            lambda d: regex_sub_in(
                d / ".github" / "dependabot.yml",
                r"^(\s*open-pull-requests-limit:\s*)\S+",
                r"\g<1>50",
                count=1,
            ),
            "open-pull-requests-limit",
        )
        expect_fail(
            "neg_dependabot_flow_style",
            lambda d: (d / ".github" / "dependabot.yml").write_text(
                "version: 2\nupdates: {package-ecosystem: npm}\n", encoding="utf-8"
            ),
            "flow-style brackets",
        )

        # klaw-spec#45 allowlist extension: schedule day/time/timezone, groups
        # update-types (minor/patch only), ignore (dependency-name, klaw-*/ksem-* only).
        extended_dep = (
            "version: 2\n"
            "updates:\n"
            '  - package-ecosystem: "github-actions"\n'
            '    directory: "/"\n'
            '    target-branch: "develop"\n'
            "    schedule:\n"
            '      interval: "weekly"\n'
            '      day: "thursday"\n'
            '      time: "09:00"\n'
            '      timezone: "Asia/Seoul"\n'
            "    open-pull-requests-limit: 3\n"
            "    commit-message:\n"
            '      prefix: "ci(deps)"\n'
            "    groups:\n"
            "      minor-and-patch:\n"
            "        patterns:\n"
            '          - "*"\n'
            "        update-types:\n"
            '          - "minor"\n'
            '          - "patch"\n'
            "    ignore:\n"
            '      - dependency-name: "klaw-*"\n'
            '  - package-ecosystem: "npm"\n'
            '    directory: "/web"\n'
            '    target-branch: "develop"\n'
            "    schedule:\n"
            '      interval: "weekly"\n'
            '      day: "thursday"\n'
            '      time: "09:00"\n'
            '      timezone: "Asia/Seoul"\n'
            "    open-pull-requests-limit: 3\n"
            "    commit-message:\n"
            '      prefix: "chore(deps)"\n'
            "    groups:\n"
            "      minor-and-patch:\n"
            "        patterns:\n"
            '          - "*"\n'
            "        update-types:\n"
            '          - "minor"\n'
            '          - "patch"\n'
        )

        def write_extended_dep(d: pathlib.Path) -> None:
            (d / ".github" / "dependabot.yml").write_text(extended_dep, encoding="utf-8")

        def mutate_extended(d: pathlib.Path, old: str, new: str) -> None:
            write_extended_dep(d)
            replace_in(d / ".github" / "dependabot.yml", old, new, 1)

        expect_pass("pos_dependabot_extended_allowlist", write_extended_dep)
        expect_fail(
            "neg_dependabot_update_types_major",
            lambda d: mutate_extended(d, '- "minor"', '- "major"'),
            "update-types",
        )
        expect_fail(
            "neg_dependabot_timezone_utc",
            lambda d: mutate_extended(d, 'timezone: "Asia/Seoul"', 'timezone: "UTC"'),
            "schedule.timezone",
        )
        expect_fail(
            "neg_dependabot_time_not_two_digit",
            lambda d: mutate_extended(d, 'time: "09:00"', 'time: "9:00"'),
            "schedule.time",
        )
        expect_fail(
            "neg_dependabot_day_uppercase",
            lambda d: mutate_extended(d, 'day: "thursday"', 'day: "Thursday"'),
            "schedule.day",
        )
        expect_fail(
            "neg_dependabot_ignore_bad_dependency",
            lambda d: mutate_extended(d, 'dependency-name: "klaw-*"', 'dependency-name: "other-*"'),
            "ignore.dependency-name",
        )
        expect_fail(
            "neg_dependabot_ignore_extra_key",
            lambda d: mutate_extended(
                d,
                '      - dependency-name: "klaw-*"\n',
                '      - dependency-name: "klaw-*"\n        versions: ">=1"\n',
            ),
            "ignore` item",
        )
        expect_fail(
            "neg_dependabot_unknown_schedule_key",
            lambda d: mutate_extended(
                d,
                '      timezone: "Asia/Seoul"\n',
                '      timezone: "Asia/Seoul"\n      cron: "* * * * *"\n',
            ),
            "schedule",
        )
        expect_fail(
            "neg_dependabot_unknown_group_key",
            lambda d: mutate_extended(
                d,
                "      minor-and-patch:\n",
                "      minor-and-patch:\n        exclude-patterns:\n          - \"foo\"\n",
            ),
            "unsupported key",
        )
        expect_fail(
            "neg_dependabot_unquoted_indicator_scalar",
            lambda d: mutate_extended(d, '          - "*"\n', "          - *\n"),
            "YAML indicator",
        )
        expect_fail(
            "neg_dependabot_unquoted_alias_scalar",
            lambda d: mutate_extended(d, '          - "*"\n', "          - *foo\n"),
            "YAML indicator",
        )
        expect_pass(
            "pos_dependabot_unquoted_trailing_wildcard_ignore",
            lambda d: mutate_extended(
                d,
                '      - dependency-name: "klaw-*"\n',
                "      - dependency-name: klaw-*\n",
            ),
        )

        # 13-18: Node engine / .nvmrc / setup-node contract
        def drop_engine(d: pathlib.Path) -> None:
            p = d / "web" / "package.json"
            obj = json.loads(p.read_text(encoding="utf-8"))
            obj.pop("engines", None)
            p.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")

        def drift_engine(d: pathlib.Path) -> None:
            p = d / "web" / "package.json"
            obj = json.loads(p.read_text(encoding="utf-8"))
            obj["engines"]["node"] = f">={seed_version}"
            p.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")

        def drift_ci_node_version(d: pathlib.Path) -> None:
            p = d / ci_rel
            text = p.read_text(encoding="utf-8")
            pat = re.compile(rf"node-version:\s*[\"']?{re.escape(seed_version)}[\"']?")
            if not pat.search(text):
                raise AssertionError(f"mutation seed not found in {p.name}: node-version {seed_version}")
            p.write_text(pat.sub(f"node-version: {drift_version}", text, count=1), encoding="utf-8")

        def ci_node_version_file(d: pathlib.Path) -> None:
            p = d / ci_rel
            text = p.read_text(encoding="utf-8")
            pat = re.compile(rf"^(\s*)node-version:\s*[\"']?{re.escape(seed_version)}[\"']?\s*$", re.M)
            if not pat.search(text):
                raise AssertionError(f"mutation seed not found in {p.name}: node-version {seed_version}")
            p.write_text(pat.sub(lambda mm: f"{mm.group(1)}node-version-file: .nvmrc", text, count=1), encoding="utf-8")

        expect_fail("neg_missing_engine", drop_engine, "engines")
        expect_fail(
            "neg_engine_range_drift",
            drift_engine,
            "engines.node",
        )
        expect_fail(
            "neg_missing_nvmrc",
            lambda d: (d / ".nvmrc").unlink(),
            ".nvmrc: missing",
        )
        expect_fail(
            "neg_nvmrc_drift",
            lambda d: (d / ".nvmrc").write_text(drift_version + "\n", encoding="utf-8"),
            "engines.node",
        )
        expect_fail(
            "neg_setup_node_drift",
            drift_ci_node_version,
            "node-version",
        )
        expect_fail(
            "neg_setup_node_file",
            ci_node_version_file,
            "node-version-file",
        )
        expect_fail(
            "neg_setup_node_non_dash_missing_version",
            lambda d: append_wf(
                d,
                "      - name: Non-dash setup-node without version\n"
                f"        uses: actions/setup-node@{setup_node_sha} # v4\n",
            ),
            "setup-node step must pin `with.node-version`",
        )
        expect_fail(
            "neg_setup_node_non_dash_drift",
            lambda d: append_wf(
                d,
                "      - name: Non-dash setup-node drift\n"
                f"        uses: actions/setup-node@{setup_node_sha} # v4\n"
                "        with:\n"
                f"          node-version: {drift_version}\n",
            ),
            "must match .nvmrc",
        )
        expect_fail(
            "neg_setup_node_flow_missing_version",
            lambda d: append_wf(
                d,
                f"      - {{uses: actions/setup-node@{setup_node_sha}}}\n",
            ),
            "setup-node step must pin `with.node-version`",
        )
        expect_fail(
            "neg_setup_node_flow_drift",
            lambda d: append_wf(
                d,
                f"      - {{uses: actions/setup-node@{setup_node_sha}, with: {{node-version: {drift_version}}}}}\n",
            ),
            "must match .nvmrc",
        )
        expect_fail(
            "neg_setup_node_case_variant_missing_version",
            lambda d: append_wf(
                d,
                f"      - uses: Actions/Setup-Node@{setup_node_sha} # v4\n",
            ),
            "setup-node step must pin `with.node-version`",
        )
        expect_fail(
            "neg_setup_node_case_variant_flow_missing_version",
            lambda d: append_wf(
                d,
                f"      - {{uses: ACTIONS/SETUP-NODE@{setup_node_sha}}}\n",
            ),
            "setup-node step must pin `with.node-version`",
        )
        expect_fail(
            "neg_composite_action_setup_node_missing_version",
            lambda d: write_composite_action(
                d,
                "setup",
                f"    - uses: actions/setup-node@{setup_node_sha} # v4\n",
            ),
            "setup-node step must pin `with.node-version`",
        )
        expect_fail(
            "neg_composite_action_setup_node_drift",
            lambda d: write_composite_action(
                d,
                "setup",
                f"    - uses: Actions/Setup-Node@{setup_node_sha} # v4\n"
                "      with:\n"
                f"        node-version: {drift_version}\n",
            ),
            "must match .nvmrc",
        )
        expect_fail(
            "neg_setup_node_flow_with_version_and_file",
            lambda d: append_wf(
                d,
                f"      - {{uses: actions/setup-node@{setup_node_sha}, with: {{node-version: {seed_version}, node-version-file: .nvmrc}}}}\n",
            ),
            "node-version-file",
        )
        expect_fail(
            "neg_setup_node_block_flow_with_version_and_file",
            lambda d: append_wf(
                d,
                "      - name: Block step with flow with and node-version-file\n"
                f"        uses: actions/setup-node@{setup_node_sha} # v4\n"
                f"        with: {{node-version: {seed_version}, node-version-file: .nvmrc}}\n",
            ),
            "node-version-file",
        )

        # Positive controls: valid additions still pass.
        expect_pass(
            "pos_extra_pinned_action",
            lambda d: append_wf(d, f"      - uses: actions/checkout@{first_sha} # v4\n"),
        )
        expect_pass(
            "pos_yaml_anchor_pinned_uses",
            lambda d: append_wf(d, f"      - &s {{uses: actions/checkout@{first_sha}}}\n"),
        )
        expect_pass(
            "pos_setup_node_case_variant_pinned",
            lambda d: append_wf(
                d,
                f"      - uses: Actions/Setup-Node@{setup_node_sha} # v4\n"
                "        with:\n"
                f"          node-version: {seed_version}\n",
            ),
        )
        expect_pass(
            "pos_composite_action_setup_node_valid",
            lambda d: write_composite_action(
                d,
                "setup",
                f"    - uses: Actions/Setup-Node@{setup_node_sha} # v4\n"
                "      with:\n"
                f"        node-version: {seed_version}\n",
            ),
        )
        def mutate_dependabot_alt_allowed_limit(d: pathlib.Path) -> None:
            dep_path = d / ".github" / "dependabot.yml"
            text = dep_path.read_text(encoding="utf-8")
            pat = re.compile(r"^(\s*open-pull-requests-limit:\s*)(\S+)", re.M)
            if not pat.search(text):
                raise AssertionError("mutation regex not matched in dependabot.yml: open-pull-requests-limit")

            def _flip_limit(mm: re.Match[str]) -> str:
                cur = _unquote_uses(mm.group(2))
                nxt = "1" if cur == "3" else "3"
                return mm.group(1) + nxt

            dep_path.write_text(pat.sub(_flip_limit, text), encoding="utf-8")

        expect_pass(
            "pos_dependabot_allowed_limit_alt",
            mutate_dependabot_alt_allowed_limit,
        )
        expect_pass(
            "pos_setup_node_non_dash_form",
            lambda d: append_wf(
                d,
                "      - name: Non-dash setup-node valid\n"
                f"        uses: actions/setup-node@{setup_node_sha} # v4\n"
                "        with:\n"
                f"          node-version: {seed_version}\n",
            ),
        )
        expect_pass(
            "pos_setup_node_flow_form",
            lambda d: append_wf(
                d,
                f"      - {{uses: actions/setup-node@{setup_node_sha}, with: {{node-version: {seed_version}}}}}\n",
            ),
        )
        expect_pass(
            "pos_setup_node_block_flow_with",
            lambda d: append_wf(
                d,
                "      - name: Block step with flow with\n"
                f"        uses: actions/setup-node@{setup_node_sha} # v4\n"
                f"        with: {{node-version: {seed_version}}}\n",
            ),
        )
        expect_pass(
            "pos_dependabot_comment",
            lambda d: replace_in(
                d / ".github" / "dependabot.yml",
                "updates:\n",
                "# auto-merge: false is documented only as a comment\nupdates:\n",
                1,
            ),
        )

        # klaw-gov rev/--locked/--force & SPEC.md contract controls (#50, INV-03/INV-08/INV-10;
        # token-level seed mutation from the live ci.yml install line, #53)
        def mutate_gov_install(
            d: pathlib.Path,
            mutate: Callable[[list[str]], list[str] | str],
        ) -> None:
            """Rewrite the validated klaw-gov install shell line via token-level mutation (#53)."""
            path = d / ci_rel
            raw = path.read_text(encoding="utf-8")
            lineno, shell_line = _find_klaw_gov_install_shell_line(raw, ci_rel)
            lines = raw.splitlines(keepends=True)
            raw_line = lines[lineno - 1]
            # INV-10 (#53 review item 1): the mutation must land on the executable part of
            # the line. A trailing YAML comment repeating the install line would otherwise
            # win the rightmost search, so the mutation would only edit the comment copy.
            # strip_yaml_comment returns a prefix of raw_line, so offsets stay aligned.
            # Block-scalar run values keep a hash as literal shell text, so the seed itself
            # then contains it and the executable region cannot hold it; fall back to the
            # raw line there. Either way the seed must occur exactly once (fail-closed).
            #
            # #53 review item 3 - which "ambiguous" assert is reachable:
            #   * discovery (`_find_klaw_gov_install_shell_line`) raises when the workflow
            #     holds != 1 valid install line; that is the reachable ambiguity guard and
            #     contrast pair 3 (`neg_klaw_gov_duplicate_install_line`) pins it.
            #   * the `region.count(shell_line) != 1` guard below is a defensive invariant:
            #     `_validate_klaw_gov_install_line` rejects compound/`&&`-chained run text,
            #     so one physical line can only yield one occurrence of the parsed seed in
            #     its own executable region (measured: plain+comment, quoted+comment and
            #     block-scalar fixtures all give code_cnt/raw_cnt == 1). It is kept
            #     fail-closed rather than dropped so a future validator admitting a repeated
            #     seed fails loudly instead of rewriting only the first copy.
            code_region = strip_yaml_comment(raw_line).rstrip()
            region = code_region if shell_line in code_region else raw_line
            idx = region.find(shell_line)
            if idx < 0 or region.count(shell_line) != 1:
                raise AssertionError(
                    f"mutation seed not found in {ci_rel}: line {lineno} does not contain "
                    "exactly one copy of the parsed shell text"
                )
            tokens = shlex.split(shell_line, comments=True)
            mutated = mutate(tokens)
            new_shell = shlex.join(mutated) if isinstance(mutated, list) else mutated
            # If the live line is double-quoted (`run: "..."`), escape any newly introduced
            # inner double quotes so YAML stays valid under `yaml.safe_load` (validNB-2).
            prefix_s = raw_line[:idx].lstrip()
            if (
                isinstance(mutated, str)
                and '"' in new_shell
                and re.search(r'run\s*:\s*"$', prefix_s)
            ):
                new_shell = new_shell.replace("\\", "\\\\").replace('"', '\\"')
            lines[lineno - 1] = raw_line[:idx] + new_shell + raw_line[idx + len(shell_line):]
            path.write_text("".join(lines), encoding="utf-8")

        def _drop_gov_flag(tokens: list[str], flag: str) -> list[str]:
            if tokens.count(flag) != 1:
                raise AssertionError(f"mutation seed missing flag {flag!r}: {tokens!r}")
            return [tok for tok in tokens if tok != flag]

        def _replace_gov_flag_value(tokens: list[str], flag: str, new_flag: str, new_value: str) -> list[str]:
            out: list[str] = []
            replaced = 0
            i = 0
            while i < len(tokens):
                tok = tokens[i]
                if tok == flag:
                    if i + 1 >= len(tokens):
                        raise AssertionError(f"mutation seed flag {flag!r} missing value: {tokens!r}")
                    out.extend([new_flag, new_value])
                    i += 2
                    replaced += 1
                elif tok.startswith(flag + "="):
                    out.append(f"{new_flag}={new_value}")
                    i += 1
                    replaced += 1
                else:
                    out.append(tok)
                    i += 1
            if replaced != 1:
                raise AssertionError(f"mutation seed expected exactly 1 {flag!r} flag, found {replaced}: {tokens!r}")
            return out

        def _reorder_gov_tokens(tokens: list[str]) -> list[str]:
            alternatives = [
                [
                    "cargo",
                    "install",
                    "klaw-gov",
                    f"--git={PINNED_KLAW_GOV_REPO}",
                    f"--rev={PINNED_KLAW_GOV_REV}",
                    "--locked",
                    "--force",
                ],
                [
                    "cargo",
                    "install",
                    "--locked",
                    "--force",
                    "klaw-gov",
                    f"--rev={PINNED_KLAW_GOV_REV}",
                    f"--git={PINNED_KLAW_GOV_REPO}",
                ],
            ]
            for alt in alternatives:
                if alt != tokens:
                    return alt
            raise AssertionError(f"mutation seed has no distinct equivalent reordering: {tokens!r}")

        gov_cases: list[tuple[str, Callable[[pathlib.Path], None], str]] = [
            (
                "neg_klaw_gov_missing_install",
                lambda d: mutate_gov_install(d, lambda _toks: "echo skip"),
                "governance pin gate vacuous",
            ),
            (
                "neg_klaw_gov_missing_force",
                lambda d: mutate_gov_install(d, lambda toks: _drop_gov_flag(toks, "--force")),
                "must include `--force`",
            ),
            (
                "neg_klaw_gov_missing_locked",
                lambda d: mutate_gov_install(d, lambda toks: _drop_gov_flag(toks, "--locked")),
                "must include `--locked`",
            ),
            (
                "neg_klaw_gov_wrong_rev",
                lambda d: mutate_gov_install(
                    d,
                    lambda toks: _replace_gov_flag_value(
                        toks, "--rev", "--rev", "2670d2956ed19b6203a64683e5bc88a574944634"
                    ),
                ),
                f"must pin exact `--rev {PINNED_KLAW_GOV_REV}`",
            ),
            (
                "neg_klaw_gov_tag_instead_of_rev",
                lambda d: mutate_gov_install(
                    d, lambda toks: _replace_gov_flag_value(toks, "--rev", "--tag", PINNED_KLAW_GOV_TAG)
                ),
                "not `--tag",
            ),
            (
                "neg_klaw_gov_or_true_bypass",
                lambda d: mutate_gov_install(d, lambda toks: shlex.join(toks) + " || true"),
                "standalone simple command",
            ),
            (
                "neg_klaw_gov_echo_spoof",
                lambda d: mutate_gov_install(d, lambda toks: f'echo "{shlex.join(toks)}"'),
                "must invoke `cargo install` directly",
            ),
            (
                "neg_klaw_gov_wrong_repo",
                lambda d: mutate_gov_install(
                    d,
                    lambda toks: _replace_gov_flag_value(
                        toks, "--git", "--git", "https://github.com/example/klaw-spec"
                    ),
                ),
                f"must pin `--git {PINNED_KLAW_GOV_REPO}`",
            ),
            (
                "neg_spec_md_stale_v0_1_0",
                lambda d: replace_in(
                    d / "SPEC.md",
                    f"`klaw-lean4/klaw-spec@{PINNED_KLAW_GOV_TAG}` (`{PINNED_KLAW_GOV_REV}`)",
                    "`klaw-lean4/klaw-spec@v0.1.0`",
                    1,
                ),
                "SPEC.md",
            ),
            (
                "neg_spec_md_rev_drift",
                lambda d: replace_in(
                    d / "SPEC.md",
                    PINNED_KLAW_GOV_REV,
                    "2670d2956ed19b6203a64683e5bc88a574944634",
                    1,
                ),
                "SPEC.md",
            ),
        ]
        for case, mutate, expect in gov_cases:
            expect_fail(case, mutate, expect)

        expect_fail(
            "neg_spec_md_stale_v0_outside_governance_bullet",
            lambda d: replace_in(
                d / "SPEC.md",
                "- **Build Tools**:",
                "- **Legacy contract**: `klaw-lean4/klaw-spec@v0.1.0`.\n- **Build Tools**:",
                1,
            ),
            f"SPEC.md:{spec_anchor_line('- **Build Tools**:')}: stale pre-v2 `klaw-spec@v0.1.0` reference",
        )
        expect_fail(
            "neg_spec_md_stale_v1_in_section_paragraph",
            lambda d: replace_in(
                d / "SPEC.md",
                "## Verification\n",
                "## Verification\n\nHistorical note: governance was once pinned to "
                "`klaw-lean4/klaw-spec@v1.0.0`.\n",
                1,
            ),
            f"SPEC.md:{spec_anchor_line('## Verification') + 2}: stale pre-v2 `klaw-spec@v1.0.0` reference",
        )
        # validNB-1: backtick-less sentence-final period, two stale refs on one line, and a
        # second stale line must all be reported with exact 1-based `SPEC.md:<line>:` prefixes
        # (kills rstrip-dot, 0-based enumerate, and first-hit `break` mutants).
        spec_append_line = len(spec_seed_lines) + 1
        expect_fail(
            "neg_spec_md_stale_sentence_period_and_multiline_all_reported",
            lambda d: append_spec_lines(
                d,
                "Historical pins: klaw-lean4/klaw-spec@v0.1.0. Older: `klaw-lean4/klaw-spec@v1`.",
                "Another stale pin: klaw-lean4/klaw-spec@v1.0.0.",
            ),
            (
                f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
                f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v1` reference",
                f"SPEC.md:{spec_append_line + 1}: stale pre-v2 `klaw-spec@v1.0.0` reference",
            ),
        )
        # validNB-2: non-canonical stale spellings (A3-A9) must fail closed with exact lines.
        expect_fail(
            "neg_spec_md_stale_dot_git_suffix",
            lambda d: append_spec_lines(d, "Legacy clone pin: klaw-lean4/klaw-spec.git@v0.1.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
        )
        expect_fail(
            "neg_spec_md_stale_missing_v_prefix",
            lambda d: append_spec_lines(d, "Legacy semver pin: klaw-lean4/klaw-spec@1.0.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@1.0.0` reference",
        )
        expect_fail(
            "neg_spec_md_stale_dotless_major_tag",
            lambda d: append_spec_lines(d, "Legacy major pin: klaw-lean4/klaw-spec@v1."),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v1` reference",
        )
        expect_fail(
            "neg_spec_md_stale_uppercase_v_tag",
            lambda d: append_spec_lines(d, "Legacy tag: klaw-lean4/klaw-spec@V0.1.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@V0.1.0` reference",
        )
        expect_fail(
            "neg_spec_md_stale_uppercase_repo_name",
            lambda d: append_spec_lines(d, "Legacy repo casing: KLAW-SPEC@v0.1.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
        )
        expect_fail(
            "neg_spec_md_stale_prose_parenthetical",
            lambda d: append_spec_lines(d, "- **Legacy**: `klaw-spec` (`v0.1.0`) contract."),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
        )
        expect_fail(
            "neg_spec_md_stale_old_40hex_rev_standalone",
            lambda d: append_spec_lines(
                d, "Legacy revision: `2670d2956ed19b6203a64683e5bc88a574944634`"
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
        )
        expect_fail(
            "neg_spec_md_stale_prerelease_drift",
            lambda d: append_spec_lines(d, "Drifted tag: klaw-lean4/klaw-spec@v2.0.0-rc.1"),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@v2.0.0-rc.1` reference",
        )
        # validNB-3: the 40-hex skip guard routing `klaw-spec@<40-hex>` to HEX40_REF_RE and the
        # per-line `seen` dedupe must be observable with exact SPEC.md error counts (kills the
        # 40-hex-skip and dedupe mutants S2/S3).
        expect_fail(
            "neg_spec_md_non_pinned_40hex_attached_to_klaw_spec",
            lambda d: append_spec_lines(
                d, "Legacy revision attached: klaw-lean4/klaw-spec@2670d2956ed19b6203a64683e5bc88a574944634"
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_duplicate_stale_ref_same_line_reported_once",
            lambda d: append_spec_lines(
                d, "Repeated pin: klaw-lean4/klaw-spec@v0.1.0 and `klaw-lean4/klaw-spec.git@v0.1.0`."
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        # validNB-2: remaining non-canonical stale/floating spellings must fail closed with the
        # exact 1-based line and exactly one error (backtick-split `@`, URL paths, `--tag` flag,
        # floating branch/short-SHA refs, annotated and multi-line parentheses).
        expect_fail(
            "neg_spec_md_stale_backtick_split_at",
            lambda d: append_spec_lines(d, "Legacy: `klaw-lean4/klaw-spec` @ `v0.1.0`"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_stale_backtick_tight_at",
            lambda d: append_spec_lines(d, "Legacy: `klaw-lean4/klaw-spec`@`v0.1.0`"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_stale_releases_tag_url",
            lambda d: append_spec_lines(
                d, "https://github.com/klaw-lean4/klaw-spec/releases/tag/v0.1.0"
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_stale_tree_url",
            lambda d: append_spec_lines(d, "https://github.com/klaw-lean4/klaw-spec/tree/v1.0.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v1.0.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_tag_flag",
            lambda d: append_spec_lines(
                d,
                "cargo install --git https://github.com/klaw-lean4/klaw-spec --tag v0.1.0 klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_floating_branch_ref",
            lambda d: append_spec_lines(d, "Floating pin: klaw-lean4/klaw-spec@develop"),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@develop` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_letter_short_sha_ref",
            lambda d: append_spec_lines(d, "Short rev: klaw-lean4/klaw-spec@a670d295"),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@a670d295` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_stale_parenthetical_annotated",
            lambda d: append_spec_lines(d, "- **Legacy**: `klaw-spec` (`v0.1.0`, deprecated) contract."),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_stale_parenthetical_at",
            lambda d: append_spec_lines(d, "Legacy: klaw-lean4/klaw-spec(@v0.1.0)"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_stale_parenthetical_multiline",
            lambda d: append_spec_lines(d, "- **Legacy**: `klaw-spec`", "(`v0.1.0`)"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        # validNB-1: a 40-hex revision explicitly bound to another owner/repo is that repo's
        # pin and must pass, while one bound to klaw-spec must still fail.
        expect_pass(
            "pos_spec_md_other_repo_40hex_pinned_paren",
            lambda d: append_spec_lines(
                d,
                "- **Build Tools**: `klaw-lean4/klaw-lean4@v0.1.0` "
                "(`f76fa0980123456789abcdef0123456789abcdef`).",
            ),
        )
        expect_pass(
            "pos_spec_md_other_repo_40hex_action_ref",
            lambda d: append_spec_lines(
                d, "- uses: actions/checkout@3d3c42e5a1b2c3d4e5f60718293a4b5c6d7e8f90"
            ),
        )
        expect_fail(
            "neg_spec_md_klaw_spec_pinned_tag_stale_40hex_paren",
            lambda d: append_spec_lines(
                d,
                f"- **Legacy**: `klaw-lean4/klaw-spec@{PINNED_KLAW_GOV_TAG}` "
                "(`2670d2956ed19b6203a64683e5bc88a574944634`)",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        # validNB-3: uppercase pinned revisions must normalize and pass (kills S4).
        expect_pass(
            "pos_spec_md_uppercase_pinned_rev",
            lambda d: append_spec_lines(
                d, f"Current revision (uppercase): {PINNED_KLAW_GOV_REV.upper()}"
            ),
        )
        expect_pass(
            "pos_spec_md_current_v2_outside_governance_bullet",
            lambda d: replace_in(
                d / "SPEC.md",
                "- **Build Tools**:",
                f"- **Governance tooling**: `klaw-lean4/klaw-spec@{PINNED_KLAW_GOV_TAG}` "
                f"(`{PINNED_KLAW_GOV_REV}`).\n- **Build Tools**:",
                1,
            ),
        )
        expect_pass(
            "pos_spec_md_unversioned_repo_url_and_pinned_forms",
            lambda d: append_spec_lines(
                d,
                "Upstream repository: https://github.com/klaw-lean4/klaw-spec.git (unversioned).",
                f"Current pin restated: `klaw-spec` (`{PINNED_KLAW_GOV_TAG}`), "
                f"rev `{PINNED_KLAW_GOV_REV}`, direct `klaw-lean4/klaw-spec@{PINNED_KLAW_GOV_REV}`.",
            ),
        )
        expect_pass(
            "pos_klaw_gov_reordered_flags",
            lambda d: mutate_gov_install(d, _reorder_gov_tokens),
        )
        # Round-4 validNB-1: CLI flags must be scoped to klaw-spec lines (no false positives on
        # other repos), while klaw-spec `--tag v2.0.0` (mutable tag vs `--rev`) and short `--rev`
        # fail closed; other-repo `/commit/<40hex>` URLs, annotated `(tag, <40hex>)` parens, and
        # `--git .../owner/repo --rev <40hex>` pass cleanly.
        expect_pass(
            "pos_spec_md_other_repo_cli_tag_and_branch",
            lambda d: append_spec_lines(
                d,
                "Build CLI: `cargo install --git https://github.com/klaw-lean4/klaw-lean4 --tag v0.1.0 klaw-tools`",
                "Clone CLI: `git clone --branch develop https://github.com/klaw-lean4/klaw-web.git`",
            ),
        )
        expect_pass(
            "pos_spec_md_klaw_spec_cli_pinned_rev",
            lambda d: append_spec_lines(
                d,
                f"Gov CLI: `cargo install --locked --force --git {PINNED_KLAW_GOV_REPO} --rev {PINNED_KLAW_GOV_REV} klaw-gov`",
            ),
        )
        expect_pass(
            "pos_spec_md_other_repo_40hex_commit_url_annotated_and_cli_rev",
            lambda d: append_spec_lines(
                d,
                "Commit URL: https://github.com/klaw-lean4/klaw-lean4/commit/111111111123456789abcdef0123456789abcdef",
                "- **Tools**: `klaw-lean4/klaw-lean4` (`v0.1.0`, `222222222223456789abcdef0123456789abcdef`).",
                "CLI rev: `cargo install --git https://github.com/klaw-lean4/klaw-lean4 --rev 333333333323456789abcdef0123456789abcdef klaw-tools`",
            ),
        )
        expect_fail(
            "neg_spec_md_cli_tag_even_when_pinned_tag",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git {PINNED_KLAW_GOV_REPO} --tag {PINNED_KLAW_GOV_TAG} klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@{PINNED_KLAW_GOV_TAG}` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_short_rev",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git {PINNED_KLAW_GOV_REPO} --rev 2670d295 klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@2670d295` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_multiline_continuation_branch",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git {PINNED_KLAW_GOV_REPO} \\",
                "  --branch develop klaw-gov",
            ),
            f"SPEC.md:{spec_append_line + 1}: non-pinned `klaw-spec@develop` reference",
            spec_errors=1,
        )
        # Round-4 validNB-2: 3-segment `klaw-lean4/klaw-spec/<subpath>` 40-hex & tag refs,
        # `/archive/refs/heads/*.tar.gz`, `/compare/<a>...<b>`, `` `klaw-spec` (`@v0.1.0`) ``, and
        # unbackticked `` `klaw-spec` (develop) `` must all fail closed.
        expect_fail(
            "neg_spec_md_three_segment_klaw_spec_subpath_40hex",
            lambda d: append_spec_lines(
                d,
                "Subpath rev: klaw-lean4/klaw-spec/klaw-gov@2670d2956ed19b6203a64683e5bc88a574944634",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_four_segment_klaw_spec_deep_subpath_40hex",
            lambda d: append_spec_lines(
                d,
                "Deep subpath rev: klaw-lean4/klaw-spec/crates/klaw-gov@2670d2956ed19b6203a64683e5bc88a574944634",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_three_segment_klaw_spec_subpath_tag_and_40hex_paren",
            lambda d: append_spec_lines(
                d,
                "Subpath paren: `klaw-lean4/klaw-spec/klaw-gov@v0.1.0` (`2670d2956ed19b6203a64683e5bc88a574944634`)",
            ),
            (
                f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
                f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
                "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            ),
            spec_errors=2,
        )
        expect_fail(
            "neg_spec_md_three_segment_klaw_spec_subpath_tag",
            lambda d: append_spec_lines(d, "Subpath tag: klaw-lean4/klaw-spec/klaw-gov@v0.1.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_archive_refs_heads_tarball",
            lambda d: append_spec_lines(
                d,
                "https://github.com/klaw-lean4/klaw-spec/archive/refs/heads/develop.tar.gz",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@develop` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_compare_url_stale_range",
            lambda d: append_spec_lines(
                d,
                "https://github.com/klaw-lean4/klaw-spec/compare/v0.1.0...v1.0.0",
            ),
            (
                f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
                f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v1.0.0` reference",
            ),
            spec_errors=2,
        )
        expect_fail(
            "neg_spec_md_parenthetical_backticked_at_tag",
            lambda d: append_spec_lines(d, "- **Legacy**: `klaw-spec` (`@v0.1.0`)"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_parenthetical_unbackticked_branch",
            lambda d: append_spec_lines(d, "- **Floating**: `klaw-spec` (develop)"),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@develop` reference",
            spec_errors=1,
        )
        # Round-4 validNB-3: kill R3_S1 (`.git` strip in `_repo_mentions_klaw_spec`), R3_S2
        # (`.lower()` in `_repo_mentions_klaw_spec`), and R3_S3 (`findings.sort` across mixed
        # 40-hex line followed by tag-ref line).
        expect_fail(
            "neg_spec_md_dot_git_attached_non_pinned_40hex",
            lambda d: append_spec_lines(
                d,
                "Dot-git rev: klaw-lean4/klaw-spec.git@2670d2956ed19b6203a64683e5bc88a574944634",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_uppercase_repo_attached_non_pinned_40hex",
            lambda d: append_spec_lines(
                d,
                "Uppercase rev: klaw-lean4/KLAW-SPEC@2670d2956ed19b6203a64683e5bc88a574944634",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_mixed_40hex_then_tag_sorted_by_line",
            lambda d: append_spec_lines(
                d,
                "First line 40hex: 2670d2956ed19b6203a64683e5bc88a574944634",
                "Second line tag: klaw-lean4/klaw-spec@v0.1.0",
            ),
            (
                f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
                "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
                f"SPEC.md:{spec_append_line + 1}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            ),
            spec_errors=2,
            expect_ordered=True,
        )
        # Round-5 validNB-1 (#issuecomment-8306526426): CLI/`--rev` binding must be command-scoped
        # rather than span/line-scoped, and single/double-quoted flag values must fail closed.
        # (a) Fail-open 1: an earlier other-repo mention on the same line must NOT exempt a later
        #     non-pinned `klaw-spec` `--rev <40hex>` command (and vice versa when `--rev` precedes `--git`).
        expect_fail(
            "neg_spec_md_other_repo_prefix_does_not_exempt_klaw_spec_rev",
            lambda d: append_spec_lines(
                d,
                f"klaw-lean4/klaw-lean4 and cargo install --git {PINNED_KLAW_GOV_REPO} "
                "--rev 2670d2956ed19b6203a64683e5bc88a574944634 klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_other_repo_prefix_does_not_exempt_klaw_spec_rev_before_git",
            lambda d: append_spec_lines(
                d,
                f"klaw-lean4/klaw-lean4; cargo install --rev 2670d2956ed19b6203a64683e5bc88a574944634 "
                f"--git {PINNED_KLAW_GOV_REPO} klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_pass(
            "pos_spec_md_klaw_spec_prose_then_other_repo_cli_rev",
            lambda d: append_spec_lines(
                d,
                "klaw-spec is pinned; cargo install --git https://github.com/klaw-lean4/klaw-lean4 "
                "--rev 333333333323456789abcdef0123456789abcdef klaw-tools",
            ),
        )
        expect_pass(
            "pos_spec_md_klaw_spec_prose_then_other_repo_rev_before_git",
            lambda d: append_spec_lines(
                d,
                "klaw-spec is pinned; cargo install --rev '333333333323456789abcdef0123456789abcdef' "
                "--git https://github.com/klaw-lean4/klaw-lean4 klaw-tools",
            ),
        )
        # (b) Fail-open 2: single-quoted and double-quoted CLI `--tag` / `--branch` / `--rev` values
        #     on `klaw-spec` commands must fail closed while other-repo quoted flags pass.
        expect_fail(
            "neg_spec_md_cli_single_quoted_tag",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git {PINNED_KLAW_GOV_REPO} --tag 'v0.1.0' klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_double_quoted_branch_equals",
            lambda d: append_spec_lines(
                d,
                f'cargo install --git {PINNED_KLAW_GOV_REPO} --branch="develop" klaw-gov',
            ),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@develop` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_quoted_non_pinned_40hex_rev",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git {PINNED_KLAW_GOV_REPO} --rev '2670d2956ed19b6203a64683e5bc88a574944634' klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_pass(
            "pos_spec_md_other_repo_quoted_cli_flags",
            lambda d: append_spec_lines(
                d,
                "Other quoted CLI: `cargo install --git https://github.com/klaw-lean4/klaw-lean4 --tag 'v0.1.0' klaw-tools` "
                'and `git clone --branch="develop" https://github.com/klaw-lean4/klaw-web.git`',
            ),
        )
        # (c) Fail-closed false positive: an other-repo CLI `--tag`/`--branch` command sharing a
        #     logical line with a `klaw-spec` mention must pass cleanly, while a mixed line whose
        #     `klaw-spec` command actually uses `--tag` must still fail closed.
        expect_pass(
            "pos_spec_md_klaw_spec_mention_same_line_other_repo_cli_tag",
            lambda d: append_spec_lines(
                d,
                "klaw-spec is pinned; cargo install --git https://github.com/klaw-lean4/klaw-lean4 --tag v0.1.0 klaw-tools",
                f"`klaw-lean4/klaw-spec@{PINNED_KLAW_GOV_TAG}` && cargo install --tag 'v0.1.0' --git https://github.com/klaw-lean4/klaw-lean4 klaw-tools",
            ),
        )
        expect_fail(
            "neg_spec_md_other_repo_then_klaw_spec_cli_tag_same_line",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git https://github.com/klaw-lean4/klaw-lean4 --tag v0.1.0 klaw-tools; "
                f"cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_pass(
            "pos_spec_md_klaw_spec_and_other_repo_rev_before_url",
            lambda d: append_spec_lines(
                d,
                "klaw-spec and mycli --rev 333333333323456789abcdef0123456789abcdef https://github.com/klaw-lean4/klaw-lean4",
            ),
        )
        expect_fail(
            "neg_spec_md_other_repo_and_klaw_spec_rev_before_url",
            lambda d: append_spec_lines(
                d,
                f"klaw-lean4/klaw-lean4 and mycli --rev 2670d2956ed19b6203a64683e5bc88a574944634 {PINNED_KLAW_GOV_REPO}",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        # Round-6 validNB-1 (#issuecomment-8308462390): a backticked CLI flag value
        # (--tag `v0.1.0`, --branch `develop`, --tag=`v0.1.0`, --rev `<40hex>`) must stay
        # in the flag's command segment so the `bval` group of KLAW_SPEC_CLI_FLAG_RE is
        # reachable (kills the `bval`-removal mutant). Other repos' backticked flag values
        # (including a backticked `--rev <40hex>` exemption) must pass without false positives.
        expect_fail(
            "neg_spec_md_cli_backticked_tag",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git {PINNED_KLAW_GOV_REPO} --tag `v0.1.0` klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_backticked_branch",
            lambda d: append_spec_lines(d, "klaw-spec --branch `develop`"),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@develop` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_backticked_tag_equals",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git {PINNED_KLAW_GOV_REPO} --tag=`v0.1.0` klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_backticked_non_pinned_40hex_rev",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git {PINNED_KLAW_GOV_REPO} "
                "--rev `2670d2956ed19b6203a64683e5bc88a574944634` klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_pass(
            "pos_spec_md_other_repo_backticked_cli_flags",
            lambda d: append_spec_lines(
                d,
                "Other backticked tag: cargo install --git https://github.com/klaw-lean4/klaw-lean4 "
                "--tag `v0.1.0` klaw-tools",
                "Other backticked branch: git clone --branch `develop` "
                "https://github.com/klaw-lean4/klaw-web.git",
                "Other backticked rev: cargo install --git https://github.com/klaw-lean4/klaw-lean4 "
                "--rev `333333333323456789abcdef0123456789abcdef` klaw-tools",
            ),
        )
        # Round-6 validNB-2 (#issuecomment-8308462390): pin the per-segment binding precision
        # that the self-tests did not cover (kills the 6 remaining SURVIVED mutants: backtick,
        # `;`/`|`/`&`, and colon segment separators, `cargo install`/`git clone` invocation
        # boundaries, and nearest-before / nearest-after binding direction). Each probe puts an
        # other-repo mention before the boundary and a klaw-spec mention after the flag, so the
        # flag is only bound to klaw-spec when the boundary is honored.
        expect_fail(
            "neg_spec_md_cli_flag_binds_after_backtick_separator",
            lambda d: append_spec_lines(d, "`klaw-lean4/klaw-lean4` --tag v0.1.0 klaw-spec"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_flag_binds_after_semicolon_separator",
            lambda d: append_spec_lines(d, "klaw-lean4/klaw-lean4; --tag v0.1.0 klaw-spec"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_flag_binds_after_pipe_separator",
            lambda d: append_spec_lines(d, "klaw-lean4/klaw-lean4 | --tag v0.1.0 klaw-spec"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_flag_binds_after_ampersand_separator",
            lambda d: append_spec_lines(d, "klaw-lean4/klaw-lean4 & --tag v0.1.0 klaw-spec"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_flag_binds_after_colon_separator",
            lambda d: append_spec_lines(d, "klaw-lean4/klaw-lean4: --tag v0.1.0 klaw-spec"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_flag_binds_after_cargo_install_boundary",
            lambda d: append_spec_lines(
                d,
                f"klaw-lean4/klaw-lean4 cargo install --tag v0.1.0 --git {PINNED_KLAW_GOV_REPO} klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_flag_binds_after_git_clone_boundary",
            lambda d: append_spec_lines(
                d,
                "klaw-lean4/klaw-lean4 git clone --branch develop "
                "https://github.com/klaw-lean4/klaw-spec.git",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@develop` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_flag_nearest_before_is_klaw_spec",
            lambda d: append_spec_lines(d, "klaw-lean4/klaw-lean4, klaw-spec --tag v0.1.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_pass(
            "pos_spec_md_cli_flag_nearest_before_is_other_repo",
            lambda d: append_spec_lines(d, "klaw-spec, klaw-lean4/klaw-lean4 --tag v0.1.0"),
        )
        expect_fail(
            "neg_spec_md_cli_flag_nearest_after_is_klaw_spec",
            lambda d: append_spec_lines(d, "--tag v0.1.0 klaw-spec, klaw-lean4/klaw-lean4"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_pass(
            "pos_spec_md_cli_flag_nearest_after_is_other_repo",
            lambda d: append_spec_lines(d, "--tag v0.1.0 klaw-lean4/klaw-lean4, klaw-spec"),
        )
        # Round-7 validNB-1 (#issuecomment-8309896171): quoted/backticked slash branch/tag values
        # (`feature/foo`, `release/v1`) and a backslash-newline line continuation between a CLI
        # flag and its value must fail closed on klaw-spec commands, while other-repo controls
        # with the same spellings still pass (INV-10).
        expect_fail(
            "neg_spec_md_cli_single_quoted_slash_branch",
            lambda d: append_spec_lines(d, "klaw-spec --branch 'feature/foo'"),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@feature/foo` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_double_quoted_slash_tag",
            lambda d: append_spec_lines(
                d,
                f'cargo install --git {PINNED_KLAW_GOV_REPO} --tag "release/v1" klaw-gov',
            ),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@release/v1` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_backticked_slash_branch",
            lambda d: append_spec_lines(d, "klaw-spec --branch `feature/foo`"),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@feature/foo` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_backticked_slash_tag",
            lambda d: append_spec_lines(d, "klaw-spec --tag `release/v1`"),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@release/v1` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_other_repo_then_klaw_spec_quoted_slash_branch_same_line",
            lambda d: append_spec_lines(
                d,
                "cargo install --git https://github.com/klaw-lean4/klaw-lean4 --branch 'feature/foo' "
                f"klaw-tools; cargo install --git {PINNED_KLAW_GOV_REPO} --branch 'release/v1' klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@release/v1` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_line_continuation_flag_value",
            lambda d: append_spec_lines(d, "klaw-spec --tag \\\nv0.1.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_line_continuation_backticked_flag_value",
            lambda d: append_spec_lines(d, "klaw-spec --tag \\\n`v0.1.0`"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_line_continuation_quoted_slash_branch",
            lambda d: append_spec_lines(
                d,
                f"cargo install --git {PINNED_KLAW_GOV_REPO} --branch \\\n'feature/foo' klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned `klaw-spec@feature/foo` reference",
            spec_errors=1,
        )
        expect_pass(
            "pos_spec_md_other_repo_quoted_slash_branch",
            lambda d: append_spec_lines(
                d,
                "Other slash branch: cargo install --git https://github.com/klaw-lean4/klaw-lean4 "
                "--branch 'feature/foo' klaw-tools",
            ),
        )
        expect_pass(
            "pos_spec_md_other_repo_backticked_slash_tag",
            lambda d: append_spec_lines(
                d,
                "Other slash tag: cargo install --git https://github.com/klaw-lean4/klaw-lean4 "
                "--tag `release/v1` klaw-tools",
            ),
        )
        expect_pass(
            "pos_spec_md_klaw_spec_prose_then_other_repo_backticked_slash_branch",
            lambda d: append_spec_lines(
                d,
                "klaw-spec is pinned; cargo install --git https://github.com/klaw-lean4/klaw-lean4 "
                "--branch `feature/foo` klaw-tools",
            ),
        )
        expect_pass(
            "pos_spec_md_other_repo_line_continuation_tag_value",
            lambda d: append_spec_lines(
                d,
                "cargo install --git https://github.com/klaw-lean4/klaw-lean4 --tag \\\nv0.1.0 klaw-tools",
            ),
        )
        expect_pass(
            "pos_spec_md_other_repo_line_continuation_backticked_tag_value",
            lambda d: append_spec_lines(
                d,
                "cargo install --git https://github.com/klaw-lean4/klaw-lean4 --tag \\\n`v0.1.0` klaw-tools",
            ),
        )
        # Round-8 validNB-1 (#issuecomment-8311631719): markdown prose apostrophes (`repo's`,
        # `Don't`, `It's`) must not open a shell quote span and swallow later separators; the
        # unpaired apostrophe previously merged the whole line into one segment so an earlier
        # other-repo mention exempted a following klaw-spec --tag/--rev, and an earlier klaw-spec
        # mention falsely flagged an other-repo CLI example.
        expect_fail(
            "neg_spec_md_prose_apostrophe_other_repo_then_klaw_spec_tag",
            lambda d: append_spec_lines(
                d,
                "Other repo's example: klaw-lean4/klaw-lean4; cargo install --tag v0.1.0 "
                f"--git {PINNED_KLAW_GOV_REPO} klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_prose_apostrophe_other_repo_then_klaw_spec_rev",
            lambda d: append_spec_lines(
                d,
                "Other repo's example: klaw-lean4/klaw-lean4; cargo install "
                "--rev 2670d2956ed19b6203a64683e5bc88a574944634 "
                f"--git {PINNED_KLAW_GOV_REPO} klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: non-pinned klaw-spec revision "
            "`2670d2956ed19b6203a64683e5bc88a574944634` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_prose_apostrophe_its_other_repo_then_klaw_spec_tag",
            lambda d: append_spec_lines(
                d,
                "It's pinned; klaw-lean4/klaw-lean4 cargo install --tag v0.1.0 "
                f"--git {PINNED_KLAW_GOV_REPO} klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_pass(
            "pos_spec_md_prose_apostrophe_dont_other_repo_cli_tag",
            lambda d: append_spec_lines(
                d,
                "Don't unpin klaw-spec; cargo install --tag v0.1.0 "
                "--git https://github.com/klaw-lean4/klaw-lean4 klaw-tools",
            ),
        )
        expect_fail(
            "neg_spec_md_prose_apostrophe_with_later_quoted_flag_value",
            lambda d: append_spec_lines(
                d,
                "repo's note: klaw-lean4/klaw-lean4; --tag 'v0.1.0' "
                f"--git {PINNED_KLAW_GOV_REPO} klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        # Round-8 validNB-2 (#issuecomment-8311631719): _SPEC_GAP's backslash-newline branch
        # (kills M15) and _CLI_FLAG_SEP's `=`-then-whitespace allowance (kills M16; also locks the
        # `--tag= <value>` / `--tag = <value>` spellings that the gate has been rejecting).
        expect_fail(
            "neg_spec_md_stale_line_continuation_at_tag",
            lambda d: append_spec_lines(d, "klaw-lean4/klaw-spec \\", "@v0.1.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_stale_line_continuation_parenthetical",
            lambda d: append_spec_lines(d, "`klaw-spec` \\", "(`v0.1.0`)"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_tag_equals_space_backticked_value",
            lambda d: append_spec_lines(d, "klaw-spec --tag= `v0.1.0`"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_tag_equals_space_plain_value",
            lambda d: append_spec_lines(d, "klaw-spec --tag= v0.1.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_cli_tag_space_equals_space_value",
            lambda d: append_spec_lines(d, "klaw-spec --tag = v0.1.0"),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        # Round-9 validNB-1 (#issuecomment-8312437497): pin the two quote-guard branches of
        # `_quote_closes_later` (kills M19 always-True and M20 word-internal-apostrophe-as-closer).
        # An unpaired prose quote (`See '…` / `See "…`) or an opening quote whose only later `'`
        # is a word-internal apostrophe (`repo's`) must not swallow the `;` separator, otherwise
        # the earlier other-repo mention exempts the following klaw-spec `--tag`.
        expect_fail(
            "neg_spec_md_unpaired_single_quote_prose_other_repo_then_klaw_spec_tag",
            lambda d: append_spec_lines(
                d,
                "See 'pinned example: klaw-lean4/klaw-lean4; cargo install --tag v0.1.0 "
                f"--git {PINNED_KLAW_GOV_REPO} klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_unpaired_double_quote_prose_other_repo_then_klaw_spec_tag",
            lambda d: append_spec_lines(
                d,
                'See "pinned example: klaw-lean4/klaw-lean4; cargo install --tag v0.1.0 '
                f'--git {PINNED_KLAW_GOV_REPO} klaw-gov',
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_fail(
            "neg_spec_md_opening_quote_with_word_internal_apostrophe_then_klaw_spec_tag",
            lambda d: append_spec_lines(
                d,
                "See 'pinned repo's example: klaw-lean4/klaw-lean4; cargo install --tag v0.1.0 "
                f"--git {PINNED_KLAW_GOV_REPO} klaw-gov",
            ),
            f"SPEC.md:{spec_append_line}: stale pre-v2 `klaw-spec@v0.1.0` reference",
            spec_errors=1,
        )
        expect_pass(
            "pos_spec_md_unpaired_quote_prose_other_repo_cli_tag",
            lambda d: append_spec_lines(
                d,
                "See 'pinned example: klaw-lean4/klaw-lean4; cargo install --tag v0.1.0 "
                "--git https://github.com/klaw-lean4/klaw-lean4 klaw-tools",
            ),
        )

        # INV-10 regression control (#53): equivalent `--git=`/`--rev=` reformatting of the live
        # ci.yml install line must not break seed discovery (previously 9 `mutation seed not found`
        # failures); every gov install negative control must still be killed on that base.
        reformat_base = base / "pos_klaw_gov_reformatted_seed"
        try:
            shutil.copytree(pos_dir, reformat_base)
            mutate_gov_install(reformat_base, _reorder_gov_tokens)
            reformatted_raw = (reformat_base / ci_rel).read_text(encoding="utf-8")
            _, reformatted_shell = _find_klaw_gov_install_shell_line(reformatted_raw, ci_rel)
            if "--git=" not in reformatted_shell or "--rev=" not in reformatted_shell:
                raise AssertionError(
                    f"reformatted seed did not yield `--git=`/`--rev=` tokens: {reformatted_shell!r}"
                )
            reformatted_root_errs = check_root(reformat_base)
            if reformatted_root_errs:
                raise AssertionError(f"equivalent reformatted install line must pass: {reformatted_root_errs}")
        except Exception as exc:  # noqa: BLE001 - report fixture mutation drift as failure
            failures.append(f"self-test positive control `pos_klaw_gov_reformatted_seed` failed: {exc}")
        else:
            reformatted_neg_ran = 0
            for case, mutate, expect in gov_cases:
                if not case.startswith("neg_klaw_gov_"):
                    continue
                reformatted_neg_ran += 1
                counts["negative"] += 1
                reformat_case = base / f"reformat_{case}"
                try:
                    shutil.copytree(reformat_base, reformat_case)
                    mutate(reformat_case)
                except Exception as exc:  # noqa: BLE001 - report fixture mutation drift as failure
                    failures.append(
                        f"self-test reformatted-seed control `{case}` mutation failed: {exc}"
                    )
                    continue
                errs = check_root(reformat_case)
                if not errs:
                    failures.append(
                        f"self-test reformatted-seed control `{case}` unexpectedly passed"
                    )
                elif not any(expect in e for e in errs):
                    failures.append(
                        f"self-test reformatted-seed control `{case}` failed without expected error "
                        f"{expect!r}: {errs}"
                    )
            if reformatted_neg_ran != 8:
                failures.append(
                    f"self-test reformatted-seed control expected 8 neg_klaw_gov_* cases, ran {reformatted_neg_ran}"
                )
            counts["positive"] += 1

        # Canonical synthetic step templates for the three contrast-pair fixtures below.
        # They replace the whole live install step span so the fixtures do not depend on how
        # ci.yml spells that step: unquoted/quoted inline `run:`, block-scalar `run: |`,
        # compact `- run:`, flow mapping `- {...}`, or an existing trailing comment copy
        # (BLK-1, #53 review).
        gov_tokens = [
            "cargo",
            "install",
            "--locked",
            "--force",
            "--git",
            PINNED_KLAW_GOV_REPO,
            "--rev",
            PINNED_KLAW_GOV_REV,
            "klaw-gov",
        ]
        gov_shell = shlex.join(gov_tokens)
        gov_comment_step = "{ind}- name: Install klaw-gov\n{ind}  run: {shell}  # {shell}\n"
        gov_block_step = (
            "{ind}- name: Install klaw-gov\n"
            "{ind}  run: |\n"
            "{ind}    {shell}  # {shell}\n"
        )

        def _gov_step_span(lines: list[str], lineno: int) -> tuple[int, int, str]:
            """Return (start, end, indent) of the YAML step containing 1-based `lineno`."""
            idx = lineno - 1
            run_indent = len(lines[idx]) - len(lines[idx].lstrip(" "))
            if lines[idx].lstrip(" ").startswith("- "):
                step_start = idx
                step_indent = run_indent
            else:
                step_start = -1
                for j in range(idx - 1, -1, -1):
                    cand = lines[j]
                    cand_stripped = cand.lstrip(" ")
                    if not cand_stripped:
                        continue
                    cand_indent = len(cand) - len(cand_stripped)
                    is_item = cand_stripped.startswith("- ") or cand_stripped.rstrip("\r\n") == "-"
                    if cand_indent < run_indent and is_item:
                        step_start = j
                        break
                if step_start < 0:
                    raise AssertionError(f"install step start not found above line {lineno}")
                step_indent = len(lines[step_start]) - len(lines[step_start].lstrip(" "))
            min_end = max(step_start + 1, idx + 1)
            step_end = min_end
            while step_end < len(lines):
                cand = lines[step_end]
                cand_tok = cand.strip()
                if not cand_tok or cand_tok.startswith("#"):
                    step_end += 1
                    continue
                if len(cand) - len(cand.lstrip(" ")) <= step_indent:
                    break
                step_end += 1
            while step_end > min_end:
                tail_tok = lines[step_end - 1].strip()
                if not tail_tok or tail_tok.startswith("#"):
                    step_end -= 1
                else:
                    break
            return step_start, step_end, " " * step_indent

        def _replace_gov_step(d: pathlib.Path, template: str) -> None:
            path = d / ci_rel
            raw = path.read_text(encoding="utf-8")
            lineno, _shell = _find_klaw_gov_install_shell_line(raw, ci_rel)
            lines = raw.splitlines(keepends=True)
            start, end, indent = _gov_step_span(lines, lineno)
            new_step = template.format(ind=indent, shell=gov_shell)
            if not new_step.endswith("\n"):
                new_step += "\n"
            path.write_text("".join(lines[:start] + [new_step] + lines[end:]), encoding="utf-8")

        # INV-10 regression control (#53 review item 1, BLK-1): duplicating the install line
        # into a trailing YAML comment must not move seed discovery onto the comment copy.
        # Positive control: the comment copy leaves the gate green and discovery selects the
        # executable copy. Negative control: mutating the seed reaches the executable part, so
        # the --locked control is killed.
        comment_copy_case = base / "pos_klaw_gov_comment_copy_seed"
        try:
            shutil.copytree(pos_dir, comment_copy_case)
            _replace_gov_step(comment_copy_case, gov_comment_step)
            comment_ci = comment_copy_case / ci_rel
            comment_raw = comment_ci.read_text(encoding="utf-8")
            if comment_raw.count(gov_shell) != 2:
                raise AssertionError(
                    "comment-copy fixture must hold the executable line and its comment copy, got "
                    f"{comment_raw.count(gov_shell)} occurrences"
                )
            comment_pos_errs = check_root(comment_copy_case)
            if comment_pos_errs:
                raise AssertionError(
                    f"comment-copy fixture must pass unchanged: {comment_pos_errs}"
                )
            comment_shell = _find_klaw_gov_install_shell_line(comment_raw, ci_rel)[1]
            if comment_shell != gov_shell:
                raise AssertionError(
                    "seed discovery must select the executable copy, not the comment: "
                    f"{comment_shell!r}"
                )
            mutate_gov_install(comment_copy_case, lambda toks: _drop_gov_flag(toks, "--locked"))
            comment_after = comment_ci.read_text(encoding="utf-8")
            comment_lines = [ln for ln in comment_after.splitlines() if f"# {gov_shell}" in ln]
            if len(comment_lines) != 1 or "--locked" in comment_lines[0].split("#", 1)[0]:
                raise AssertionError(
                    "mutation must reach the executable part of the line: "
                    f"{comment_after!r}"
                )
            comment_neg_errs = check_root(comment_copy_case)
            if not any("must include" in e and "--locked" in e for e in comment_neg_errs):
                raise AssertionError(
                    f"comment-copy negative control must be killed: {comment_neg_errs}"
                )
        except Exception as exc:  # noqa: BLE001 - report fixture mutation drift as failure
            failures.append(
                "self-test comment-copy control `pos_klaw_gov_comment_copy_seed` failed: "
                f"{exc}"
            )
        else:
            counts["positive"] += 1
            counts["negative"] += 1

        # INV-10 (#53 review item 1) contrast pair 2: a block-scalar run value keeps a hash
        # as literal shell text, so the parsed seed itself contains it and the executable
        # region cannot hold it. The rewrite must fall back to the raw line there instead of
        # failing closed, and the mutation must still reach the executable copy.
        block_dir = base / "pos_klaw_gov_block_scalar_hash_seed"
        try:
            shutil.copytree(pos_dir, block_dir)
            _replace_gov_step(block_dir, gov_block_step)
            block_ci = block_dir / ci_rel
            block_raw = block_ci.read_text(encoding="utf-8")
            _, block_shell = _find_klaw_gov_install_shell_line(block_raw, ci_rel)
            if block_shell != f"{gov_shell}  # {gov_shell}":
                raise AssertionError(
                    f"block-scalar seed must keep the literal hash: {block_shell!r}"
                )
            block_errors = check_root(block_dir)
            if block_errors:
                raise AssertionError(
                    f"block-scalar install with literal hash must still pass: {block_errors}"
                )
            mutate_gov_install(block_dir, lambda toks: _drop_gov_flag(toks, "--locked"))
            block_mutated = check_root(block_dir)
            if not any("must include" in e and "--locked" in e for e in block_mutated):
                raise AssertionError(
                    f"block-scalar --locked drop must be killed: {block_mutated}"
                )
        except Exception as exc:  # noqa: BLE001 - report fixture mutation drift as failure
            failures.append(
                "self-test block-scalar control `pos_klaw_gov_block_scalar_hash_seed` failed: "
                f"{exc}"
            )
        else:
            counts["positive"] += 1
            counts["negative"] += 1

        # INV-10 (#53 review item 3) contrast pair 3: the reachable ambiguity guard is the
        # discovery-time "expected exactly 1 valid install line" assert. Duplicating the
        # whole install step must make seed discovery fail closed instead of silently
        # rewriting whichever copy it happened to pick.
        def _assert_duplicate_install_found_2(dup_test_raw: str) -> None:
            try:
                dup_found = _find_klaw_gov_install_shell_line(dup_test_raw, ci_rel)
            except AssertionError as exc:
                if "expected exactly 1 valid" not in str(exc) or "found 2" not in str(exc):
                    raise AssertionError(
                        "duplicate install line must fail closed on the ambiguity guard: "
                        f"{exc}"
                    ) from exc
            else:
                raise AssertionError(
                    f"duplicate install line must not resolve to a single seed: {dup_found!r}"
                )

        dup_dir = base / "neg_klaw_gov_duplicate_install_line"
        try:
            shutil.copytree(pos_dir, dup_dir)
            dup_ci = dup_dir / ci_rel
            dup_raw = dup_ci.read_text(encoding="utf-8")
            dup_lines = dup_raw.splitlines(keepends=True)
            dup_lineno, _dup_shell = _find_klaw_gov_install_shell_line(dup_raw, ci_rel)
            step_start, step_end, _step_indent = _gov_step_span(dup_lines, dup_lineno)
            dup_step_text = "".join(dup_lines[step_start:step_end])
            if not dup_step_text.endswith("\n"):
                dup_step_text += "\n"
            dup_ci.write_text(
                "".join(dup_lines[:step_end])
                + dup_step_text
                + "".join(dup_lines[step_end:]),
                encoding="utf-8",
            )
            dup_raw = dup_ci.read_text(encoding="utf-8")
            _assert_duplicate_install_found_2(dup_raw)
        except Exception as exc:  # noqa: BLE001 - report fixture mutation drift as failure
            failures.append(
                "self-test duplicate-install control `neg_klaw_gov_duplicate_install_line` failed: "
                f"{exc}"
            )
        else:
            counts["negative"] += 1

        # Round-3 validNB-1 & validNB-2 (#issuecomment-8305120980):
        # 1) C16: pure YAML comment at `indent <= step_indent` inside the install step must not
        #    truncate `_gov_step_span` above `run:` (leaving an orphaned second install line).
        # 2) C7 compact `- run: <shell>` and C8 flow `- {name: ..., run: "..."}` must work cleanly
        #    through `_gov_step_span` / `_replace_gov_step` (kills M1 `startswith("- ")` branch).
        # 3) C1/C8 outer double-quoted `run: "<shell>"` must escape inner quotes on
        #    `neg_klaw_gov_echo_spoof` so YAML stays valid while `check_root` rejects it.
        # 4) Triple-install ambiguity (`found 3` vs `found 2`) must be rejected by the exact
        #    `found 2` check in `neg_klaw_gov_duplicate_install_line` (kills M8).
        c16_step = (
            "{ind}- name: Install klaw-gov\n"
            "{ind}# comment at step_indent inside step\n"
            "{ind}  run: {shell}\n"
        )
        c7_compact_step = "{ind}- run: {shell}\n"
        c1_dquoted_step = '{ind}- name: Install klaw-gov\n{ind}  run: "{shell}"\n'
        c8_flow_step = '{ind}- {{name: "Install klaw-gov", run: "{shell}"}}\n'
        for form_name, form_tpl, is_dquoted in (
            ("pos_klaw_gov_c16_inner_step_indent_comment", c16_step, False),
            ("pos_klaw_gov_c7_compact_dash_run_step", c7_compact_step, False),
            ("pos_klaw_gov_c1_double_quoted_echo_spoof_yaml", c1_dquoted_step, True),
            ("pos_klaw_gov_c8_flow_double_quoted_echo_spoof_yaml", c8_flow_step, True),
        ):
            form_dir = base / form_name
            try:
                shutil.copytree(pos_dir, form_dir)
                _replace_gov_step(form_dir, form_tpl)
                if check_root(form_dir):
                    raise AssertionError(f"{form_name} baseline check_root failed: {check_root(form_dir)}")
                if not is_dquoted:
                    # Re-replacing from the form exercises `_gov_step_span` on C16 and C7 (`- run:`),
                    # and calling `_find_klaw_gov_install_shell_line` verifies zero orphaned duplicate
                    # `run:` line remained behind (kills VNB1_C16 and VNB2_M1).
                    _replace_gov_step(form_dir, gov_comment_step)
                    if check_root(form_dir):
                        raise AssertionError(
                            f"{form_name} post-_replace_gov_step had orphaned/invalid lines: {check_root(form_dir)}"
                        )
                    _find_klaw_gov_install_shell_line(
                        (form_dir / ci_rel).read_text(encoding="utf-8"), ci_rel
                    )
                else:
                    if form_name == "pos_klaw_gov_c8_flow_double_quoted_echo_spoof_yaml":
                        c8_span_dir = base / "pos_klaw_gov_c8_flow_span_replace"
                        shutil.copytree(form_dir, c8_span_dir)
                        _replace_gov_step(c8_span_dir, gov_comment_step)
                        if check_root(c8_span_dir):
                            raise AssertionError(
                                f"{form_name} post-_replace_gov_step had orphaned/invalid lines: {check_root(c8_span_dir)}"
                            )
                        _find_klaw_gov_install_shell_line(
                            (c8_span_dir / ci_rel).read_text(encoding="utf-8"), ci_rel
                        )
                    mutate_gov_install(form_dir, lambda toks: f'echo "{shlex.join(toks)}"')
                    mut_raw = (form_dir / ci_rel).read_text(encoding="utf-8")
                    if 'run: "echo \\"' not in mut_raw:
                        raise AssertionError(
                            f"double-quoted `run:` must escape inner quotes on echo spoof: {mut_raw!r}"
                        )
                    try:
                        import yaml as _yaml  # type: ignore[import-untyped]
                    except ImportError:
                        pass
                    else:
                        _yaml.safe_load(mut_raw)
                    echo_errs = check_root(form_dir)
                    if not any("must invoke `cargo install` directly" in e for e in echo_errs):
                        raise AssertionError(f"double-quoted echo spoof must fail closed: {echo_errs}")
            except Exception as exc:  # noqa: BLE001
                failures.append(f"self-test step-form control `{form_name}` failed: {exc}")
            else:
                counts["positive"] += 1
                if is_dquoted:
                    counts["negative"] += 1

        # Round-4 validNB-1 (#issuecomment-8309116644):
        # Pure YAML comment lines at `indent <= step_indent` (including column 0) AFTER `run:`
        # followed by a further step key (`env:`) must not truncate `_gov_step_span`, while
        # trailing inter-step comment headers after the step's last real key must not be swallowed.
        c16b_post_run_comment_step = (
            "{ind}- name: Install klaw-gov\n"
            "{ind}  run: {shell}\n"
            "{ind}# comment at step_indent after run\n"
            "# comment at column 0 after run\n"
            "{ind}  env:\n"
            '{ind}    KLAW_GOV_STEP_SPAN_SENTINEL: "1"\n'
            "{ind}# trailing inter-step comment header must be preserved\n"
        )
        c16b_dir = base / "pos_klaw_gov_c16b_post_run_comment_before_step_key"
        try:
            shutil.copytree(pos_dir, c16b_dir)
            _replace_gov_step(c16b_dir, c16b_post_run_comment_step)
            c16b_ci = c16b_dir / ci_rel
            c16b_seeded = c16b_ci.read_text(encoding="utf-8")
            try:
                import yaml as _yaml  # type: ignore[import-untyped]
            except ImportError:
                _yaml = None
            if _yaml is not None:
                _yaml.safe_load(c16b_seeded)
            if check_root(c16b_dir):
                raise AssertionError(
                    f"c16b post-run comment fixture baseline check_root failed: {check_root(c16b_dir)}"
                )
            _replace_gov_step(c16b_dir, c8_flow_step)
            c16b_replaced = c16b_ci.read_text(encoding="utf-8")
            if "KLAW_GOV_STEP_SPAN_SENTINEL" in c16b_replaced:
                raise AssertionError(
                    "post-`run:` comment truncated `_gov_step_span` and left trailing `env:` orphaned"
                )
            if "# trailing inter-step comment header must be preserved" not in c16b_replaced:
                raise AssertionError(
                    "`_gov_step_span` swallowed the trailing inter-step comment header"
                )
            if _yaml is not None:
                _yaml.safe_load(c16b_replaced)
            if check_root(c16b_dir):
                raise AssertionError(
                    f"c16b post-replace check_root failed: {check_root(c16b_dir)}"
                )
            _find_klaw_gov_install_shell_line(c16b_replaced, ci_rel)
            mutate_gov_install(c16b_dir, lambda toks: _drop_gov_flag(toks, "--locked"))
            if _yaml is not None:
                _yaml.safe_load(c16b_ci.read_text(encoding="utf-8"))
            c16b_neg_errs = check_root(c16b_dir)
            if not any("must include" in e and "--locked" in e for e in c16b_neg_errs):
                raise AssertionError(
                    f"c16b post-replace `--locked` negative control must be killed: {c16b_neg_errs}"
                )
        except Exception as exc:  # noqa: BLE001
            failures.append(
                "self-test post-run comment span control "
                f"`pos_klaw_gov_c16b_post_run_comment_before_step_key` failed: {exc}"
            )
        else:
            counts["positive"] += 1
            counts["negative"] += 1

        # Verify `found 2` vs `found 3` specificity on `_assert_duplicate_install_found_2` (kills M8).
        triple_dir = base / "neg_klaw_gov_triple_install_line_count_check"
        try:
            shutil.copytree(pos_dir, triple_dir)
            triple_ci = triple_dir / ci_rel
            t_raw = triple_ci.read_text(encoding="utf-8")
            t_lines = t_raw.splitlines(keepends=True)
            t_lineno, _ = _find_klaw_gov_install_shell_line(t_raw, ci_rel)
            t_start, t_end, _ = _gov_step_span(t_lines, t_lineno)
            t_step = "".join(t_lines[t_start:t_end])
            if not t_step.endswith("\n"):
                t_step += "\n"
            triple_ci.write_text(
                "".join(t_lines[:t_end]) + t_step + t_step + "".join(t_lines[t_end:]),
                encoding="utf-8",
            )
            try:
                _assert_duplicate_install_found_2(triple_ci.read_text(encoding="utf-8"))
            except AssertionError as exc:
                if "found 3" not in str(exc):
                    raise AssertionError(
                        f"triple install line must be rejected by `found 2` check with `found 3`: {exc}"
                    ) from exc
            else:
                raise AssertionError("triple install line unexpectedly passed `found 2` check")
        except Exception as exc:  # noqa: BLE001
            failures.append(
                f"self-test triple-install control `neg_klaw_gov_triple_install_line_count_check` failed: {exc}"
            )
        else:
            counts["negative"] += 1

    return failures, counts["negative"], counts["positive"]


def run_all(root: pathlib.Path) -> list[str]:
    errors: list[str] = []
    self_test_failures, _, _ = run_self_tests(root)
    errors.extend(self_test_failures)
    errors.extend(check_root(root))
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Supply-chain pinning gate (workflow SHA pins, dependabot.yml, Node contract).",
        allow_abbrev=False,
    )
    ap.add_argument("--root", default=None, help="Repository root (defaults to parent of scripts/)")
    args = ap.parse_args()
    root = pathlib.Path(args.root).resolve() if args.root else pathlib.Path(__file__).resolve().parent.parent

    try:
        failures, neg_count, pos_count = run_self_tests(root)
        errors = check_root(root)
        errors.extend(failures)
    except Exception as exc:  # noqa: BLE001 - fail closed with a clean diagnostic
        print(f"FAIL: supply-chain check crashed: {exc}", file=sys.stderr)
        return 1
    if errors:
        for e in errors:
            print(f"FAIL: {e}", file=sys.stderr)
        print(f"supply-chain check failed: {len(errors)} issue(s)", file=sys.stderr)
        return 1
    wf_count, uses_count = check_workflows(root, [])
    version = _read_node_version(root, [])
    print(
        f"supply-chain check ok ({wf_count} workflow files, {uses_count} pinned uses, "
        f"dependabot github-actions+/ npm+/web weekly target develop, node {version}; "
        f"self-tests {neg_count} negative + {pos_count} positive ok)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
