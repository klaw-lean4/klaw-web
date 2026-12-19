---
id: trust-and-limits
order: 15
lang: en
title: Trust Boundaries and Limitations
summary: The Trusted Computing Base (TCB), why '0 Grade B contradictions' reflects granularity rather than perfection, readings_truncated (K=12), fidelity/roundtrip rates, open-textured areas, and the respective kernel replay scopes of check.sh and CI.
updated: 2026-12-19
basis_commit: d2866da6823b
sources:
  - docs/RIGOR.md
  - docs/ROADMAP.md
  - scripts/check.sh
  - scripts/lake_gate.sh
  - scripts/check_runner.sh
  - crates/klaw-audit/src/main.rs
  - crates/klaw-check/src/lib.rs
  - tests/test_check_gate.sh
  - tests/test_check_runner.sh
keywords:
  - TCB
  - limitations
  - granularity
  - readings_truncated
  - check.sh
---

# Trust Boundaries and Limitations

## 1. Trusted Computing Base (`docs/RIGOR.md` §9)

- **Lean kernel**: trusted, and re-verified from scratch in CI via `leanchecker --fresh KLawC` (`native_decide` is banned).
- **Theorem statements match Korean law**: human review (`docs/REVIEW.md`).
- **Front-end parser & checkers (XML → IR)**: largest untrusted surface—mitigated by Rust crate unit/regression tests (`cargo test --locked`), independent build cross-checks (`klaw-tools compare-build`), Text-layer roundtrip (100.000%, `206,511 / 206,511` on the 2026-12-09 snapshot / 2026-12-12 re-analysis), IR fidelity/roundtrip metrics (`klaw-tools ir-metrics`: ≥ 85.8% fidelity floor on the 79-statute slice; 82.9% IR roundtrip in issue #62), and audit counterexample suites.
- **`law.go.kr` data**: sha256 hashes and snapshot dates recorded.

## 2. Why "0 Grade B Contradictions" Does Not Mean Zero Legal Contradictions

On the 4,506-statute baseline (`docs/RIGOR.md` §12), only **0.2% (1 of 435)** of conflict candidates were confirmed to target the identical act, and only **14.3%** of norm subjects matched a statutory definition verbatim. Much of "0 Grade B" reflects coarse granularity—many pairs never land in the same `(family, subject, act)` bucket yet.

## 3. Truncation, Unparsed Units, and Open-Textured Law

- **`readings_truncated`**: Earley/SPPF keeps up to `K = 12` distinct equal-cost readings per node. On the 79-statute slice, 9,686 units were truncated (69.5% truncation rate noted in open idea #48). Truncated units cannot be promoted to Grade B.
- **Unparsed units**: 1.6% on the 4,506-statute initial baseline (`3.22%`, `86,258 / 2,681,591` on the 29,512-statute corpus; 2026-12-09 snapshot, 2026-12-12 re-analysis) are `.opaque` (`undetermined` in `Cover.lean`). "Conflict-free" applies only to the parsed portion.
- **Unlinked modules (`docs/ROADMAP.md`)**: `DutyClash.lean` (no act-mutex extractor yet), `crates/klaw-tables/src/kamend.rs` (not yet wired to collected data), precedent/interpretation API collection (awaits API key), `crates/klaw-knp` (currently measurement-only), `datalog` (cross-checked on small graphs in `check.sh` 7c).

## 4. `scripts/check.sh` Safety Net

Before any PR merges, `scripts/check.sh` runs: (1) banned-token scan, (2) `opaque` location check, (3) root-import check, (4) Rust workspace unit/regression suites (`cargo test --locked`) plus the check-runner failure-accumulation mutation test, (5) `lake_gate.sh` checks the original `lean/` build, errors/`sorry`, and axiom audit, and replays every original kernel module with `leanchecker` (without `--fresh`), (6/6b/6c) end-to-end builds and shard audits for `sample`, `sample_tax`, and `sample_checks`—the primary generated project also replays its copied `Core/`, `Theories/`, and generated code with `leanchecker`—(6d) mutation tests check that the gate rejects injected faults, including a false theorem added with kernel checking skipped, which only the replay rejects, (7) `pilot/` build, (7b/7c) Farkas & Datalog kernel cross-checks, (8) `-- REVIEW: #N` tag check, and (9) Lean warning log.

The separate CI `kernel-replay` job runs `lake env leanchecker --fresh KLawC` on the original kernel. `check.sh` replays only our own modules, without `--fresh`: because `AuditCmd.lean` imports `Lean`, `--fresh` re-adds the whole Lean library from `Init` and takes about 100 seconds. CI runs the `--fresh` replay on every PR; to run it on the server too, use `LAKE_GATE_FRESH=1 bash scripts/check.sh`.
