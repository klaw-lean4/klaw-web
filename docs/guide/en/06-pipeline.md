---
id: pipeline
order: 6
lang: en
title: A Tour of the Pipeline
summary: The pipeline from raw law.go.kr XML through Lean verification, including all-source XML audits, full snapshot builds, and targeted slices.
updated: 2026-12-19
basis_commit: d2866da6823b
sources:
  - crates/klaw-build/src/main.rs
  - crates/klaw-emit/src/lib.rs
  - crates/klaw-tables/src/kdeleg.rs
  - crates/klaw-build/src/conv.rs
  - crates/klaw-audit/src/main.rs
  - crates/ksem-front/src/lib.rs
  - crates/klaw-norm/src/main.rs
  - crates/klaw-sem/src/main.rs
  - crates/klaw-build/README.md
keywords:
  - pipeline
  - stages
  - outputs
  - cache
  - incremental
---

# A Tour of the Pipeline

klaw's main command runs two steps:

```bash
klaw-build all --raw <XML_DIR> --out <OUT_DIR>
cd <OUT_DIR>/lean && lake build
```

This chapter walks through every stage printed in the console log.

## Overview

- `crates/klaw-build`: `all`, `full`, and `slice` orchestration across all pipeline stages, full snapshot builds, and upward-closed slices.
- `crates/klaw-audit` & `crates/klaw-xml`: parallel all-source XML audit (`source_audit.json`) and Stage 1 article-tree parsing + roundtrip check.
- `crates/klaw-resolve`, `crates/klaw-check`, `crates/klaw-emit`: Stages 2–4 citation linking, structural/Constitutional Court checks, and structural Lean emission.
- `crates/ksem-front`, `crates/ksem-earley`, `crates/klaw-sem`: Stage 5 sentence parser (lexer, lattice tagger, CFG + Earley + SPPF, S-attributed evaluation), *junyong* propagation, and sentence cache management.
- `crates/klaw-norm`: Stages 5–7 semantic checks, coverage accounting, and `Checks/` Lean emission.
- `crates/klaw-knp`, `crates/klaw-num`, `crates/klaw-tables`: noun-phrase layer, fine ceilings (`kfine`), delegation caps (`kcap`), progressive tax tables (`ktax`), delegation basis (`kdeleg`), quorums (`kquorum`), and arithmetic expressions (`karith`).

## Stage by Stage

1. **`[1 parse]` XML → Article Tree**: `parse_law_xml` (`crates/klaw-xml`) builds an Article/Paragraph/Subparagraph/Item tree, encodes branch articles (`3002`), reads annexes, filters by `--date` if given, records sha256, and verifies **Text-layer roundtrip** (concatenating parsed units matches raw body text modulo whitespace; 100.000%, `206,511 / 206,511` on the 29,512-statute corpus in the 2026-12-09 snapshot / 2026-12-12 re-analysis). Outputs `ast/*.json`.
2. **`[2 resolve]` Linker**: `crates/klaw-resolve` maps citations ("「민법」 제3조", "the same Act", "this Decree", "Arts. 1–3", aliases) to absolute addresses using nested scopes (`corpus → statute → alias → article → paragraph`, most-closely nested rule). Outcomes are `ok`, `ambiguous`, or `external`. Also collects delegation and *junyong* phrases. Cross-checked against an independent prototype linker, `klaw-tools compare-build`, and Lean kernel `Ref.ok` verification, plus manual audits of random agreed samples (`AGENTS.md` §8). Unquoted administrative-rule names use a narrow match: the exact corpus title must end in a recognized suffix and be followed by the article number with whitespace only. Aliases take precedence, and duplicate titles or titles with an attached postposition are not guessed.
3. **`[3 check]` & `[3b detc]` Structural Checks**: Detects missing/deleted citations (Grade A), duplicate articles (A), unreceived delegations (M), *junyong* cycles (M), addenda clashes, and Constitutional Court decision matches (`--detc`). Writes `faults.jsonl` and `summary.json`.
4. **`[4 emit]`, `[4b tax]`, `[4c cap]`**: Emits 128 MD5-hash buckets `Laws/B000..B127.lean` and `Refs/R000..R127.lean` (omitting empty buckets, splitting buckets over 2 MiB into `_{part:02}` submodules, and importing only referenced `Laws` submodules), writes `lake-manifest.json`, copies the kernel (`kernel_tree`), and creates 400-module shards (`Shards/S*.lean`). Even with `--no-sem`, runs progressive bracket checks (`crates/klaw-tables/src/ktax.rs` → `brackets.jsonl`, `Brackets/`), delegation cap checks (`crates/klaw-num/src/kcap.rs` → `caps.jsonl`, `Caps.lean`), and delegation basis checks (`crates/klaw-tables/src/kdeleg.rs` → `deleg.jsonl`, `Delegs.lean`): whether a phrase that a Decree or Rule quotes with its location, such as `Act Art. X(Y) "prescribed by Presidential Decree W"`, actually appears in that upper provision. Verdicts are exact, misplaced, drift, and noDeleg; for each finding the kernel re-checks the verdict over the provision text (`Core/Deleg.lean`, #205).

   The `klaw-tables` stages (`[4b tax]`, `[4c equiv]`, `[4d mirror]`) do not cross their input boundary silently: a broken law dict or schema violation, a string or number in a boolean cell such as `context`, a missing, absorbed, or duplicated option value, and an invalid `--date` or `--files-list` stop with a message on stderr and exit code 2, while wrapper `err` lines, near-miss unknown keys, and duplicate law names are reported as warnings and counted in the `run.input` block (`lines`, `laws`, `err`, `dup_name`, `empty`, `unknown_keys`, `code_problems`, `empty_law`). `all` and `run` collect this run's artifacts in a staging directory inside `out` and move them into place only after every stage has succeeded, so a later stage's failure leaves the previous outputs untouched. A `--no-lean` re-run reports how many Lean modules were left unrefreshed as `lean_stale`, and failing to delete a stale module stops with exit code 2 (#765, #822).

   In progressive rate tables a reversed range (`100만원 초과 50만원 이하`, over 1,000,000 up to 500,000) is not taken as a range, and a table whose first row does not start at 0 or whose last row still has an upper bound is reported as a `bracketOpen` (grade A) fault with a `Table.ok … = false` theorem. Single-row tables are kept rather than dropped. Amount notation with an empty value, stacked units, or misplaced commas is rejected with `ValueError`, and a very large fraction is never turned into `inf` (#822).
   `[4 emit]` (`klaw-emit`) follows the same rule (#823, #769): a citation line that is not an object or has no `status`, a law `kind` that is not a string, a string instead of a boolean in `context` or `deleted`, and a fault `kind` spelled differently from the canonical name stop with a message on stderr and exit code 1 (only a non-`ok` `status` is skipped). Two records with the same `(id, kind)` but different content report which one was kept, and two laws that would share one Lean definition name (`lean_ident`: a sanitized id plus `_h` and 16 hex digits of SHA-256, with ids that literally look like that also escaped) stop before either is hidden. `Dates.lean` normalizes dates to numbers before removing duplicates and rejects a date that is on the calendar. All inputs are validated before anything is written, so a late error never leaves a mixed old/new tree. Empty law input, a non-string law `id`, an unknown citation `status` or grade-A fault `kind`, an empty fault `dst`, a non-string name or effective date, a short `sha256`, an input inside the output tree, and ambiguous citation/fault attribution across a same-id kind split are errors. Law ids that would share one `numeric` value are split deterministically and, like over-cap chunks, reported as a warning. Stale cleanup covers the kernel-copy locations as well as `Laws/` and `Refs/` while preserving root modules owned by sibling stages (`penalty`, `klaw-num`, `klaw-tables`), and stops on failure. The penalty stage likewise rejects an unknown modality or empty `target_mods` instead of folding them to `none`. Generated files go to a unique temporary name, are `fsync`ed, keep the old file's permissions and are renamed over it; `--mods` does not follow symlinks and refuses a path equal to an input, and `--jobs 0`, an absorbed option value, or a non-UTF-8 argument is a usage error (exit code 2).
5. **`[5 sem]` & `[5b junyong]` Sentence Layer**: Cleans editorial tags, splits provisos and clauses, lexes citations (`⟦Rk⟧`) and predicates (`PRED_RULES`), lattice-tags words, runs native Rust Earley + SPPF (`crates/ksem-earley`, `crates/ksem-front`), and evaluates S-attributed semantics keeping up to `K = 12` distinct IR readings. Unparsed sentences are logged with failure reasons into `coverage.json`. Also runs `crates/klaw-knp` (`libkiwi` `0.25.x`), `resolve_anaphora`, `fold_items`, and `propagate_junyong` (`[5b junyong]`). Cached per statute in `sem/<id>.jsonl` (or `--cache-dir`) keyed by source sha256 + grammar/parser version hashes (`crates/klaw-sem`).
6. **Sharding & `[7 fine]` / `[7 check]`**: Norm, quantity, definition, and deadline records are streamed into hash-partitioned `shards/*.jsonl` by `(family, subj, act)` so memory stays bounded. Checks produce `conflicts.jsonl`, `conflict_groups.jsonl`, `resolved.jsonl`, `quantity_conflicts.jsonl`, `definition_conflicts.jsonl`, `typing.jsonl`, `fines.jsonl`, and `farkas_conflicts.jsonl`.
7. **`[emit]` & `lake build`**: `emit_checks` writes `Checks/{C,K,F,R,I,S,V,Q,T,P,W,Z}*.lean` and `check_symbols.json`. Running `lake build` re-verifies every theorem in the Lean kernel and runs `#audit_axioms` per shard.

## Incremental Runs and Common Flags

- `--incremental` compares `state.json` via `analysis.remembered_set` to identify changed statutes and statutes citing them, skipping work if nothing changed. `write_if_changed` avoids touching unchanged `.lean` files so `lake build` only rebuilds modified modules.
- Common flags: `--raw`, `--out`, `--context` (parent statutes for ordinances), `--no-sem`, `--no-lean`, `--jobs`, `--part N/K`, `--detc`, `--date`, `--doc KIND` (source type other than statutes), `--norms-from OUT` (reuse the norms of a finished statute build), `--cache-dir DIR` (`KLAW_CACHE_DIR` persistent stage cache), `--store DIR` (Plane 1 canonical store ingestion), and `--gpu off|local|cuda|rocm|wgpu|remote|auto` (`KLAW_GPU` / `KLAW_GPU_BACKEND`, default `off`, capping host staging buffers at 512 MiB and reclaiming them before `lake` tasks).

## Full Snapshot Builds and Slices

`klaw-build full --snap <snapshot> --out <out>` first checks every discovered source category's `body/` and `list/` XML in parallel (`crates/klaw-audit`). It writes catalog counts, XML validity, root tags, and body availability by category to `source_audit.json`; invalid XML makes the build fail. This is an XML structure/availability inventory, not legal analysis.

Normative analysis applies to every source type (#258). Statutes, administrative rules and ordinances are built first; the other six types then go through the same stages (citation linking → sentence grammar → contradiction checks → Lean) with statutes as context (`--no-docs` skips them). The separate check of provisions held unconstitutional remains (`--no-detc` disables it).

`crates/klaw-xml/src/kdocs.rs` and `crates/klaw-build/src/conv.rs` convert each type and fix which sections are read as norms:

| Type | Sections read as norms | Compared with |
|---|---|---|
| Constitutional Court decisions `detc` | holding summary, disposition | norms of the cited statutes; dispositions only within the document |
| Court precedents `prec` | holding summary, disposition | same |
| Legal interpretations `expc` | answer | same |
| Administrative appeal decisions `decc` | holding summary, disposition | same |
| Treaties `trty` | articles of the main text | only within that treaty (treaty rank: #190) |
| Annexes and forms `licbyl` | annex text inside the statute XML; table lines and non-sentences are only counted | norms of the parent statute's family |

- Reasons and full texts mix in party arguments and findings of fact, so they are not read as norms.
- A summary or disposition concerns one case, so each norm carries the condition "사안: case number". Because of it, a contradiction involving these documents never reaches B (all situations), only C (with a witness).
- Statute norms come from `--norms-from <statute build>`. Statute-to-statute pairs were already checked there and are not counted again.
- Results land in `<out>/<type>/` with the same files as a statute build. Large non-statute corpora are automatically sharded with corpus-specific ceilings (`eflaw_history` up to 10,000, long-body corpora `ttSpecialDecc` / `ordinbyl` / `nlrc` / `prec` up to 15,000, and other bulk corpora `max(--ordin-shard-max, 25,000)`, while honoring any smaller `--ordin-shard-max`) and merged into `summary.json`.

 The build uses incremental runs and can optionally build generated Lean projects with `--lake`.

`klaw-build slice --base <out>/law --target "<statute name or ID>" --out <slice-out>` selects the target and its upward closure through cited same-or-higher-tier documents, named parent statutes, and the Constitution. Documents cited by the slice but outside it are context only. `--down` also adds documents that directly cite the target; `--dry-run` prints the plan without building.
