#!/usr/bin/env python3
"""Mechanical verifier and index/status generator for docs/guide (#12).

Enforces:
1. Chapter pair & YAML frontmatter validity (ko/en 1:1 pairs, identical normalized sources,
   valid ISO updated date, 7..40-char hex basis_commit, ancestor check in klaw-web git history).
2. Byte-exact sync of docs/guide/index.json, docs/guide/README.md main TOC
   (compatible with `klaw-tools guide-check`), and per-language update/scope status table,
   plus explicit English concise-edition disclosure in docs/guide/README.md.
3. Heading hierarchy & uniqueness: starts with `# <title>`, >= 1 `##` heading per chapter,
   no skipped heading levels, and zero duplicate heading slugs per chapter.
4. Markdown table column-count integrity across README.md, MAINTAINING.md, and all chapters.
5. Glossary table row parity between ko/90-glossary.md and en/90-glossary.md.
6. Zero retired Python / legacy `rust/<crate>` paths across active guide files & tools (INV-09).
7. PDF filter & header invariants (unified `is_sym`, `\\tracinglostchars=3`, required macro guard),
   plus optional `--test-pdf` positive/negative pandoc + XeLaTeX regression tests (INV-03).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

LANGS = ("ko", "en")
TOC_START = "<!-- guide-toc:start -->"
TOC_END = "<!-- guide-toc:end -->"
STATUS_START = "<!-- guide-lang-status:start -->"
STATUS_END = "<!-- guide-lang-status:end -->"

CHAPTER_FILE_RE = re.compile(r"^(\d{2})-([a-z0-9-]+)\.md$")
HEX_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
FENCE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")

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
    ("stale 206,505 roundtrip numerator", re.compile(r"\b206,505\b")),
    ("stale 99.997% roundtrip rate", re.compile(r"\b99\.997%")),
    ("stale 1,094,334 valid-citation count", re.compile(r"\b1,094,334\b")),
    ("stale 1,120,712 citation denominator", re.compile(r"\b1,120,712\b")),
    ("stale 345,878 audited-declaration count", re.compile(r"\b345,878\b")),
    ("stale 96.63% IR rate", re.compile(r"\b96\.63%")),
    ("stale 2,595,472 IR numerator", re.compile(r"\b2,595,472\b")),
    ("stale 2,686,015 IR denominator", re.compile(r"\b2,686,015\b")),
    ("stale 3.37% unparsed rate", re.compile(r"\b3\.37%")),
]


def parse_frontmatter(path: pathlib.Path, rel: str, errors: list[str]) -> tuple[dict[str, Any], str, int]:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        errors.append(f"{rel}: missing opening YAML frontmatter '---'")
        return {}, text, 1
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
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
        if raw.startswith("  - "):
            if cur_list_key is None:
                errors.append(f"{rel}:{lineno}: list item outside list field")
                continue
            item = raw[4:].strip()
            if not item:
                errors.append(f"{rel}:{lineno}: empty list item in {cur_list_key}")
                continue
            fm[cur_list_key].append(item)
            continue
        if ":" not in raw:
            errors.append(f"{rel}:{lineno}: malformed frontmatter line {raw!r}")
            continue
        key, val = raw.split(":", 1)
        key = key.strip()
        val = val.strip()
        if key in fm:
            errors.append(f"{rel}:{lineno}: duplicate frontmatter key {key!r}")
            continue
        if key in list_keys:
            if val:
                errors.append(f"{rel}:{lineno}: list key {key!r} must not have inline value")
            fm[key] = []
            cur_list_key = key
        elif key in scalar_keys:
            cur_list_key = None
            if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                val = val[1:-1]
            fm[key] = val
        else:
            cur_list_key = None
            errors.append(f"{rel}:{lineno}: unknown frontmatter key {key!r}")

    for req in scalar_keys | list_keys:
        if req not in fm:
            errors.append(f"{rel}: missing required frontmatter key {req!r}")

    body = "\n".join(lines[end_idx + 1 :])
    return fm, body, end_idx + 2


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

        # Retired path check applies both inside and outside code fences in active guide docs.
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

        # Table column consistency check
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
            "그다음 rust/target/release/klaw-tools guide-check --write 를 돌린다. PDF 는 CI(guide-pdf)가 산출물로 만든다.",
        ],
        "pdf_artifact": "GitHub Actions (guide-pdf)",
        "pdf_build_cmd": "rust/target/release/klaw-tools guide-build",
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
        "| # | 장 ID | 한국어 갱신 (`basis_commit`) | English Updated (`basis_commit`) | 절 수 (`##` ko / en) | 판본 구성 |",
        "|---|---|---|---|---|---|",
    ]
    for ko in paired:
        cid = ko["id"]
        en = en_map[cid]
        scope = "1:1 대칭판" if cid in ("glossary", "faq", "contributing-and-workflow") or ko["h2"] == en["h2"] else "ko 상세본 / en 핵심 요약본"
        rows.append(
            f"| {ko['order']:02d} | `{cid}` | {ko['updated']} (`{ko['basis_commit']}`) | {en['updated']} (`{en['basis_commit']}`) | {ko['h2']} / {en['h2']} | {scope} |"
        )
    return "\n".join(rows)


def replace_marker_block(text: str, start_marker: str, end_marker: str, payload: str, errors: list[str], label: str) -> str:
    s_cnt = text.count(start_marker)
    e_cnt = text.count(end_marker)
    if s_cnt != 1 or e_cnt != 1:
        errors.append(f"docs/guide/README.md: expected exactly one {label} marker pair ({start_marker} .. {end_marker})")
        return text
    s_idx = text.index(start_marker) + len(start_marker)
    e_idx = text.index(end_marker)
    if s_idx > e_idx:
        errors.append(f"docs/guide/README.md: {label} markers out of order")
        return text
    return text[:s_idx] + "\n" + payload + "\n" + text[e_idx:]


def check_pdf_tools_static(guide_dir: pathlib.Path, errors: list[str]) -> None:
    header = (guide_dir / "tools" / "header.tex").read_text(encoding="utf-8")
    lua = (guide_dir / "tools" / "codeblock.lua").read_text(encoding="utf-8")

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
    for required_snippet in ("local function is_sym(cp)", "local function expand_tabs(line)", "numberLines", "traverse = \"topdown\""):
        if required_snippet not in lua:
            errors.append(f"docs/guide/tools/codeblock.lua: missing `{required_snippet}`")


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

    sample_md = (
        "# 제목 ⊢ `ascii_code` 기호 {#chap-smoke}\n\n"
        "본문 기호: ∀ ∃ ∧ ∨ ∈ ∉ ⊆ ⇒ ⟺ ∘ − ≤ ≥ ≠ ¬ ↔ α₁ ℕ ⟨2, 3⟩ ⟦R1⟧ ► ◄ ▼ △.\n\n"
        "인라인 코드: `a  b` (연속 공백), `crates/klaw-tools/src/guide_build.rs:very-long-identifier\\with:separators`, "
        "`∘ − ≤ ℕ α₁ ⟦R1⟧ 한글`.\n\n"
        "```{.lean .numberLines startFrom=\"10\" title=\"Sample.lean\" #code-sample}\n"
        "theorem t : ∀ x ∈ S, x ≤ 10 ∧ x ≠ 0 ⇒ ℕ ⊢ ⟨x⟩ := by\n"
        "\tdecide -- 탭 정렬\t열 확인 (ｱ 반각 / 한글 2칸)\n"
        "```\n\n"
        "```text\n"
        "```\n"
    )

    with tempfile.TemporaryDirectory() as td_str:
        td = pathlib.Path(td_str)
        pre_file = td / "pre.tex"
        pre_file.write_text(pre_macros, encoding="utf-8")

        # 1. Verify LaTeX output preserves bookmark symbol, consecutive spaces, and empty Verbatim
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
            if "{제목 ⊢ ascii\\_code 기호}" not in tex_out and "{제목 ⊢ ascii_code 기호}" not in tex_out:
                errors.append(f"PDF bookmark lost symbol in Header output: {tex_out[:240]!r}")
            if "a ~b" not in tex_out:
                errors.append("Inline Code failed to preserve consecutive spaces (`a ~b`)")
            if "numbers=left,numbersep=6pt,firstnumber=10" not in tex_out:
                errors.append("CodeBlock failed to preserve `.numberLines` and `startFrom` attributes")
            if "lean \\gsym{·} Sample.lean" not in tex_out and "lean · Sample.lean" not in tex_out:
                errors.append("CodeBlock failed to render fence language and title badge")
            if "\\begin{Verbatim}[commandchars=\\\\\\{\\},fontsize=\\small,frame=leftline,framerule=0.6pt,rulecolor=\\color{guiderule},xleftmargin=4pt,framesep=6pt]\n\\end{Verbatim}" not in tex_out:
                errors.append("Empty CodeBlock produced unexpected blank line inside Verbatim")

        # 2. Positive XeLaTeX compilation with \tracinglostchars=3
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

        # 3. Negative control A: missing required \guidechapprefix macro MUST fail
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

        # 4. Negative control B: glyph missing from font MUST fail under \tracinglostchars=3
        unmapped_pre = td / "unmapped_pre.tex"
        unmapped_pre.write_text(
            pre_macros.replace("Noto Sans CJK KR Bold", "DejaVu Sans Mono").replace("Noto Sans CJK KR", "DejaVu Sans Mono"),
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


def main() -> int:
    ap = argparse.ArgumentParser(description="Check or update docs/guide mechanical invariants.")
    ap.add_argument("--root", default=None, help="Repository root (defaults to parent of scripts/)")
    ap.add_argument("--write", action="store_true", help="Regenerate index.json and README.md marker tables")
    ap.add_argument("--test-pdf", action="store_true", help="Run pandoc + XeLaTeX positive/negative regression tests")
    args = ap.parse_args()

    root = pathlib.Path(args.root).resolve() if args.root else pathlib.Path(__file__).resolve().parent.parent
    guide_dir = root / "docs" / "guide"
    errors: list[str] = []

    if not guide_dir.is_dir():
        print(f"FAIL: missing guide directory {guide_dir}", file=sys.stderr)
        return 1

    chapters_by_lang: dict[str, list[dict[str, Any]]] = {"ko": [], "en": []}
    glossary_tables: dict[str, list[int]] = {}

    for lang in LANGS:
        lang_dir = guide_dir / lang
        if not lang_dir.is_dir():
            errors.append(f"docs/guide/{lang}: directory missing")
            continue
        seen_ids: set[str] = set()
        seen_orders: set[int] = set()
        for p in sorted(lang_dir.glob("*.md")):
            rel = f"docs/guide/{lang}/{p.name}"
            m = CHAPTER_FILE_RE.match(p.name)
            if not m:
                errors.append(f"{rel}: filename must match NN-slug.md")
                continue
            file_order = int(m.group(1))
            file_id = m.group(2)
            fm, body, body_start = parse_frontmatter(p, rel, errors)
            if not fm:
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
            try:
                dt.date.fromisoformat(upd)
            except ValueError:
                errors.append(f"{rel}: invalid ISO calendar date `updated: {upd}`")

            basis = str(fm.get("basis_commit", ""))
            if not HEX_COMMIT_RE.match(basis):
                errors.append(f"{rel}: invalid `basis_commit: {basis}` (must be 7..40 lowercase hex digits)")
            else:
                anc = git_commit_is_ancestor(root, basis)
                if anc is False:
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

    if "ko" in glossary_tables and "en" in glossary_tables:
        if glossary_tables["ko"] != glossary_tables["en"]:
            errors.append(
                f"docs/guide/en/90-glossary.md: glossary table row counts {glossary_tables['en']} "
                f"do not match ko/90-glossary.md {glossary_tables['ko']}"
            )

    # Check README.md and MAINTAINING.md bodies
    readme_path = guide_dir / "README.md"
    maint_path = guide_dir / "MAINTAINING.md"
    readme_raw = readme_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    maint_raw = maint_path.read_text(encoding="utf-8").replace("\r\n", "\n")

    check_markdown_body("docs/guide/README.md", readme_raw, 1, None, root, errors)
    check_markdown_body("docs/guide/MAINTAINING.md", maint_raw, 1, None, root, errors)

    if ("축약" not in readme_raw and "요약" not in readme_raw) or (
        "concise" not in readme_raw.lower() and "abridged" not in readme_raw.lower()
    ):
        errors.append(
            "docs/guide/README.md: must explicitly disclose that English (`en/`) is a concise/abridged companion edition"
        )

    check_pdf_tools_static(guide_dir, errors)

    if not errors or args.write:
        index_obj = build_index(chapters_by_lang)
        index_text = json.dumps(index_obj, ensure_ascii=False, indent=2) + "\n"
        toc_block = build_toc(index_obj)
        status_block = build_lang_status_table(chapters_by_lang)

        updated_readme = replace_marker_block(readme_raw, TOC_START, TOC_END, toc_block, errors, "guide-toc")
        updated_readme = replace_marker_block(
            updated_readme, STATUS_START, STATUS_END, status_block, errors, "guide-lang-status"
        )

        index_path = guide_dir / "index.json"
        if args.write and not errors:
            index_path.write_text(index_text, encoding="utf-8", newline="\n")
            readme_path.write_text(updated_readme, encoding="utf-8", newline="\n")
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

    if args.test_pdf:
        errors.extend(run_pdf_regression_tests(root))

    if errors:
        for e in errors:
            print(f"FAIL: {e}", file=sys.stderr)
        print(f"guide check failed: {len(errors)} issue(s)", file=sys.stderr)
        return 1

    print(
        f"guide check ok ({len(chapters_by_lang['ko'])} ko/en chapter pairs, "
        f"{sum(glossary_tables.get('ko', []))} glossary terms"
        f"{', pdf tests ok' if args.test_pdf else ''})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
