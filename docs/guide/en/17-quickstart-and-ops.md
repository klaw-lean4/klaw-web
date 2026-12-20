---
id: quickstart-and-ops
order: 17
lang: en
title: Running It Yourself
summary: Prerequisites (Rust 1.100.1, Lean 4 v4.35.0), full builds with all-source XML audits, targeted slices, check.sh, sample builds, review cards, and guide maintenance.
updated: 2026-12-19
basis_commit: d2866da6823b
sources:
  - README.md
  - scripts/check.sh
  - crates/klaw-build/src/main.rs
  - crates/klaw-tools/src/render_review.rs
  - crates/klaw-tools/src/guide_check.rs
  - crates/klaw-tools/src/guide_build.rs
keywords:
  - quickstart
  - commands
  - check.sh
  - samples
  - guide maintenance
---

# Running It Yourself

## 1. Prerequisites

- **Rust `1.100.1`** (`cargo`) for the orchestrator (`klaw-build`), front-end/checkers/emitter (`klaw-emit`), and maintenance tools (`klaw-tools`)
- **Lean 4 `v4.35.0`** via `elan` (`lean/lean-toolchain`)
- Optional: `libkiwi` (`0.25.x`) for `klaw-knp`, and `pandoc` 3.x + XeLaTeX for building this guide's PDFs.

## 2. Full Check & End-to-End Sample Runs

```bash
# Full check suite (Rust workspace tests, Lean builds, axiom audit, pilot build)
bash scripts/check.sh

# End-to-end sample run + Lean kernel verification
klaw-build all --raw tests/samples/sample --out /tmp/kx
cd /tmp/kx/lean && lake build

# Kernel-only, independent kernel replay, and pilot-only builds
cd lean && lake build
cd lean && lake env leanchecker --fresh KLawC
cd pilot && lake build
```

A final `CHECK OK` means the Rust workspace checks, Lean kernel/pilot builds, and axiom audits passed, not that every possible defect has been ruled out.

## 3. Review Cards and Full/Slice Builds

```bash
klaw-tools render-review --build /tmp/kx --out /tmp/kx/REVIEW_CARDS.md
klaw-tools render-review --diff /tmp/old /tmp/kx --out /tmp/diff.md
```

For real `law.go.kr` data, use `klaw-build all --raw <law body dir>`, `--context <parent law dir>` for ordinances, and `--part N/K` for sharded runs.

For a full snapshot or a targeted build slice, use `klaw-build`:

```bash
klaw-build full --snap /path/to/snapshot --out /tmp/full
klaw-build slice --base /tmp/full/law --target "개인정보 보호법 시행령" --out /tmp/part --dry-run
```

`full` checks the `body/` and `list/` XML in every discovered source category in parallel (`klaw-audit`) and records catalog counts, XML validity, root tags, body availability, and structural errors in `source_audit.json`. Invalid XML makes the build fail. Normative analysis applies to every source type (#258). Statutes, administrative rules and ordinances are built first; the other six types then go through the same stages (citation linking → sentence grammar → contradiction checks → Lean) with statutes as context (`--no-docs` skips them). Chapter 6 lists the sections read for each type. `slice` follows cited same-or-higher-tier documents, named parent statutes, and the Constitution; `--down` also adds documents that directly cite the target. Use `--dry-run` to inspect the plan.

## 4. Maintaining and Rebuilding This Guide

```bash
klaw-tools guide-check --affected    # find chapters affected since origin/develop
klaw-tools guide-check --write       # regenerate index.json and README TOC
klaw-tools guide-build               # build ko & en PDFs in docs/guide/pdf/
klaw-tools guide-check               # check format, language pairs, and index (freshness is a warning)
klaw-tools guide-check --check-pdf   # check PDF source hashes
```

Use `--strict` only when freshness warnings should fail the check.
