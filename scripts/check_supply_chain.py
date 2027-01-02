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
4. Governance binary contract (#50, #53): `.github/workflows/ci.yml` must install
   `klaw-gov` in a reachable step of the `governance` job as a standalone simple
   `cargo install` command pinned to
   `--locked --force --git https://github.com/klaw-lean4/klaw-spec --rev 279ada60fc04653824f82a2191eab00d3f2f5e2d klaw-gov`
   (no `--tag`/`--branch` or shell control-operator bypasses; heredoc bodies,
   `if: false` jobs/steps, statically dead shell regions, trigger filters that
   exclude `develop` push/pull_request runs, and jobs skipped via a disabled
   `needs:` dependency do not satisfy the gate), malformed `klaw-gov` install
   lines anywhere in workflows/actions are rejected, and `SPEC.md` must
   document the same `klaw-lean4/klaw-spec@v2.0.0` (`279ada60fc04653824f82a2191eab00d3f2f5e2d`) baseline.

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


def _parse_block_scalar_indicator(raw_indicator: str, parent_indent: int) -> tuple[bool, int | None]:
    """Parse a YAML block scalar header (`|`, `>`, `|2`, `>-2`, `|2+`) and explicit content indent."""
    cleaned = _strip_node_props(raw_indicator.strip())
    m = re.match(r"^[|>](?:[+-]?([1-9]\d*)|([1-9]\d*)[+-]?|[+-]?)$", cleaned)
    if not m:
        return False, None
    digit = m.group(1) or m.group(2)
    return True, (parent_indent + int(digit) if digit else None)


def _block_key_parent_indent(stripped: str, indent: int) -> tuple[int, re.Match[str] | None]:
    """Return `(mapping_key_indent, dash_match)` for a line that may start with `- `."""
    dm = re.match(r"^(\s*)(-\s+)(.*)$", stripped)
    if not dm:
        return indent, None
    rest = dm.group(3)
    # Bare sequence block scalar (`- |`) indents relative to `-`; `- key: |` indents relative to `key:`.
    if re.match(r"^[|>]", _strip_node_props(rest)):
        return len(dm.group(1)), dm
    return len(dm.group(1)) + len(dm.group(2)), dm


def _workflow_code_lines(raw: str) -> list[tuple[int, str]]:
    """(1-based line number, comment-stripped line) outside YAML block scalars and blank lines."""
    out: list[tuple[int, str]] = []
    block_re = re.compile(r":\s*([|>](?:[+-]?\d*|\d*[+-]?))\s*$")
    seq_block_re = re.compile(r"^(\s*)-\s+([|>](?:[+-]?\d*|\d*[+-]?))\s*$")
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
        sm = seq_block_re.match(stripped)
        if sm:
            ok_blk, explicit_indent = _parse_block_scalar_indicator(sm.group(2), len(sm.group(1)))
            if ok_blk:
                block_parent_indent = len(sm.group(1))
                block_content_indent = explicit_indent
                in_block = True
                continue
        bm = block_re.search(stripped)
        if bm:
            key_indent, dm = _block_key_parent_indent(stripped, indent)
            ok_blk, explicit_indent = _parse_block_scalar_indicator(bm.group(1), key_indent)
            if ok_blk:
                if dm is not None:
                    out.append((lineno, f"{dm.group(1)}-"))
                block_parent_indent = key_indent
                block_content_indent = explicit_indent
                in_block = True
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


def _decode_ansi_c_quoted(s: str, i: int) -> tuple[str, int]:
    """Decode a bash `$'…'` body starting just after the opening quote (#55).

    Returns `(decoded, index_after_closing_quote)`; an unterminated body decodes
    to end of string. ANSI-C escapes (`\\xHH`, octal, `\\uHHHH`, `\\cX`, simple
    escapes) are resolved; unknown escapes keep their backslash, as bash does.
    """
    simple = {
        "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n",
        "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
    }
    out: list[str] = []
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "'":
            return "".join(out), i + 1
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= n:
            out.append("\\")
            i += 1
            break
        nxt = s[i + 1]
        if nxt in simple:
            out.append(simple[nxt])
            i += 2
        elif nxt == "x":
            j = i + 2
            while j < n and j < i + 4 and s[j] in "0123456789abcdefABCDEF":
                j += 1
            if j == i + 2:
                out.append("\\x")
                i += 2
            else:
                out.append(chr(int(s[i + 2 : j], 16)))
                i = j
        elif nxt in "01234567":
            j = i + 1
            while j < n and j < i + 4 and s[j] in "01234567":
                j += 1
            out.append(chr(int(s[i + 1 : j], 8) & 0xFF))
            i = j
        elif nxt in ("u", "U"):
            width = 4 if nxt == "u" else 8
            digits = s[i + 2 : i + 2 + width]
            if len(digits) == width and all(c in "0123456789abcdefABCDEF" for c in digits):
                try:
                    out.append(chr(int(digits, 16)))
                except ValueError:
                    out.append("\\" + nxt + digits)
                i += 2 + width
            else:
                out.append("\\" + nxt)
                i += 2
        elif nxt == "c" and i + 2 < n:
            ctrl = s[i + 2]
            out.append("\x7f" if ctrl == "?" else chr(ord(ctrl.upper()) & 0x1F))
            i += 3
        else:
            out.append("\\" + nxt)
            i += 2
    return "".join(out), i


def _scan_double_quoted_word(s: str, j: int) -> tuple[str, int]:
    """Decode a shell double-quoted segment body starting just after the quote."""
    out: list[str] = []
    n = len(s)
    while j < n and s[j] != '"':
        if s[j] == "\\" and j + 1 < n and s[j + 1] in ('"', "\\", "$", "`"):
            out.append(s[j + 1])
            j += 2
        else:
            out.append(s[j])
            j += 1
    if j < n and s[j] == '"':
        j += 1
    return "".join(out), j


def _heredoc_delimiters(shell_line: str) -> list[tuple[str, bool]]:
    """Return `(delimiter, strip_tabs)` pairs for heredocs opened on a shell line (#53, #55)."""
    out: list[tuple[str, bool]] = []
    i = 0
    n = len(shell_line)
    quote: str | None = None
    while i < n:
        ch = shell_line[i]
        if quote is not None:
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if ch == "$" and i + 1 < n and shell_line[i + 1] == "'":
            # ANSI-C quoting: `\'` does not terminate the string (#55).
            _, i = _decode_ansi_c_quoted(shell_line, i + 2)
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "#" and (i == 0 or shell_line[i - 1] in " \t;&|()"):
            break
        if shell_line.startswith("$((", i) or (
            shell_line.startswith("((", i) and (i == 0 or shell_line[i - 1] != "$")
        ):
            # Arithmetic expansion/command: `<<` is a shift operator, not a heredoc (#55).
            j = i + 1 if shell_line[i] == "$" else i
            depth = 0
            while j < n:
                cj = shell_line[j]
                if cj == "\\":
                    j += 2
                    continue
                if cj == "'":
                    k = shell_line.find("'", j + 1)
                    j = n if k < 0 else k + 1
                    continue
                if cj == '"':
                    j += 1
                    while j < n and shell_line[j] != '"':
                        j += 2 if shell_line[j] == "\\" else 1
                    if j < n:
                        j += 1
                    continue
                if cj == "(":
                    depth += 1
                elif cj == ")":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
            i = j
            continue
        if shell_line.startswith("<<<", i):
            i += 3
            continue
        if shell_line.startswith("<<", i) and (i == 0 or shell_line[i - 1] != "<"):
            j = i + 2
            strip_tabs = False
            if j < n and shell_line[j] == "-":
                strip_tabs = True
                j += 1
            while j < n and shell_line[j] in " \t":
                j += 1
            if j >= n or shell_line[j] == "#" or shell_line[j] in ";&|()<>":
                i = j if j > i else i + 2
                continue
            delim_parts: list[str] = []
            saw_word = False
            while j < n and shell_line[j] not in " \t\r\n;&|()<>":
                cj = shell_line[j]
                if cj == "$" and j + 1 < n and shell_line[j + 1] in ("'", '"'):
                    # `$'…'` (ANSI-C) / `$"…"` (locale) quoted delimiter segment:
                    # bash applies quote removal, so the `$` is not literal (#55).
                    saw_word = True
                    if shell_line[j + 1] == "'":
                        decoded, j = _decode_ansi_c_quoted(shell_line, j + 2)
                    else:
                        decoded, j = _scan_double_quoted_word(shell_line, j + 2)
                    delim_parts.append(decoded)
                elif cj == "'":
                    k = shell_line.find("'", j + 1)
                    if k < 0:
                        delim_parts.append(shell_line[j + 1 :])
                        saw_word = True
                        j = n
                        break
                    delim_parts.append(shell_line[j + 1 : k])
                    saw_word = True
                    j = k + 1
                elif cj == '"':
                    saw_word = True
                    decoded, j = _scan_double_quoted_word(shell_line, j + 1)
                    delim_parts.append(decoded)
                elif cj == "\\":
                    if j + 1 < n:
                        delim_parts.append(shell_line[j + 1])
                        saw_word = True
                        j += 2
                    else:
                        j += 1
                else:
                    delim_parts.append(cj)
                    saw_word = True
                    j += 1
            if saw_word:
                out.append(("".join(delim_parts), strip_tabs))
            i = j if j > i else i + 2
            continue
        i += 1
    return out


def _collect_workflow_run_shell_lines(raw: str, rel: str, errors: list[str]) -> list[tuple[int, str]]:
    """Extract `(lineno, shell_line)` entries from every `run:` step in a workflow/action YAML file.

    Heredoc bodies (and their delimiter lines) inside `run: |` blocks are excluded (#53, #55).
    """
    out: list[tuple[int, str]] = []
    lines = raw.splitlines()
    in_run_block = False
    run_parent_indent = -1
    run_content_indent: int | None = None
    heredoc_queue: list[tuple[str, bool]] = []
    in_other_block = False
    other_parent_indent = -1
    other_content_indent: int | None = None
    run_key_re = re.compile(r"^['\"]?run['\"]?\s*:(.*)$")
    any_block_re = re.compile(r":\s*([|>](?:[+-]?\d*|\d*[+-]?))\s*$")

    for lineno, line in enumerate(lines, 1):
        if in_run_block:
            if not line.strip():
                if run_content_indent is not None and heredoc_queue:
                    delim, strip_tabs = heredoc_queue[0]
                    shell_empty = line[run_content_indent:] if len(line) >= run_content_indent else ""
                    cand_empty = shell_empty.lstrip("\t") if strip_tabs else shell_empty
                    if cand_empty.rstrip("\r") == delim:
                        heredoc_queue.pop(0)
                continue
            indent = len(line) - len(line.lstrip(" "))
            if run_content_indent is None:
                if indent > run_parent_indent:
                    run_content_indent = indent
                    shell_line = line[run_content_indent:]
                    out.append((lineno, shell_line))
                    heredoc_queue.extend(_heredoc_delimiters(shell_line))
                    continue
                in_run_block = False
                heredoc_queue = []
            elif indent >= run_content_indent:
                shell_line = line[run_content_indent:]
                if heredoc_queue:
                    delim, strip_tabs = heredoc_queue[0]
                    candidate = shell_line.lstrip("\t") if strip_tabs else shell_line
                    if candidate.rstrip("\r") == delim:
                        heredoc_queue.pop(0)
                    continue
                out.append((lineno, shell_line))
                heredoc_queue.extend(_heredoc_delimiters(shell_line))
                continue
            else:
                in_run_block = False
                run_content_indent = None
                heredoc_queue = []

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
        key_indent, _ = _block_key_parent_indent(stripped, indent)
        if cand == "-":
            cand = ""
        elif cand.startswith("- "):
            cand = cand[2:].lstrip(" ")
        cand = _strip_node_props(cand)
        m = run_key_re.match(cand)
        if m:
            raw_val = _strip_node_props(m.group(1).strip())
            ok_blk, explicit_indent = _parse_block_scalar_indicator(raw_val, key_indent)
            if ok_blk:
                in_run_block = True
                run_parent_indent = key_indent
                run_content_indent = explicit_indent
                heredoc_queue = []
            else:
                out.append((lineno, _unquote_uses(raw_val) if raw_val else ""))
            continue
        bm = any_block_re.search(stripped)
        if bm:
            ok_blk, explicit_indent = _parse_block_scalar_indicator(bm.group(1), key_indent)
            if ok_blk:
                in_other_block = True
                other_parent_indent = key_indent
                other_content_indent = explicit_indent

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
    ci_rel = ".github/workflows/ci.yml"
    for rel, path in scan_files:
        raw = path.read_text(encoding="utf-8")
        run_lines = _collect_workflow_run_shell_lines(raw, rel, errors)
        governance_lines = (
            _collect_klaw_gov_governance_run_lines(raw, run_lines) if rel == ci_rel else set()
        )
        for lineno, shell_line in run_lines:
            if _validate_klaw_gov_install_line(f"{rel}:{lineno}", shell_line, errors):
                if lineno in governance_lines:
                    install_steps += 1

    if install_steps == 0:
        errors.append(
            f"{ci_rel}: governance job has no reachable valid `cargo install --locked --force --git "
            f"{PINNED_KLAW_GOV_REPO} --rev {PINNED_KLAW_GOV_REV} klaw-gov` step found "
            "(governance pin gate vacuous; #50, #53, INV-03)"
        )

    spec_path = root / "SPEC.md"
    if not spec_path.is_file():
        errors.append("SPEC.md: missing (governance specification contract cannot be verified; #50, INV-03)")
        return PINNED_KLAW_GOV_REV

    spec_lines = spec_path.read_text(encoding="utf-8").splitlines()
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


def _yaml_double_quote_escape(s: str, i: int) -> tuple[str, int] | None:
    """Decode one YAML double-quoted escape at `s[i] == '\\\\'` (#55).

    Returns `(decoded, next_index)`, or None for an escape YAML does not define
    (including `\\xXX` / `\\uXXXX` / `\\UXXXXXXXX` hex forms).
    """
    if i + 1 >= len(s):
        return None
    nxt = s[i + 1]
    esc_map = {
        "0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t", "n": "\n",
        "v": "\v", "f": "\f", "r": "\r", "e": "\x1b", " ": " ", '"': '"',
        "/": "/", "\\": "\\", "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029",
    }
    if nxt in esc_map:
        return esc_map[nxt], i + 2
    width = {"x": 2, "u": 4, "U": 8}.get(nxt)
    if width is not None:
        digits = s[i + 2 : i + 2 + width]
        if len(digits) == width and re.fullmatch(r"[0-9a-fA-F]+", digits):
            try:
                return chr(int(digits, 16)), i + 2 + width
            except ValueError:
                return None
    return None


def _decode_yaml_if_scalar(raw_value: str) -> str:
    """Decode a single-line YAML scalar for `if:` into the GHA expression string."""
    s = _strip_node_props(raw_value.strip())
    if not s:
        return "null"
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        out: list[str] = []
        i = 0
        while i < len(inner):
            if inner[i] == "\\":
                decoded = _yaml_double_quote_escape(inner, i)
                if decoded is not None:
                    out.append(decoded[0])
                    i = decoded[1]
                    continue
            out.append(inner[i])
            i += 1
        return "".join(out)
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _is_static_false_if(raw_value: str) -> bool:
    """True when a GitHub Actions `if:` value is statically false (never runs; #53, #55).

    Recognizes YAML/GHA falsy literals (`false`, `0`, `''`, `""`, `null`, `~`, empty),
    constant equality/inequality comparisons (`1 == 2`, `'a' == 'b'`, `1 != 1`), and
    boolean compounds that are false for every assignment of their non-literal atoms
    via three-valued logic; anything not provably false stays reachable.
    """
    decoded = _decode_yaml_if_scalar(raw_value).strip()
    if not decoded:
        return True
    if decoded.startswith("${{") and decoded.endswith("}}"):
        decoded = decoded[3:-2].strip()
        if not decoded:
            return True
    low = decoded.lower()
    if low in ("false", "null", "~"):
        return True

    token_re = re.compile(
        r"&&|\|\||==|!=|<=|>=|<|>|!|\(|\)"
        r"|-?(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)"
        r"|'(?:''|[^'])*'|\"(?:\\.|[^\"])*\""
        r"|[A-Za-z_~][A-Za-z0-9_.-]*|\S"
    )
    tokens = token_re.findall(decoded)
    pos = 0

    def peek() -> str | None:
        return tokens[pos] if pos < len(tokens) else None

    def gha_truthy(val: tuple[str, Any]) -> bool | None:
        kind, v = val
        if kind == "unknown":
            return None
        if kind == "bool":
            return bool(v)
        if kind == "null":
            return False
        if kind == "num":
            return v != 0.0
        if kind == "str":
            return len(v) > 0
        return None

    def gha_num_coerce(val: tuple[str, Any]) -> float | None:
        kind, v = val
        if kind == "num":
            return float(v)
        if kind == "bool":
            return 1.0 if v else 0.0
        if kind == "null":
            return 0.0
        if kind == "str":
            s = v.strip()
            if not s:
                return 0.0
            try:
                return float(int(s, 16)) if s.lower().startswith(("0x", "-0x")) else float(s)
            except ValueError:
                return float("nan")
        return None

    def gha_eq(left: tuple[str, Any], right: tuple[str, Any]) -> bool | None:
        if left[0] == "unknown" or right[0] == "unknown":
            return None
        if left[0] == right[0]:
            if left[0] == "str":
                return left[1].lower() == right[1].lower()
            return left[1] == right[1]
        ln = gha_num_coerce(left)
        rn = gha_num_coerce(right)
        if ln is None or rn is None or ln != ln or rn != rn:
            return False
        return ln == rn

    def parse_or() -> tuple[str, Any]:
        nonlocal pos
        left = gha_truthy(parse_and())
        while peek() == "||":
            pos += 1
            right = gha_truthy(parse_and())
            left = (
                False
                if left is False and right is False
                else (True if left is True or right is True else None)
            )
        return ("unknown", None) if left is None else ("bool", left)

    def parse_and() -> tuple[str, Any]:
        nonlocal pos
        left = gha_truthy(parse_cmp())
        while peek() == "&&":
            pos += 1
            right = gha_truthy(parse_cmp())
            left = (
                False
                if left is False or right is False
                else (True if left is True and right is True else None)
            )
        return ("unknown", None) if left is None else ("bool", left)

    def parse_cmp() -> tuple[str, Any]:
        nonlocal pos
        left = parse_unary()
        while peek() in ("==", "!=", "<", "<=", ">", ">="):
            op = peek()
            pos += 1
            right = parse_unary()
            if op in ("==", "!="):
                eq = gha_eq(left, right)
                left = ("unknown", None) if eq is None else ("bool", eq if op == "==" else not eq)
            else:
                left = ("unknown", None)
        return left

    def parse_unary() -> tuple[str, Any]:
        nonlocal pos
        tok = peek()
        if tok == "!":
            pos += 1
            inner = gha_truthy(parse_unary())
            return ("unknown", None) if inner is None else ("bool", not inner)
        if tok == "(":
            pos += 1
            inner = parse_or()
            if peek() == ")":
                pos += 1
            return inner
        if tok is None:
            return ("unknown", None)
        pos += 1
        tlow = tok.lower()
        if tlow == "false":
            return ("bool", False)
        if tlow == "true":
            return ("bool", True)
        if tlow in ("null", "~"):
            return ("null", None)
        if len(tok) >= 2 and tok[0] == "'" and tok[-1] == "'":
            return ("str", tok[1:-1].replace("''", "'"))
        if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':
            return ("str", _decode_yaml_if_scalar(tok))
        if re.fullmatch(r"-?(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)", tok):
            try:
                num = float(int(tok, 16)) if tlow.startswith(("0x", "-0x")) else float(tok)
                return ("num", num)
            except ValueError:
                pass
        # Context dereference, function call, or unquoted expression tail: consume atom/call chain.
        while peek() is not None and peek() not in ("&&", "||", "==", "!=", "<", "<=", ">", ">=", ")"):
            if peek() == "(":
                depth = 0
                while peek() is not None:
                    if peek() == "(":
                        depth += 1
                    elif peek() == ")":
                        depth -= 1
                        pos += 1
                        if depth == 0:
                            break
                        continue
                    pos += 1
                continue
            pos += 1
        return ("unknown", None)

    if not tokens:
        return True
    result = gha_truthy(parse_or())
    return result is False and pos == len(tokens)


def _consume_yaml_quoted_scalar(
    raw_lines: list[str], start_idx: int, start_text: str
) -> tuple[str | None, list[int]]:
    """Consume a single- or multi-line YAML quoted scalar starting at `start_text[0]`."""
    q = start_text[0]
    extra_linenos: list[int] = []
    segments: list[str] = []
    cur_chars: list[str] = []
    line_idx = start_idx
    s = start_text
    pos = 1
    while True:
        n = len(s)
        escaped_newline = False
        while pos < n:
            ch = s[pos]
            if q == "'":
                if ch == "'":
                    if pos + 1 < n and s[pos + 1] == "'":
                        cur_chars.append("'")
                        pos += 2
                        continue
                    rest = strip_yaml_comment(s[pos + 1 :]).strip()
                    if rest:
                        return None, extra_linenos
                    segments.append("".join(cur_chars))
                    return "".join(segments), extra_linenos
                cur_chars.append(ch)
                pos += 1
            else:
                if ch == "\\":
                    if pos + 1 >= n:
                        escaped_newline = True
                        pos += 1
                        break
                    decoded = _yaml_double_quote_escape(s, pos)
                    if decoded is not None:
                        cur_chars.append(decoded[0])
                        pos = decoded[1]
                        continue
                    cur_chars.append(s[pos + 1])
                    pos += 2
                    continue
                if ch == '"':
                    rest = strip_yaml_comment(s[pos + 1 :]).strip()
                    if rest:
                        return None, extra_linenos
                    segments.append("".join(cur_chars))
                    return "".join(segments), extra_linenos
                cur_chars.append(ch)
                pos += 1
        seg = "".join(cur_chars)
        if line_idx > start_idx:
            seg = seg.lstrip(" \t")
        if not escaped_newline:
            seg = seg.rstrip(" \t")
        segments.append(seg)
        cur_chars = []
        line_idx += 1
        if line_idx >= len(raw_lines):
            return None, extra_linenos
        extra_linenos.append(line_idx + 1)
        nxt_raw = raw_lines[line_idx]
        if not nxt_raw.strip():
            segments.append("\n")
            s = ""
            pos = 0
            continue
        if not escaped_newline and (not segments or not segments[-1].endswith("\n")):
            segments.append(" ")
        s = nxt_raw.lstrip(" \t")
        pos = 0


def _workflow_code_lines_with_if_values(raw: str) -> list[tuple[int, str]]:
    """`_workflow_code_lines` plus surfaced `if:` values hidden by YAML folding (#55).

    Block-scalar (`if: >` / `if: |`), next-line (`if:` + newline + `false`),
    multiline quoted (`if: "\\n  false"`), and multiline plain (`if: ${{` / `false }}`)
    values are folded into one virtual single-line entry at the header line number,
    and their body/continuation lines are dropped.
    """
    raw_lines = raw.splitlines()
    code = dict(_workflow_code_lines(raw))
    if_key_re = re.compile(r"^(\s*)(-\s+)?(?:'if'|\"if\"|if)\s*:\s*(.*)$")
    raw_if_re = re.compile(r"^(\s*)(-\s+)?(?:'if'|\"if\"|if)\s*:(.*)$")
    seq_block_re = re.compile(r"^(\s*)-\s+([|>](?:[+-]?\d*|\d*[+-]?))\s*$")
    any_block_re = re.compile(r":\s*([|>](?:[+-]?\d*|\d*[+-]?))\s*$")
    consumed: set[int] = set()
    virtual: dict[int, str] = {}
    in_block = False
    block_parent_indent = 0
    block_content_indent: int | None = None
    for idx, raw_line in enumerate(raw_lines):
        lineno = idx + 1
        if lineno in consumed:
            continue
        stripped = strip_yaml_comment(raw_line).rstrip()
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        if in_block:
            # Inside another key's block scalar (e.g. `run: |` or `name: |`): an
            # `if:`-looking line there is data, not a job/step condition.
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

        sm = seq_block_re.match(stripped)
        if sm:
            ok_blk, explicit_indent = _parse_block_scalar_indicator(sm.group(2), len(sm.group(1)))
            if ok_blk:
                block_parent_indent = len(sm.group(1))
                block_content_indent = explicit_indent
                in_block = True
                continue

        m = if_key_re.match(stripped)
        if m is None:
            bm = any_block_re.search(stripped)
            if bm:
                b_key_indent, _ = _block_key_parent_indent(stripped, indent)
                ok_blk, explicit_indent = _parse_block_scalar_indicator(bm.group(1), b_key_indent)
                if ok_blk:
                    block_parent_indent = b_key_indent
                    block_content_indent = explicit_indent
                    in_block = True
            continue

        key_indent = len(m.group(1)) + (len(m.group(2)) if m.group(2) else 0)
        prefix = m.group(1) + (m.group(2) or "")
        value = _strip_node_props(m.group(3).strip())
        is_block, explicit_if_indent = _parse_block_scalar_indicator(value, key_indent)

        if is_block:
            body: list[str] = []
            body_linenos: list[int] = []
            blk_indent = explicit_if_indent
            for j in range(idx + 1, len(raw_lines)):
                nxt = raw_lines[j]
                if not nxt.strip():
                    continue
                n_indent = len(nxt) - len(nxt.lstrip(" "))
                if blk_indent is None:
                    if n_indent <= key_indent:
                        break
                    blk_indent = n_indent
                elif n_indent < blk_indent:
                    break
                body.append(nxt.strip())
                body_linenos.append(j + 1)
            folded = " ".join(body) if body else "null"
            virtual[lineno] = f"{prefix}if: {folded}"
            consumed.update(body_linenos)
            continue

        if not value:
            # Empty `if:` header (`if:\n  false`, `if:\n  "false"`, or empty `if:` = null).
            first_j: int | None = None
            for j in range(idx + 1, len(raw_lines)):
                nxt_stripped = strip_yaml_comment(raw_lines[j]).rstrip()
                if not nxt_stripped.strip():
                    continue
                n_indent = len(nxt_stripped) - len(nxt_stripped.lstrip(" "))
                if n_indent > key_indent:
                    first_j = j
                break
            if first_j is None:
                virtual[lineno] = f"{prefix}if: null"
                continue
            first_lstripped = _strip_node_props(raw_lines[first_j].lstrip(" \t"))
            if first_lstripped and first_lstripped[0] in ("'", '"'):
                decoded, extra = _consume_yaml_quoted_scalar(raw_lines, first_j, first_lstripped)
                consumed.add(first_j + 1)
                consumed.update(extra)
                virtual[lineno] = f"{prefix}if: {json.dumps(decoded) if decoded is not None else 'false'}"
                continue
            body = []
            body_linenos = []
            for j in range(first_j, len(raw_lines)):
                nxt_stripped = strip_yaml_comment(raw_lines[j]).rstrip()
                if not nxt_stripped.strip():
                    continue
                n_indent = len(nxt_stripped) - len(nxt_stripped.lstrip(" "))
                if n_indent <= key_indent:
                    break
                body.append(nxt_stripped.strip())
                body_linenos.append(j + 1)
            folded = " ".join(body) if body else "null"
            virtual[lineno] = f"{prefix}if: {folded}"
            consumed.update(body_linenos)
            continue

        if value[0] in ("{", "["):
            continue

        if value[0] in ("'", '"'):
            rm = raw_if_re.match(raw_line)
            raw_tail = _strip_node_props(rm.group(3).lstrip(" \t")) if rm else value
            decoded, extra = _consume_yaml_quoted_scalar(raw_lines, idx, raw_tail)
            consumed.update(extra)
            virtual[lineno] = f"{prefix}if: {json.dumps(decoded) if decoded is not None else 'false'}"
            continue

        body = []
        body_linenos = []
        for j in range(idx + 1, len(raw_lines)):
            nxt_stripped = strip_yaml_comment(raw_lines[j]).rstrip()
            if not nxt_stripped.strip():
                continue
            n_indent = len(nxt_stripped) - len(nxt_stripped.lstrip(" "))
            if n_indent <= key_indent:
                break
            body.append(nxt_stripped.strip())
            body_linenos.append(j + 1)
        if not body:
            continue
        folded = f"{value} {' '.join(body)}"
        virtual[lineno] = f"{prefix}if: {folded}"
        consumed.update(body_linenos)

    merged = {ln: text for ln, text in code.items() if ln not in consumed}
    merged.update(virtual)
    return sorted(merged.items())


def _is_posix_run_shell(shell_val: str | None) -> bool:
    """True when a GitHub Actions `shell:` setting runs POSIX sh/bash (#55)."""
    if shell_val is None:
        return True
    s = _unquote_uses(_strip_node_props(shell_val.strip()))
    if not s:
        return False
    parts = s.split()
    prog = parts[0].rsplit("/", 1)[-1]
    return prog in ("bash", "sh")


def _extract_defaults_run_shell(
    code_lines: list[tuple[int, str]],
    start_lineno: int,
    end_lineno: int,
    defaults_indent: int,
) -> str | None:
    """Extract `defaults.run.shell` within `[start_lineno, end_lineno]` at `defaults_indent`."""
    in_defaults = False
    in_run = False
    run_indent: int | None = None
    shell_indent: int | None = None
    kv_re = re.compile(r"^(?:'([^']*)'|\"([^\"]*)\"|([A-Za-z0-9_.-]+))\s*:\s*(.*)$")
    for lineno, text in code_lines:
        if lineno < start_lineno or lineno > end_lineno:
            continue
        indent = len(text) - len(text.lstrip(" "))
        stripped = text.strip()
        if in_defaults and indent <= defaults_indent:
            in_defaults = False
            in_run = False
        if in_run and run_indent is not None and indent <= run_indent:
            in_run = False
        m = kv_re.match(stripped)
        if indent == defaults_indent and m:
            key = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
            if key == "defaults":
                tail = m.group(4).strip()
                if tail.startswith("{"):
                    fmap = _parse_flow_mapping(tail)
                    if fmap and "run" in fmap and fmap["run"].strip().startswith("{"):
                        rmap = _parse_flow_mapping(fmap["run"].strip())
                        if rmap and "shell" in rmap:
                            return rmap["shell"]
                else:
                    in_defaults = True
                    in_run = False
                    run_indent = None
                    shell_indent = None
                continue
        if in_defaults and not in_run and indent > defaults_indent and m:
            if run_indent is None:
                run_indent = indent
            if indent == run_indent:
                key = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
                if key == "run":
                    tail = m.group(4).strip()
                    if tail.startswith("{"):
                        rmap = _parse_flow_mapping(tail)
                        if rmap and "shell" in rmap:
                            return rmap["shell"]
                    else:
                        in_run = True
                        shell_indent = None
                    continue
        if in_run and run_indent is not None and indent > run_indent and m:
            if shell_indent is None:
                shell_indent = indent
            if indent == shell_indent:
                key = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
                if key == "shell":
                    return m.group(4).strip() or "__non_posix_block_shell__"
    return None


def _parse_workflow_steps(
    raw_lines: list[str],
    code_lines: list[tuple[int, str]],
    steps_lineno: int,
    steps_indent: int,
    job_end_lineno: int,
    default_shell: str | None = None,
) -> list[dict[str, Any]]:
    """Parse step spans (start/end line numbers, statically disabled flag, shell) under `steps:` (#53, #55)."""
    steps: list[dict[str, Any]] = []
    dash_indent: int | None = None
    cur: dict[str, Any] | None = None
    for lineno, text in code_lines:
        if lineno <= steps_lineno or lineno > job_end_lineno:
            continue
        indent = len(text) - len(text.lstrip(" "))
        if indent <= steps_indent:
            break
        stripped = text.strip()
        if dash_indent is None:
            if not (stripped == "-" or stripped.startswith("- ")):
                continue
            dash_indent = indent
        if indent == dash_indent and (stripped == "-" or stripped.startswith("- ")):
            cur = {
                "start": lineno,
                "end": lineno,
                "map_indent": None,
                "disabled": False,
                "shell": default_shell,
            }
            dm_step = re.match(r"^(\s*)(-\s+)(.+)$", text)
            rest = stripped[1:].strip()
            if rest.startswith("{"):
                flow = _parse_flow_mapping(rest)
                if flow is not None:
                    if "if" in flow and _is_static_false_if(flow["if"]):
                        cur["disabled"] = True
                    if "shell" in flow:
                        cur["shell"] = flow["shell"]
            elif rest:
                cur["map_indent"] = (len(dm_step.group(1)) + len(dm_step.group(2))) if dm_step else (indent + 2)
                km = re.match(r"^(?:\"([^\"]*)\"|'([^']*)'|([A-Za-z0-9_.-]+))\s*:\s*(.*)$", rest)
                if km:
                    key = km.group(1) if km.group(1) is not None else (
                        km.group(2) if km.group(2) is not None else km.group(3)
                    )
                    if key == "if" and _is_static_false_if(km.group(4)):
                        cur["disabled"] = True
                    elif key == "shell":
                        cur["shell"] = km.group(4).strip() or "__non_posix_block_shell__"
            steps.append(cur)
            continue
        if cur is None:
            continue
        if cur["map_indent"] is None:
            cur["map_indent"] = indent
        if indent == cur["map_indent"]:
            km = re.match(r"^(?:\"([^\"]*)\"|'([^']*)'|([A-Za-z0-9_.-]+))\s*:\s*(.*)$", stripped)
            if km:
                key = km.group(1) if km.group(1) is not None else (
                    km.group(2) if km.group(2) is not None else km.group(3)
                )
                if key == "if" and _is_static_false_if(km.group(4)):
                    cur["disabled"] = True
                elif key == "shell":
                    cur["shell"] = km.group(4).strip() or "__non_posix_block_shell__"

    for i, step in enumerate(steps):
        limit = steps[i + 1]["start"] - 1 if i + 1 < len(steps) else job_end_lineno
        end = step["start"]
        for lineno in range(step["start"] + 1, limit + 1):
            line = raw_lines[lineno - 1]
            stripped_raw = line.strip()
            if not stripped_raw or stripped_raw.startswith("#"):
                continue
            if len(line) - len(line.lstrip(" ")) <= dash_indent:  # type: ignore[operator]
                break
            end = lineno
        step["end"] = end
        if not _is_posix_run_shell(step["shell"]):
            step["disabled"] = True
    return steps


def _parse_trigger_value_list(raw: str) -> list[str]:
    """Parse a trigger filter value (`[a, b]`, `a`, or quoted) into a list (#55)."""
    s = _strip_node_props(raw.strip())
    if s.startswith("[") and s.endswith("]"):
        return [
            _unquote_uses(_strip_node_props(item.strip()))
            for item in _split_flow_items(s[1:-1])
            if item.strip()
        ]
    if not s or s.lower() in ("null", "~"):
        return []
    return [_unquote_uses(s)]


def _workflow_on_event_configs(
    code_lines: list[tuple[int, str]], total_lines: int
) -> dict[str, dict[str, Any] | None]:
    """Top-level `on:` events with their filter configs (#55).

    Maps event name to None (unfiltered) or a dict of filter key to value list.
    Duplicate `on:` keys or duplicate event/filter keys yield an `__invalid__`
    config so coverage fails closed.
    """
    on_re = re.compile(r"^(?:'on'|\"on\"|on)\s*:\s*(.*)$")
    on_entries = [
        (lineno, _strip_node_props(m.group(1).strip()))
        for lineno, text in code_lines
        if len(text) - len(text.lstrip(" ")) == 0 and (m := on_re.match(text.strip()))
    ]
    if len(on_entries) != 1:
        return {}
    on_lineno, on_tail = on_entries[0]
    configs: dict[str, dict[str, Any] | None] = {}

    def add_event(name: str, config: dict[str, Any] | None) -> None:
        if not name:
            return
        if name in configs:
            configs[name] = {"__invalid__": []}
        else:
            configs[name] = config

    def flow_config(raw: str) -> dict[str, Any] | None:
        s = _strip_node_props(raw.strip())
        if not s or s.lower() in ("null", "~"):
            return None
        if s.startswith("{"):
            fmap = _parse_flow_mapping(s)
            if fmap is None:
                return {"__invalid__": []}
            return {k: _parse_trigger_value_list(v) for k, v in fmap.items()}
        return {"__invalid__": []}

    if on_tail:
        if on_tail.startswith("[") and on_tail.endswith("]"):
            for item in _split_flow_items(on_tail[1:-1]):
                add_event(_unquote_uses(_strip_node_props(item.strip())), None)
        elif on_tail.startswith("{"):
            for item in _split_flow_items(on_tail[1:-1]) if on_tail.endswith("}") else []:
                kv = _split_flow_kv(item)
                if kv is None:
                    add_event(_unquote_uses(_strip_node_props(item.strip())), None)
                else:
                    add_event(kv[0], flow_config(kv[1]))
            if not on_tail.endswith("}"):
                return {}
        else:
            add_event(_unquote_uses(on_tail), None)
        return configs

    on_end = total_lines
    for lineno, text in code_lines:
        if lineno > on_lineno and len(text) - len(text.lstrip(" ")) == 0:
            on_end = lineno - 1
            break
    kv_re = re.compile(r"^(?:'([^']*)'|\"([^\"]*)\"|([A-Za-z0-9_.-]+))\s*:\s*(.*)$")
    child_indent: int | None = None
    cur_event: str | None = None
    config_indent: int | None = None
    pending_key: str | None = None
    for lineno, text in code_lines:
        if lineno <= on_lineno or lineno > on_end:
            continue
        indent = len(text) - len(text.lstrip(" "))
        if indent == 0:
            break
        stripped = text.strip()
        if child_indent is None:
            child_indent = indent
        if indent == child_indent and (stripped == "-" or stripped.startswith("- ")):
            add_event(_unquote_uses(_strip_node_props(stripped[1:].strip())), None)
            cur_event = None
            continue
        if indent == child_indent:
            m = kv_re.match(stripped)
            if not m:
                cur_event = None
                continue
            cur_event = m.group(1) if m.group(1) is not None else (
                m.group(2) if m.group(2) is not None else m.group(3)
            )
            tail = m.group(4).strip()
            add_event(cur_event, flow_config(tail) if tail else {})
            config_indent = None
            pending_key = None
            continue
        if cur_event is None or indent < child_indent:
            continue
        cfg = configs.get(cur_event)
        if not isinstance(cfg, dict):
            continue
        if stripped == "-" or stripped.startswith("- "):
            if pending_key is not None and config_indent is not None and indent >= config_indent:
                cfg.setdefault(pending_key, []).append(
                    _unquote_uses(_strip_node_props(stripped[1:].strip()))
                )
            continue
        if config_indent is None:
            config_indent = indent
        if indent != config_indent:
            continue
        m = kv_re.match(stripped)
        if not m:
            pending_key = None
            continue
        key = m.group(1) if m.group(1) is not None else (
            m.group(2) if m.group(2) is not None else m.group(3)
        )
        tail = m.group(4).strip()
        if key in cfg:
            cfg["__invalid__"] = []
            pending_key = None
            continue
        if tail:
            cfg[key] = _parse_trigger_value_list(tail)
            pending_key = None
        else:
            cfg[key] = []
            pending_key = key
    return configs


def _gha_glob_match(pattern: str, value: str) -> bool:
    """Match a GitHub Actions filter glob (`*`, `**`, `?`, `[...]`) (#55)."""
    regex: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if pattern.startswith("**", i):
                regex.append(".*")
                i += 2
                if i < len(pattern) and pattern[i] == "/":
                    i += 1
                    regex[-1] = "(?:.*/)?"
            else:
                regex.append("[^/]*")
                i += 1
        elif ch == "?":
            regex.append("[^/]")
            i += 1
        elif ch == "[" and i + 1 < len(pattern):
            j = pattern.find("]", i + 1)
            if j > i + 1:
                inner = pattern[i + 1 : j]
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                regex.append(f"[{inner}]")
                i = j + 1
            else:
                regex.append(re.escape(ch))
                i += 1
        else:
            regex.append(re.escape(ch))
            i += 1
    return re.fullmatch("".join(regex), value) is not None


def _gha_filter_matches(patterns: list[str], value: str) -> bool:
    """Ordered positive/negative filter-pattern evaluation for `value` (#55)."""
    matched = False
    for pat in patterns:
        negated = pat.startswith("!")
        if _gha_glob_match(pat[1:] if negated else pat, value):
            matched = not negated
    return matched


def _workflow_triggers_cover_ci(
    code_lines: list[tuple[int, str]], total_lines: int
) -> bool:
    """True when `on:` runs the workflow for develop push and pull_request (#55).

    Both events must be present and their filters must not exclude the runs the
    governance gate exists for: `branches: [main]` (no develop PRs),
    `types: [closed]`, tag-only push, or path filters that skip change sets.
    """
    configs = _workflow_on_event_configs(code_lines, total_lines)
    for event in ("push", "pull_request"):
        if event not in configs:
            return False
        cfg = configs[event]
        if cfg is None:
            continue
        if "__invalid__" in cfg:
            return False
        branches = cfg.get("branches")
        branches_ignore = cfg.get("branches-ignore")
        if branches is not None and branches_ignore is not None:
            return False
        if branches is not None and not _gha_filter_matches(branches, "develop"):
            return False
        if branches_ignore is not None and _gha_filter_matches(branches_ignore, "develop"):
            return False
        if event == "push" and cfg.get("tags") is not None and branches is None:
            return False
        paths = cfg.get("paths")
        if paths is not None and paths != ["**"]:
            return False
        if cfg.get("paths-ignore"):
            return False
        if event == "pull_request":
            types = cfg.get("types")
            if types is not None and not {"opened", "synchronize"}.issubset(set(types)):
                return False
    return True


def _parse_workflow_jobs(raw: str) -> list[dict[str, Any]]:
    """Best-effort structural view of the top-level `jobs:` block in a workflow (#53, #55)."""
    raw_lines = raw.splitlines()
    code_lines = _workflow_code_lines_with_if_values(raw)
    wf_default_shell = _extract_defaults_run_shell(code_lines, 1, len(raw_lines), 0)
    jobs_lineno: int | None = None
    for lineno, text in code_lines:
        if len(text) - len(text.lstrip(" ")) == 0 and re.match(r"^['\"]?jobs['\"]?\s*:\s*$", text.strip()):
            jobs_lineno = lineno
            break
    if jobs_lineno is None:
        return []
    jobs_end = len(raw_lines)
    for lineno, text in code_lines:
        if lineno > jobs_lineno and len(text) - len(text.lstrip(" ")) == 0:
            jobs_end = lineno - 1
            break

    entries: list[tuple[str, int, str]] = []
    job_indent: int | None = None
    for lineno, text in code_lines:
        if lineno <= jobs_lineno or lineno > jobs_end:
            continue
        indent = len(text) - len(text.lstrip(" "))
        if indent == 0:
            break
        if job_indent is None:
            job_indent = indent
        if indent < job_indent:
            break
        if indent == job_indent:
            m = re.match(r"^(?:'([^']*)'|\"([^\"]*)\"|([A-Za-z0-9_.-]+))\s*:\s*(.*)$", text.strip())
            if m:
                name = m.group(1) if m.group(1) is not None else (
                    m.group(2) if m.group(2) is not None else m.group(3)
                )
                entries.append((name, lineno, m.group(4).strip()))

    jobs: list[dict[str, Any]] = []
    for i, (name, start, tail) in enumerate(entries):
        end = entries[i + 1][1] - 1 if i + 1 < len(entries) else jobs_end
        body = [(ln, text) for ln, text in code_lines if start < ln <= end]
        job: dict[str, Any] = {
            "name": name, "start": start, "end": end, "disabled": False,
            "steps": [], "needs": [], "if_raw": None,
        }
        if tail.startswith("{"):
            flow = _parse_flow_mapping(tail)
            if flow is not None:
                if "if" in flow:
                    job["if_raw"] = flow["if"]
                    if _is_static_false_if(flow["if"]):
                        job["disabled"] = True
                if "needs" in flow:
                    job["needs"] = _parse_trigger_value_list(flow["needs"])
            jobs.append(job)
            continue
        if not body:
            jobs.append(job)
            continue
        prop_indent = min(len(text) - len(text.lstrip(" ")) for _, text in body)
        job_shell = _extract_defaults_run_shell(code_lines, start + 1, end, prop_indent)
        eff_job_shell = job_shell if job_shell is not None else wf_default_shell
        steps_lineno: int | None = None
        for body_idx, (lineno, text) in enumerate(body):
            indent = len(text) - len(text.lstrip(" "))
            if indent != prop_indent:
                continue
            stripped = text.strip()
            if stripped == "-" or stripped.startswith("- "):
                continue
            m = re.match(r"^(?:'([^']*)'|\"([^\"]*)\"|([A-Za-z0-9_.-]+))\s*:\s*(.*)$", stripped)
            if not m:
                continue
            key = m.group(1) if m.group(1) is not None else (
                m.group(2) if m.group(2) is not None else m.group(3)
            )
            val = m.group(4).strip()
            if key == "if":
                job["if_raw"] = val
                if _is_static_false_if(val):
                    job["disabled"] = True
            elif key == "needs":
                if val:
                    job["needs"] = _parse_trigger_value_list(val)
                else:
                    needs: list[str] = []
                    for _nln, ntext in body[body_idx + 1 :]:
                        nindent = len(ntext) - len(ntext.lstrip(" "))
                        nstripped = ntext.strip()
                        if nstripped == "-" or nstripped.startswith("- "):
                            if nindent >= prop_indent:
                                needs.append(
                                    _unquote_uses(_strip_node_props(nstripped[1:].strip()))
                                )
                                continue
                            break
                        if nindent <= prop_indent:
                            break
                    job["needs"] = needs
            elif key == "steps" and val == "":
                steps_lineno = lineno
        if steps_lineno is not None:
            job["steps"] = _parse_workflow_steps(
                raw_lines, code_lines, steps_lineno, prop_indent, end, eff_job_shell
            )
        jobs.append(job)
    return jobs


_SHELL_COMPOUND_OPEN_RE = re.compile(
    r"^(?:(?:then|do|else)\s+)*(?:if|while|until|for|select|case)\b"
)
_SHELL_COMPOUND_CLOSE_RE = re.compile(r"^(?:fi|done|esac)\b")
_SHELL_CONTROL_STARTERS = frozenset({
    "if", "then", "elif", "else", "fi",
    "while", "until", "for", "select", "do", "done",
    "case", "esac", "{", "}", "function",
})


def _expand_ansi_c_in_seg(seg: str) -> str:
    """Replace top-level `$'…'`/`$\"…\"` quotes with POSIX literals (#55)."""
    out: list[str] = []
    i = 0
    n = len(seg)
    quote: str | None = None
    while i < n:
        ch = seg[i]
        if quote is not None:
            out.append(ch)
            if quote == '"' and ch == "\\" and i + 1 < n:
                out.append(seg[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            out.extend((ch, seg[i + 1]))
            i += 2
            continue
        if ch == "$" and i + 1 < n and seg[i + 1] == "'":
            dec, i = _decode_ansi_c_quoted(seg, i + 2)
            out.append("'" + dec.replace("'", "'\"'\"'") + "'")
            continue
        if ch == "$" and i + 1 < n and seg[i + 1] == '"':
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _shell_seg_term_kind(seg: str) -> str | None:
    """Return `'hard'` (`exit`/`exec cmd`), `'return'`, or `None` for one segment (#55)."""
    s = seg.strip()
    if not s:
        return None
    try:
        toks = shlex.split(_expand_ansi_c_in_seg(s), comments=True)
    except ValueError:
        return None
    args: list[str] = []
    k = 0
    while k < len(toks):
        if re.match(r"^(?:\d*[<>]|&>)", toks[k]):
            k += 2 if re.fullmatch(r"(?:\d*[<>][>&|]?|&>>?)", toks[k]) else 1
            continue
        args.append(toks[k])
        k += 1
    idx = 0
    while idx < len(args) and (
        args[idx] == "!" or re.match(r"^[A-Za-z_][A-Za-z0-9_]*\+?=", args[idx])
    ):
        idx += 1
    if idx >= len(args) or args[idx] in _SHELL_CONTROL_STARTERS:
        return None
    if args[idx] in ("builtin", "command"):
        idx += 1
        if idx >= len(args):
            return None
    cmd = args[idx]
    if cmd == "exit":
        return "hard"
    if cmd == "return":
        return "return"
    if cmd == "exec" and idx + 1 < len(args):
        return "hard"
    return None


def _shell_line_terminates_step(shell_line: str) -> bool:
    """True when a top-level shell line unconditionally exits/returns/execs (#55)."""
    raw = shell_line.strip()
    if not raw or raw.startswith("#"):
        return False
    raw_segs = _split_shell_segments(raw, keep_empty=True)
    lists: list[tuple[list[tuple[str | None, str]], str | None]] = []
    cur: list[tuple[str | None, str]] = []
    for op, seg in raw_segs:
        if op in (";", "&"):
            lists.append((cur, op))
            cur = [(None, seg)] if seg else []
        elif seg:
            cur.append((None if not cur else op, seg))
    if cur:
        lists.append((cur, None))

    compound_depth = 0
    for items, term_op in lists:
        if not items:
            continue
        first_seg = items[0][1]
        if _SHELL_COMPOUND_OPEN_RE.match(first_seg):
            compound_depth += 1
            continue
        if _SHELL_COMPOUND_CLOSE_RE.match(first_seg):
            compound_depth = max(0, compound_depth - 1)
            continue
        if compound_depth > 0 or term_op == "&":
            continue
        pipelines: list[tuple[str | None, list[str]]] = []
        for op, seg in items:
            if op == "|" and pipelines:
                pipelines[-1][1].append(seg)
            else:
                pipelines.append((op, [seg]))
        can_zero = True
        can_nonzero = False
        last_idx = len(pipelines) - 1
        for idx, (op, stages) in enumerate(pipelines):
            runs_on_zero = idx == 0 or op == "&&"
            active = can_zero if runs_on_zero else can_nonzero
            if not active:
                continue
            keep_zero = False if runs_on_zero else can_zero
            keep_nonzero = can_nonzero if runs_on_zero else False
            single = stages[0] if len(stages) == 1 else None
            kind = _shell_seg_term_kind(single) if single is not None else None
            if kind == "hard" or (kind == "return" and idx == last_idx):
                can_zero = keep_zero
                can_nonzero = keep_nonzero
            else:
                truth = (
                    False
                    if kind == "return"
                    else (_shell_atom_truth(single) if single is not None else None)
                )
                can_zero = keep_zero or (truth is not False)
                can_nonzero = keep_nonzero or (truth is not True)
        if not can_zero and not can_nonzero:
            return True
    return False


def _job_reachable(jobs: list[dict[str, Any]], job: dict[str, Any]) -> bool:
    """True when `job` is not skipped via a disabled/missing `needs:` chain (#55).

    GitHub Actions skips a job whose needed job was skipped (statically
    disabled) unless the job's `if:` uses `always()`. The check is transitive
    and fails closed on missing or cyclic needs and duplicate job ids.
    """
    by_name: dict[str, dict[str, Any]] = {}
    for entry in jobs:
        if entry["name"] in by_name:
            return False
        by_name[entry["name"]] = entry
    memo: dict[str, bool] = {}

    def runnable(name: str, stack: frozenset[str]) -> bool:
        if name in memo:
            return memo[name]
        target = by_name.get(name)
        if target is None or name in stack:
            return False
        if target["disabled"]:
            memo[name] = False
            return False
        needs = target.get("needs") or []
        if_raw = target.get("if_raw")
        always = bool(
            if_raw and re.search(r"\balways\s*\(", _decode_yaml_if_scalar(str(if_raw)))
        )
        result = True
        if needs and not always:
            result = all(runnable(need, stack | {name}) for need in needs)
        memo[name] = result
        return result

    return runnable(job["name"], frozenset())


def _split_shell_segments(
    raw: str, *, keep_empty: bool = False
) -> list[tuple[str | None, str]]:
    """Split a shell line into `(operator_before, segment)` at top level (#55).

    Splits on `;`, `&&`, `||`, `|`, `&` outside quotes and parentheses;
    comments truncate the line. `$'…'` ANSI-C quoting is escape-aware.
    """
    segs: list[tuple[str | None, str]] = []
    start = 0
    op: str | None = None
    i = 0
    n = len(raw)
    paren = 0
    quote: str | None = None
    while i < n:
        ch = raw[i]
        if quote is not None:
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if ch == "$" and i + 1 < n and raw[i + 1] == "'":
            _, i = _decode_ansi_c_quoted(raw, i + 2)
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "#" and (i == 0 or raw[i - 1] in " \t;&|()"):
            break
        if ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
        elif paren == 0 and (raw.startswith("&&", i) or raw.startswith("||", i)):
            segs.append((op, raw[start:i]))
            op = raw[i : i + 2]
            i += 2
            start = i
            continue
        elif paren == 0 and ch in ";|&":
            segs.append((op, raw[start:i]))
            op = ch
            i += 1
            start = i
            continue
        i += 1
    segs.append((op, raw[start:i]))
    return [(o, s.strip()) for o, s in segs if keep_empty or s.strip()]


def _shell_atom_truth(seg: str) -> bool | None:
    """Static truth of one simple shell command (`true`/`false`/`:`, negated)."""
    s = seg.strip()
    negated = False
    while s.startswith("!") and (len(s) == 1 or s[1] in " \t("):
        negated = not negated
        s = s[1:].strip()
    if s.startswith("(") and s.endswith(")"):
        inner = _shell_atom_truth(s[1:-1])
        return None if inner is None else (not inner if negated else inner)
    m = re.match(r"^(?:command\s+|builtin\s+)?(true|false|:)(?:\s|$)", s)
    if m:
        truth = m.group(1) != "false"
        return not truth if negated else truth
    m = re.match(r"^(?:\[\[?|test)\s+(true|false)\s*(?:\]\]?)?$", s)
    if m:
        truth = m.group(1) == "true"
        return not truth if negated else truth
    return None


def _shell_cond_truth(parts: list[tuple[str | None, str]]) -> bool | None:
    """Static truth of an `if`/`while` condition command list (#55)."""
    if not parts:
        return None
    # Only the last `;`-separated command list decides the condition status.
    last = 0
    for idx, (op, _seg) in enumerate(parts):
        if op in (";", "&"):
            last = idx
    group = parts[last:]
    or_terms: list[list[str]] = [[group[0][1]]]
    for op, seg in group[1:]:
        if op == "||":
            or_terms.append([seg])
        elif op == "&&":
            or_terms[-1].append(seg)
        else:
            or_terms[-1].append(seg)
    term_truths: list[bool | None] = []
    for term in or_terms:
        atoms = [_shell_atom_truth(seg) for seg in term]
        if any(a is False for a in atoms):
            term_truths.append(False)
        elif all(a is True for a in atoms):
            term_truths.append(True)
        else:
            term_truths.append(None)
    if any(t is True for t in term_truths):
        return True
    if all(t is False for t in term_truths):
        return False
    return None


def _shell_cleaned_tokens(seg: str) -> list[str]:
    """Whitespace tokens of a segment with quoted strings blanked out (#55)."""
    out: list[str] = []
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        if ch == "\\":
            out.append("x")
            i += 2
            continue
        if ch == "$" and i + 1 < n and seg[i + 1] == "'":
            _, i = _decode_ansi_c_quoted(seg, i + 2)
            out.append("x")
            continue
        if ch in ("'", '"'):
            j = i + 1
            while j < n and seg[j] != ch:
                j += 2 if ch == '"' and seg[j] == "\\" else 1
            i = j + 1 if j < n else n
            out.append("x")
            continue
        if ch == "$" and i + 1 < n and seg[i + 1] == "{":
            depth = 0
            j = i + 1
            while j < n:
                if seg[j] == "{":
                    depth += 1
                elif seg[j] == "}":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
            i = j
            out.append("x")
            continue
        out.append(ch)
        i += 1
    return "".join(out).split()


def _shell_brace_delta(seg: str) -> int:
    """Net standalone `{`/`}` group-brace delta of a segment (#55)."""
    tokens = _shell_cleaned_tokens(seg)
    delta = 0
    for idx, tok in enumerate(tokens):
        if tok not in ("{", "}"):
            continue
        prev = tokens[idx - 1] if idx else None
        if (
            idx == 0
            or prev in ("then", "do", "else", "{", "(", "!", "time", "function")
            or (prev is not None and (prev.endswith("()") or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", prev) and idx >= 2 and tokens[idx - 2] == "function"))
        ):
            delta += 1 if tok == "{" else -1
        elif tok == "}" and idx == 0:
            delta -= 1
    return delta


def _shell_paren_delta(seg: str) -> int:
    """Net parenthesis delta of a segment outside quotes (#55)."""
    tokens = _shell_cleaned_tokens(seg)
    delta = 0
    for tok in tokens:
        delta += tok.count("(") - tok.count(")")
    return delta


_FUNC_DEF_RE = re.compile(
    r"^(?:function\s+([A-Za-z_][A-Za-z0-9_-]*)(?:\s*\(\s*\))?|"
    r"([A-Za-z_][A-Za-z0-9_-]*)\s*\(\s*\))\s*([{(])?"
)


def _shell_call_name(seg: str) -> str | None:
    """First command word of a segment, stripped of keywords/assignments."""
    s = seg.strip()
    while True:
        m = re.match(
            r"^(?:if|elif|while|until|then|do|else|time|command|builtin|exec|!|\{|\()\s+",
            s,
        )
        if m:
            s = s[m.end() :].lstrip()
            continue
        m = re.match(r"^[A-Za-z_][A-Za-z0-9_]*\+?=\S*\s+", s)
        if m:
            s = s[m.end() :].lstrip()
            continue
        break
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)(?=$|[\s;|&()<>])", s)
    return m.group(1) if m else None


def _shell_step_line_reachability(
    step_lines: list[tuple[int, str]],
) -> dict[int, tuple[bool, bool]]:
    """Per-line `(reachable, top_level)` for one step's shell lines (#55).

    Lines inside a never-called function body, a statically dead
    `if`/`while`/`until`/`for` branch, or a multi-line array literal do not
    execute and cannot satisfy the governance install gate. A function body
    counts only when the function is called from reachable code after its
    definition (transitively, for nested definitions).
    """
    frames: list[dict[str, Any]] = []
    line_state: dict[int, tuple[bool, tuple[str, ...]]] = {}
    defs: list[tuple[int, str, tuple[str, ...], bool]] = []
    calls: list[tuple[int, str, tuple[str, ...], bool]] = []
    order = 0

    def structural_dead() -> bool:
        return any(f["dead"] for f in frames if f["kind"] in ("if", "loop", "case", "array"))

    def enclosing() -> tuple[str, ...]:
        return tuple(f["name"] for f in frames if f["kind"] in ("function", "function_pending"))

    def pop_kind(kinds: tuple[str, ...]) -> dict[str, Any] | None:
        for idx in range(len(frames) - 1, -1, -1):
            if frames[idx]["kind"] in kinds:
                frame = frames[idx]
                del frames[idx:]
                return frame
        return None

    def top_kind(kind: str) -> dict[str, Any] | None:
        for frame in reversed(frames):
            if frame["kind"] == kind:
                return frame
        return None

    def apply_depth_deltas(seg: str, skip: dict[str, Any] | None = None) -> None:
        brace = _shell_brace_delta(seg)
        paren = _shell_paren_delta(seg)
        for frame in list(frames):
            if frame is skip or frame["kind"] not in ("function", "array"):
                continue
            frame["depth"] += brace if frame["depth_kind"] == "brace" else paren
            if frame["depth"] <= 0:
                frames.remove(frame)

    def process(op: str | None, seg: str) -> None:
        nonlocal order
        order += 1
        s = seg.strip()
        if not s:
            return
        dead_now = structural_dead()
        enc_now = enclosing()
        def_m = _FUNC_DEF_RE.match(s)
        is_def = bool(def_m) and not re.match(r"^(?:if|while|until|for|case)\b", s)
        if is_def and def_m is not None:
            name = def_m.group(1) or def_m.group(2)
            defs.append((order, name, enc_now, dead_now))
        else:
            call = _shell_call_name(s)
            if call:
                calls.append((order, call, enc_now, dead_now))

        # A pending condition absorbs segments until `then`/`do`.
        if frames and frames[-1].get("pending") and not re.match(
            r"^(?:then|do|elif|else|fi|done)\b", s
        ):
            frames[-1]["cond"].append((op, s))
            apply_depth_deltas(s)
            return

        # Pending function definition awaiting its body opener.
        if frames and frames[-1]["kind"] == "function_pending" and s[:1] in ("{", "("):
            frame = frames[-1]
            frame["kind"] = "function"
            frame["depth_kind"] = "brace" if s[0] == "{" else "paren"
            frame["depth"] = max(
                _shell_brace_delta(s) if s[0] == "{" else _shell_paren_delta(s), 1
            )
            apply_depth_deltas(s, skip=frame)
            return

        m = re.match(r"^if(?:\s+(.*))?$", s, re.S)
        if m:
            frames.append({
                "kind": "if", "dead": False, "seen_true": False,
                "pending": True, "phase": "cond",
                "cond": [(None, m.group(1) or "")],
            })
            apply_depth_deltas(s)
            return
        m = re.match(r"^elif(?:\s+(.*))?$", s, re.S)
        if m:
            frame = top_kind("if")
            if frame is not None:
                frame["pending"] = True
                frame["phase"] = "elif"
                frame["dead"] = False
                frame["cond"] = [(None, m.group(1) or "")]
            apply_depth_deltas(s)
            return
        m = re.match(r"^then(?:\s+(.*))?$", s, re.S)
        if m:
            frame = top_kind("if")
            if frame is not None and frame.get("pending"):
                truth = _shell_cond_truth(frame["cond"])
                if frame["phase"] == "cond":
                    frame["dead"] = truth is False
                    frame["seen_true"] = truth is True
                else:
                    frame["dead"] = bool(frame["seen_true"]) or truth is False
                    frame["seen_true"] = bool(frame["seen_true"]) or truth is True
                frame["pending"] = False
            apply_depth_deltas(s)
            if m.group(1):
                process(None, m.group(1))
            return
        m = re.match(r"^else(?:\s+(.*))?$", s, re.S)
        if m:
            frame = top_kind("if")
            if frame is not None:
                frame["dead"] = bool(frame["seen_true"])
                frame["pending"] = False
            apply_depth_deltas(s)
            if m.group(1):
                process(None, m.group(1))
            return
        if re.match(r"^fi(?:\s|$)", s):
            pop_kind(("if",))
            apply_depth_deltas(s)
            return
        m = re.match(r"^(while|until)(?:\s+(.*))?$", s, re.S)
        if m:
            frames.append({
                "kind": "loop", "dead": False, "pending": True,
                "invert": m.group(1) == "until",
                "cond": [(None, m.group(2) or "")], "for_seg": None,
            })
            apply_depth_deltas(s)
            return
        if re.match(r"^(?:for|select)\b", s):
            frames.append({
                "kind": "loop", "dead": False, "pending": True,
                "invert": False, "cond": [], "for_seg": s,
            })
            apply_depth_deltas(s)
            return
        m = re.match(r"^do(?:\s+(.*))?$", s, re.S)
        if m:
            frame = top_kind("loop")
            if frame is not None and frame.get("pending"):
                if frame["for_seg"] is not None:
                    frame["dead"] = bool(
                        re.match(r"^for\s+[A-Za-z_][A-Za-z0-9_]*\s+in\s*$", frame["for_seg"])
                    )
                else:
                    truth = _shell_cond_truth(frame["cond"])
                    frame["dead"] = truth is True if frame["invert"] else truth is False
                frame["pending"] = False
            apply_depth_deltas(s)
            if m.group(1):
                process(None, m.group(1))
            return
        if re.match(r"^done(?:\s|$)", s):
            pop_kind(("loop",))
            apply_depth_deltas(s)
            return
        if re.match(r"^case\b", s):
            frames.append({"kind": "case", "dead": False})
            apply_depth_deltas(s)
            return
        if re.match(r"^esac(?:\s|$)", s):
            pop_kind(("case",))
            apply_depth_deltas(s)
            return
        if is_def and def_m is not None:
            name = def_m.group(1) or def_m.group(2)
            opener = def_m.group(3)
            apply_depth_deltas(s)
            if opener == "{":
                frames.append({
                    "kind": "function", "name": name, "dead": False,
                    "depth_kind": "brace", "depth": max(_shell_brace_delta(s), 1),
                })
            elif opener == "(":
                frames.append({
                    "kind": "function", "name": name, "dead": False,
                    "depth_kind": "paren", "depth": max(_shell_paren_delta(s), 1),
                })
            else:
                frames.append({
                    "kind": "function_pending", "name": name, "dead": False,
                    "depth_kind": "brace", "depth": 1,
                })
            return
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*\+?=\(", s) and _shell_paren_delta(s) > 0:
            apply_depth_deltas(s)
            frames.append({
                "kind": "array", "dead": True,
                "depth_kind": "paren", "depth": _shell_paren_delta(s),
            })
            return
        apply_depth_deltas(s)

    for lineno, shell_line in step_lines:
        line_state[lineno] = (structural_dead(), enclosing())
        for op, seg in _split_shell_segments(shell_line):
            process(op, seg)

    called: set[str] = set()
    changed = True
    while changed:
        changed = False
        for call_order, name, enc, dead in calls:
            if name in called or dead or not set(enc).issubset(called):
                continue
            if any(
                d_name == name
                and d_order < call_order
                and not d_dead
                and set(d_enc).issubset(called)
                for d_order, d_name, d_enc, d_dead in defs
            ):
                called.add(name)
                changed = True

    return {
        lineno: (
            not dead and all(name in called for name in enc),
            len(enc) == 0,
        )
        for lineno, (dead, enc) in line_state.items()
    }


def _collect_klaw_gov_governance_run_lines(
    raw: str, run_lines: list[tuple[int, str]]
) -> set[int]:
    """Run-line numbers belonging to reachable `governance` job steps in ci.yml (#53, #55)."""
    code_lines = _workflow_code_lines_with_if_values(raw)
    if not _workflow_triggers_cover_ci(code_lines, len(raw.splitlines())):
        return set()
    jobs = _parse_workflow_jobs(raw)
    scoped: set[int] = set()
    for job in jobs:
        if job["name"] != "governance" or job["disabled"]:
            continue
        if not _job_reachable(jobs, job):
            continue
        for step in job["steps"]:
            if step["disabled"]:
                continue
            step_lines = [
                (lineno, shell_line)
                for lineno, shell_line in run_lines
                if step["start"] <= lineno <= step["end"]
            ]
            reachability = _shell_step_line_reachability(step_lines)
            for lineno, shell_line in step_lines:
                reachable, top_level = reachability.get(lineno, (True, True))
                if not reachable:
                    continue
                scoped.add(lineno)
                if top_level and _shell_line_terminates_step(shell_line):
                    break
    return scoped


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

        def expect_fail(case: str, mutate: Callable[[pathlib.Path], None], expect: str) -> None:
            counts["negative"] += 1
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
            elif not any(expect in e for e in errs):
                failures.append(
                    f"self-test negative control `{case}` failed without expected error {expect!r}: {errs}"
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

        # klaw-gov install gate scope: ci.yml governance job reachable step only;
        # decoy workflows, heredoc bodies, and `if: false` text excluded (#53 item 2, INV-03/INV-10).
        def governance_install_step_info(raw: str) -> tuple[int, int, str]:
            """Locate the reachable governance step running the pinned klaw-gov install (#53, #55)."""
            run_lines = _collect_workflow_run_shell_lines(raw, ci_rel, [])
            gov_lines = _collect_klaw_gov_governance_run_lines(raw, run_lines)
            for job in _parse_workflow_jobs(raw):
                if job["name"] != "governance" or job["disabled"]:
                    continue
                for step in job["steps"]:
                    if step["disabled"]:
                        continue
                    for ln, line in run_lines:
                        if (
                            ln in gov_lines
                            and step["start"] <= ln <= step["end"]
                            and _validate_klaw_gov_install_line(f"{ci_rel}:{ln}", line, [])
                        ):
                            return step["start"], step["end"], line
            raise AssertionError(
                "self-test seed missing: reachable governance klaw-gov install step in ci.yml"
            )

        def replace_gov_install_step(d: pathlib.Path, template: str) -> None:
            path = d / ci_rel
            raw = path.read_text(encoding="utf-8")
            start, end, cmd = governance_install_step_info(raw)
            lines = raw.splitlines(keepends=True)
            block = template.replace("{cmd}", cmd)
            path.write_text("".join(lines[: start - 1]) + block + "".join(lines[end:]), encoding="utf-8")

        def drop_gov_install_step(d: pathlib.Path) -> None:
            replace_gov_install_step(
                d, "      - name: Install klaw-gov\n        run: echo skip\n"
            )

        def disable_governance_job(d: pathlib.Path) -> None:
            path = d / ci_rel
            raw = path.read_text(encoding="utf-8")
            for job in _parse_workflow_jobs(raw):
                if job["name"] == "governance":
                    lines = raw.splitlines(keepends=True)
                    lines.insert(job["start"], "    if: false\n")
                    path.write_text("".join(lines), encoding="utf-8")
                    return
            raise AssertionError("self-test seed missing: governance job in ci.yml")

        def move_gov_install_to_check_job(d: pathlib.Path) -> None:
            path = d / ci_rel
            raw = path.read_text(encoding="utf-8")
            start, end, cmd = governance_install_step_info(raw)
            lines = raw.splitlines(keepends=True)
            raw = (
                "".join(lines[: start - 1])
                + "      - name: Install klaw-gov\n        run: echo skip\n"
                + "".join(lines[end:])
            )
            anchor = (
                "      - name: Check guide consistency and mechanical invariants\n"
                "        run: python3 scripts/check_guide.py\n"
            )
            if anchor not in raw:
                raise AssertionError("self-test seed missing: check job anchor in ci.yml")
            raw = raw.replace(
                anchor,
                anchor + f"      - name: Install klaw-gov in check job\n        run: {cmd}\n",
                1,
            )
            path.write_text(raw, encoding="utf-8")

        gov_install = (
            f"cargo install --locked --force --git {PINNED_KLAW_GOV_REPO} "
            f"--rev {PINNED_KLAW_GOV_REV} klaw-gov"
        )

        def write_decoy_workflow(d: pathlib.Path, job_if_line: str) -> None:
            (d / ".github" / "workflows" / "decoy.yml").write_text(
                "name: Decoy\n"
                "on: push\n"
                "jobs:\n"
                "  decoy:\n"
                f"{job_if_line}"
                "    runs-on: ubuntu-24.04\n"
                "    steps:\n"
                f"      - run: {gov_install}\n",
                encoding="utf-8",
            )

        expect_fail(
            "neg_klaw_gov_decoy_disabled_job",
            lambda d: (drop_gov_install_step(d), write_decoy_workflow(d, "    if: false\n")),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_decoy_enabled_job",
            lambda d: (drop_gov_install_step(d), write_decoy_workflow(d, "")),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_heredoc_body_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          cat <<'EOF' > /tmp/note.txt\n"
                "          {cmd}\n"
                "          EOF\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_disabled_step",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: false\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_expression_false_step",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: ${{ false }}\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_disabled_governance_job",
            disable_governance_job,
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_install_outside_governance_job",
            move_gov_install_to_check_job,
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_heredoc_doc_ignored",
            lambda d: append_wf(
                d,
                "      - name: Document legacy install command\n"
                "        run: |\n"
                "          cat <<'EOF' > /tmp/legacy-install.txt\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          EOF\n",
            ),
        )
        expect_pass(
            "pos_klaw_gov_disabled_step_ignored",
            lambda d: append_wf(
                d,
                "      - name: Disabled diagnostic step\n"
                "        if: false\n"
                "        run: echo disabled\n",
            ),
        )

        # Distinct-review bypass spellings (#55): numeric heredoc delimiters,
        # block-scalar / multiline-plain `if:` false, arithmetic-shift `<<`
        # misread as heredoc, and statically-false compound `if:` expressions.
        def insert_governance_job_if(d: pathlib.Path, if_block: str) -> None:
            path = d / ci_rel
            raw = path.read_text(encoding="utf-8")
            for job in _parse_workflow_jobs(raw):
                if job["name"] == "governance":
                    lines = raw.splitlines(keepends=True)
                    lines.insert(job["start"], if_block)
                    path.write_text("".join(lines), encoding="utf-8")
                    return
            raise AssertionError("self-test seed missing: governance job in ci.yml")

        expect_fail(
            "neg_klaw_gov_numeric_heredoc_body_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          cat <<123\n"
                "          {cmd}\n"
                "          123\n",
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_numeric_heredoc_doc_ignored",
            lambda d: append_wf(
                d,
                "      - name: Document legacy install command\n"
                "        run: |\n"
                "          cat <<123\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          123\n",
            ),
        )
        expect_fail(
            "neg_klaw_gov_block_scalar_job_if",
            lambda d: insert_governance_job_if(d, "    if: >\n      false\n"),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_block_scalar_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: |\n"
                "          false\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_multiline_plain_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: ${{\n"
                "          false }}\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_multiline_plain_job_if",
            lambda d: insert_governance_job_if(d, "    if: ${{\n      false }}\n"),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_block_scalar_true_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: >\n"
                "          true\n"
                "        run: {cmd}\n",
            ),
        )
        expect_pass(
            "pos_klaw_gov_run_script_if_text_ignored",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          cat <<'EOF'\n"
                "          if: >\n"
                "            false\n"
                "          EOF\n"
                "          {cmd}\n",
            ),
        )
        expect_fail(
            "neg_klaw_gov_arithmetic_shift_hides_malformed",
            lambda d: append_wf(
                d,
                "      - name: Arithmetic shift diagnostic\n"
                "        run: |\n"
                "          echo $((x<<echo))\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          echo\n",
            ),
            "not `--tag`",
        )
        expect_pass(
            "pos_klaw_gov_arithmetic_shift_then_heredoc_doc",
            lambda d: append_wf(
                d,
                "      - name: Arithmetic shift and document\n"
                "        run: |\n"
                "          echo $((1<<2)); cat <<EOF\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          EOF\n",
            ),
        )
        expect_fail(
            "neg_klaw_gov_false_and_true_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: ${{ false && true }}\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_false_and_expr_job_if",
            lambda d: insert_governance_job_if(
                d, "    if: ${{ false && github.ref == 'refs/heads/develop' }}\n"
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_true_or_false_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: ${{ true || false }}\n"
                "        run: {cmd}\n",
            ),
        )
        expect_pass(
            "pos_klaw_gov_unknown_and_true_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: ${{ github.ref == 'refs/heads/develop' && true }}\n"
                "        run: {cmd}\n",
            ),
        )

        # Round-2 distinct-review findings (#55): BLK-1..3 (next-line/multiline-quoted
        # `if:`, empty-quoted/punctuation/mixed-escaped heredocs, `run: |2` explicit
        # block indent) and validNB-1..5 (`exit 0`, `shell: python`, `on:` trigger
        # scope, non-boolean falsy `if:` literals, M10 `in_block` & M11 `<<-` tab strip).
        def replace_ci_on_block(d: pathlib.Path, new_on: str) -> None:
            path = d / ci_rel
            raw = path.read_text(encoding="utf-8")
            updated = re.sub(
                r"(?ms)^on:\n(?:  [^\n]*\n)+",
                new_on,
                raw,
                count=1,
            )
            if updated == raw:
                raise AssertionError("self-test seed missing: top-level `on:` block in ci.yml")
            path.write_text(updated, encoding="utf-8")

        def append_governance_job_trailing_prop(d: pathlib.Path, prop_block: str) -> None:
            path = d / ci_rel
            raw = path.read_text(encoding="utf-8")
            for job in _parse_workflow_jobs(raw):
                if job["name"] == "governance":
                    lines = raw.splitlines(keepends=True)
                    lines.insert(job["end"], prop_block)
                    path.write_text("".join(lines), encoding="utf-8")
                    return
            raise AssertionError("self-test seed missing: governance job in ci.yml")

        # BLK-1: next-line `if:\n  false` and multiline quoted `if: "\n  false"` / `if: '\n  false'`
        expect_fail(
            "neg_klaw_gov_nextline_job_if",
            lambda d: insert_governance_job_if(d, "    if:\n      false\n"),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_nextline_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if:\n"
                "          false\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_multiline_dquote_job_if",
            lambda d: insert_governance_job_if(d, '    if: "\n      false"\n'),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_multiline_squote_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: '\n"
                "          false'\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_multiline_dquote_backslash_cont_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                '        if: "fal\\\n'
                '          se"\n'
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_multiline_dquote_hash_in_string_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                '        if: "\n'
                "          'a#b' == 'a#b'\"\n"
                "        run: {cmd}\n",
            ),
        )
        expect_pass(
            "pos_klaw_gov_nextline_and_multiline_dquote_true_if",
            lambda d: (
                insert_governance_job_if(d, "    if:\n      true\n"),
                replace_gov_install_step(
                    d,
                    "      - name: Install klaw-gov\n"
                    '        if: "\n'
                    '          true"\n'
                    "        run: {cmd}\n",
                ),
            ),
        )

        # BLK-2: empty-quoted (`<<""`, `<<''`) and punctuation-leading (`<< .EOF`, `<< -EOF`) heredocs
        expect_fail(
            "neg_klaw_gov_empty_dquote_heredoc_body_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                '          cat <<"" > /dev/null\n'
                "          {cmd}\n"
                "\n"
                "          echo done\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_dot_heredoc_body_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          cat << .EOF > /dev/null\n"
                "          {cmd}\n"
                "          .EOF\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_dash_word_heredoc_body_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          cat << -EOF > /dev/null\n"
                "          {cmd}\n"
                "          -EOF\n",
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_empty_and_punct_heredoc_doc_ignored",
            lambda d: append_wf(
                d,
                "      - name: Document legacy commands in empty and punct heredocs\n"
                "        run: |\n"
                "          cat <<'' > /dev/null\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "\n"
                "          cat << .EOF > /dev/null\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          .EOF\n",
            ),
        )

        # BLK-3: multi-escaped / partially-quoted heredoc delimiters & `run: |2` explicit block indent
        expect_fail(
            "neg_klaw_gov_multiescaped_heredoc_hides_malformed",
            lambda d: append_wf(
                d,
                "      - name: Multi-escaped heredoc terminator truncation\n"
                "        run: |\n"
                "          cat <<\\E\\O\\F > /dev/null\n"
                "          doc\n"
                "          EOF\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          E\n",
            ),
            "not `--tag`",
        )
        expect_fail(
            "neg_klaw_gov_partial_quoted_heredoc_hides_malformed",
            lambda d: append_wf(
                d,
                "      - name: Partially-quoted heredoc terminator truncation\n"
                "        run: |\n"
                "          cat <<E'O'F > /dev/null\n"
                "          doc\n"
                "          EOF\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          E\n",
            ),
            "not `--tag`",
        )
        expect_fail(
            "neg_klaw_gov_explicit_block_indent_run_pipe2_hides_malformed",
            lambda d: append_wf(
                d,
                "      - name: Explicit block indent step\n"
                "        run: |2\n"
                "            python3 scripts/check_guide.py\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n",
            ),
            "not `--tag`",
        )
        expect_pass(
            "pos_klaw_gov_explicit_block_indent_run_pipe2_install",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |2\n"
                "            echo preparing\n"
                "          {cmd}\n",
            ),
        )

        # validNB-1: `exit 0` before the install line inside `run: |`
        expect_fail(
            "neg_klaw_gov_exit_zero_before_install",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          exit 0\n"
                "          {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_exit_zero_after_install",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          {cmd}\n"
                "          exit 0\n",
            ),
        )

        # validNB-2: `shell: python` (step or defaults.run.shell) vs `shell: bash`
        expect_fail(
            "neg_klaw_gov_shell_python_step",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        shell: python\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_job_defaults_shell_python",
            lambda d: insert_governance_job_if(
                d, "    defaults:\n      run:\n        shell: python\n"
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_shell_bash_overrides_job_defaults",
            lambda d: (
                replace_gov_install_step(
                    d,
                    "      - name: Install klaw-gov\n"
                    "        shell: bash\n"
                    "        run: {cmd}\n",
                ),
                insert_governance_job_if(
                    d, "    defaults:\n      run:\n        shell: python\n"
                ),
            ),
        )

        # validNB-3: top-level `on:` trigger scope (`on: workflow_dispatch` only vs `[push, pull_request]`)
        expect_fail(
            "neg_klaw_gov_ci_on_workflow_dispatch_only",
            lambda d: replace_ci_on_block(d, "on: workflow_dispatch\n"),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_ci_on_push_only_missing_pr",
            lambda d: replace_ci_on_block(d, "on:\n  push:\n    branches: [develop]\n"),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_ci_on_flow_list_push_and_pr",
            lambda d: replace_ci_on_block(d, "on: [push, pull_request]\n"),
        )

        # validNB-4: non-boolean static falsy `if:` literals & constant comparisons
        expect_fail(
            "neg_klaw_gov_falsy_zero_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: ${{ 0 }}\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_falsy_empty_string_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: ${{ '' }}\n"
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_falsy_null_and_const_cmp_job_if",
            lambda d: insert_governance_job_if(
                d, "    if: ${{ null || (1 == 2) }}\n"
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_truthy_const_cmp_and_negated_zero_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        if: ${{ (1 == 1) && !0 }}\n"
                "        run: {cmd}\n",
            ),
        )

        # validNB-5: M10 (`in_block` guard at step `map_indent == 8`) & M11 (`<<-` literal tab-indented terminator)
        expect_pass(
            "pos_klaw_gov_job_block_scalar_at_step_map_indent_ignored",
            lambda d: (
                drop_gov_install_step(d),
                append_governance_job_trailing_prop(
                    d,
                    "      - name: Install klaw-gov at tail\n"
                    f"        run: {gov_install}\n"
                    "    name: |\n"
                    "        if: >\n"
                    "          false\n",
                ),
            ),
        )
        expect_fail(
            "neg_klaw_gov_dash_tab_heredoc_body_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          cat <<-EOF > /dev/null\n"
                "          \t{cmd}\n"
                "          \tEOF\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_dash_tab_heredoc_post_terminator_malformed",
            lambda d: append_wf(
                d,
                "      - name: Tab-stripped heredoc followed by malformed install\n"
                "        run: |\n"
                "          cat <<-EOF > /dev/null\n"
                "          \tdoc\n"
                "          \tEOF\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n",
            ),
            "not `--tag`",
        )
        expect_pass(
            "pos_klaw_gov_dash_tab_heredoc_followed_by_valid_install",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          cat <<-EOF > /dev/null\n"
                f"          \tcargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          \tEOF\n"
                "          {cmd}\n",
            ),
        )
        # Round-3 distinct-review findings (#55): BLK `$'…'`/`$"…"` heredoc
        # delimiters and validNB-1..4 (dead shell regions, trigger filters,
        # YAML `\x` escapes in `if:`, disabled `needs:` dependencies).
        def insert_job_prop(d: pathlib.Path, job_name: str, prop_block: str) -> None:
            path = d / ci_rel
            raw = path.read_text(encoding="utf-8")
            for job in _parse_workflow_jobs(raw):
                if job["name"] == job_name:
                    lines = raw.splitlines(keepends=True)
                    lines.insert(job["start"], prop_block)
                    path.write_text("".join(lines), encoding="utf-8")
                    return
            raise AssertionError(f"self-test seed missing: {job_name} job in ci.yml")

        # BLK: `$'…'` / `$"…"` / ANSI-C-escaped / suffixed heredoc delimiters
        for case, opener, terminator in (
            ("dollar_squote", "cat <<$'EOF'", "EOF"),
            ("dollar_dquote", 'cat <<$"EOF"', "EOF"),
            ("ansi_hex", r"cat <<$'E\x4fF'", "EOF"),
            ("suffix", "cat <<EOF$'x'", "EOFx"),
        ):
            expect_fail(
                f"neg_klaw_gov_{case}_heredoc_hides_malformed",
                lambda d, opener=opener, terminator=terminator: append_wf(
                    d,
                    "      - name: Dollar-quoted heredoc terminator truncation\n"
                    "        run: |\n"
                    f"          {opener} > /dev/null\n"
                    "          doc\n"
                    f"          {terminator}\n"
                    f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n",
                ),
                "not `--tag`",
            )
        expect_fail(
            "neg_klaw_gov_dollar_squote_heredoc_body_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          cat <<$'EOF' > /dev/null\n"
                "          {cmd}\n"
                "          EOF\n",
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_dollar_quoted_heredoc_doc_ignored_then_install",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          cat <<$'EOF' > /dev/null\n"
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          EOF\n"
                '          cat <<$"EOF" > /dev/null\n'
                f"          cargo install --git {PINNED_KLAW_GOV_REPO} --tag v0.1.0 klaw-gov\n"
                "          EOF\n"
                "          {cmd}\n",
            ),
        )

        # validNB-1: install only in a dead shell region vs reachable forms
        expect_fail(
            "neg_klaw_gov_uncalled_function_body_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          install_gov() {\n"
                "            {cmd}\n"
                "          }\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_if_false_then_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          if false; then\n"
                "            {cmd}\n"
                "          fi\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_while_false_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          while false; do\n"
                "            {cmd}\n"
                "          done\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_until_true_only",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          until true; do\n"
                "            {cmd}\n"
                "          done\n",
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_called_function_body_install",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          install_gov() {\n"
                "            {cmd}\n"
                "          }\n"
                "          install_gov\n",
            ),
        )
        expect_pass(
            "pos_klaw_gov_if_false_else_install",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          if false; then\n"
                "            echo skipped\n"
                "          else\n"
                "            {cmd}\n"
                "          fi\n",
            ),
        )
        expect_pass(
            "pos_klaw_gov_while_true_break_install",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          while true; do\n"
                "            {cmd}\n"
                "            break\n"
                "          done\n",
            ),
        )

        # validNB-2: trigger filters excluding develop push/pull_request runs
        expect_fail(
            "neg_klaw_gov_on_flow_pr_branches_main_only",
            lambda d: replace_ci_on_block(
                d, "on: {push, pull_request: {branches: [main]}}\n"
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_on_pr_types_closed_only",
            lambda d: replace_ci_on_block(
                d,
                "on:\n"
                "  push:\n"
                "    branches: [develop, main]\n"
                "  pull_request:\n"
                "    branches: [develop, main]\n"
                "    types: [closed]\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_on_pr_branches_block_main_only",
            lambda d: replace_ci_on_block(
                d,
                "on:\n"
                "  push:\n"
                "  pull_request:\n"
                "    branches:\n"
                "      - main\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_on_push_tags_only",
            lambda d: replace_ci_on_block(
                d,
                "on:\n"
                "  push:\n"
                "    tags: ['v*']\n"
                "  pull_request:\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_on_paths_filter_skips_changes",
            lambda d: replace_ci_on_block(
                d,
                "on:\n"
                "  push:\n"
                "    paths: ['web/**']\n"
                "  pull_request:\n",
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_on_explicit_branches_and_types",
            lambda d: replace_ci_on_block(
                d,
                "on:\n"
                "  push:\n"
                "    branches: [develop, main]\n"
                "  pull_request:\n"
                "    branches: [develop, main]\n"
                "    types: [opened, synchronize, reopened]\n",
            ),
        )
        expect_pass(
            "pos_klaw_gov_on_flow_branches_and_types",
            lambda d: replace_ci_on_block(
                d,
                "on: {push: {branches: [develop]}, pull_request: "
                "{branches: [develop, main], types: [opened, synchronize]}}\n",
            ),
        )

        # validNB-3: YAML `\x` escapes in double-quoted `if:` scalars
        expect_fail(
            "neg_klaw_gov_hex_escape_false_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                '        if: "\\x66alse"\n'
                "        run: {cmd}\n",
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_hex_escape_false_flow_step_if",
            lambda d: replace_gov_install_step(
                d,
                '      - {name: Install klaw-gov, if: "\\x66alse", run: "{cmd}"}\n',
            ),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_hex_escape_true_step_if",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                '        if: "\\x74rue"\n'
                "        run: {cmd}\n",
            ),
        )

        # validNB-4: `needs:` on a statically disabled (or missing) job
        expect_fail(
            "neg_klaw_gov_needs_disabled_check_job",
            lambda d: (
                insert_job_prop(d, "governance", "    needs: check\n"),
                insert_job_prop(d, "check", "    if: false\n"),
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_needs_transitively_disabled_job",
            lambda d: (
                insert_job_prop(d, "governance", "    needs: [check]\n"),
                insert_job_prop(d, "check", "    needs:\n      - lint\n"),
                append_wf(
                    d,
                    "  lint:\n"
                    "    if: false\n"
                    "    runs-on: ubuntu-24.04\n"
                    "    steps:\n"
                    "      - run: echo lint\n",
                ),
            ),
            "governance pin gate vacuous",
        )
        expect_fail(
            "neg_klaw_gov_needs_missing_job",
            lambda d: insert_job_prop(d, "governance", "    needs: nonexistent_job\n"),
            "governance pin gate vacuous",
        )
        expect_pass(
            "pos_klaw_gov_needs_enabled_check_job",
            lambda d: insert_job_prop(d, "governance", "    needs:\n      - check\n"),
        )
        expect_pass(
            "pos_klaw_gov_needs_disabled_but_always",
            lambda d: (
                insert_job_prop(
                    d, "governance", "    needs: check\n    if: ${{ always() }}\n"
                ),
                insert_job_prop(d, "check", "    if: false\n"),
            ),
        )

        # Round-4 distinct-review validNB H6 (#55): `and_or` step-terminator
        # reachability (`exit 0 || true`, `exit 0 && ...`, branching exits,
        # `exec <cmd>` vs fd-only `exec`, top-level `return` vs `return || true`,
        # background `&`, pipeline subshell, and prefixed/ANSI-C exit spellings).
        for case, pre_line in (
            ("exit_or_true", "exit 0 || true"),
            ("exit_and_cmd", "exit 0 && echo unreachable"),
            ("true_and_exit_or_true", "true && exit 0 || true"),
            ("false_or_exit_and_true", "false || exit 0 && true"),
            ("both_branches_exit", "echo probe && exit 0 || exit 1"),
            ("true_and_return", "true && return 0"),
            ("return_or_exit", "return 0 || exit 0"),
            ("exec_cmd_or_true", "exec >/dev/null true || echo unreachable"),
            (
                "prefixed_ansi_exit_or_true",
                r"""if false; then echo ok; fi; FOO="a\"$'x" ! builtin $'\x65xit' 0 \$'a' || true""",
            ),
            ("command_dollar_dquote_exit", 'command $"exit" 0 || true'),
        ):
            expect_fail(
                f"neg_klaw_gov_h6_{case}_before_install",
                lambda d, pre_line=pre_line: replace_gov_install_step(
                    d,
                    "      - name: Install klaw-gov\n"
                    "        run: |\n"
                    f"          {pre_line}\n"
                    "          {cmd}\n",
                ),
                "governance pin gate vacuous",
            )
        expect_pass(
            "pos_klaw_gov_h6_non_terminating_guards_before_install",
            lambda d: replace_gov_install_step(
                d,
                "      - name: Install klaw-gov\n"
                "        run: |\n"
                "          false && exit 0\n"
                "          true || exit 0\n"
                "          [ -n \"${SKIP_GOV:-}\" ] && exit 0 || true\n"
                "          echo probe || exit 1\n"
                "          (exit 0) || true\n"
                "          ( exit 0 ) || true\n"
                "          exit 0 | cat\n"
                "          exit 0 &\n"
                "          return 0 || true\n"
                "          exec 2>&1\n"
                "          exec > /dev/null\n"
                "          command -v exit >/dev/null\n"
                "          if false; then echo skip; exit 0; fi\n"
                "          {cmd}\n",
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
        expect_pass(
            "pos_klaw_gov_reordered_flags",
            lambda d: mutate_gov_install(d, _reorder_gov_tokens),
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
