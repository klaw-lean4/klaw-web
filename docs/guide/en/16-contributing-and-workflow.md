---
id: contributing-and-workflow
order: 16
lang: en
title: Contributing and Workflow
summary: How to contribute without Lean, the zero-runtime-LLM rule and gated rule-table updates, Idea → Issue → PR workflow, dev/<category>-<task> branching, PR review rules, and develop auto-merge.
updated: 2026-12-19
basis_commit: d2866da6823b
sources:
  - CONTRIBUTING.md
  - AGENTS.md
  - docs/agents/README.md
  - docs/BRAINSTORMING.md
  - docs/REVIEW.md
  - docs/agents/review.md
keywords:
  - contributing
  - workflow
  - branches
  - review
  - auto-merge
  - no runtime LLM
---

# Contributing and Workflow

Humans and AI agents read different entry points. Humans read `CONTRIBUTING.md`; agents read `AGENTS.md` plus the procedure manuals in `docs/agents/` (workflow, review, ideas, shared server, writing on GitHub). The pipeline and proof invariants are the same for both; only duties that weigh differently, such as reviewing other PRs, are written separately.

## 1. Contributing Without Lean (`CONTRIBUTING.md`)

- **Review `review`-labeled issues** against `law.go.kr` source texts (`docs/REVIEW.md`).
- **Report false positives** using the issue template (confirmed cases become unit/regression tests in the relevant Rust crates such as `crates/ksem-front`, `crates/klaw-resolve`, and `crates/klaw-check`).
- **Collect alternative readings** in GitHub Discussions.

Only official sources (statutes, court precedents, Constitutional Court decisions, official interpretations) are accepted; academic theories are excluded.

## 2. Zero Runtime LLMs (and the One Offline Exception)

No LLM may ever run inside the verification pipeline (`AGENTS.md` §1). The sole permitted use is offline: feeding **failed sentences** to an LLM to propose updates to declarative rule tables (predicates, lexer, grammar), which are accepted only if a deterministic gate confirms: (1) only data tables changed, (2) corpus parse rate does not drop and **previously parsed IRs do not change**, (3) `scripts/check.sh` passes (`CHECK OK`), and (4) provenance is recorded.

## 3. Idea → Issue → PR

Open-ended problems start in GitHub Discussions **Ideas** (diverge independently before reading others' proposals, then converge via comparison table for human selection). Agreed bugs and tasks get an **Issue** first—recording ≥ 2 candidate causes or approaches and decisive evidence per `docs/BRAINSTORMING.md`—followed by a **PR** (`Fixes #N`).

## 4. Branches and Never-Commit Rules

- **Branches**: Always branch off `develop` as `dev/<category>-<task>` (e.g., `dev/feat-…`, `dev/fix-…`, `dev/docs-…`, `dev/refactor-…`, `dev/test-…`, `dev/chore-…`, `dev/parser-…`, `dev/lean-…`). Never use agent-name prefixes (`claude/…`) or `develop/<task>`. PRs target `develop`; `main` receives PRs only from `develop`.
- **Never commit (`AGENTS.md` §6)**: raw `law.go.kr` XMLs/snapshots/build outputs, API keys (`OC`), personal emails/local paths, or server addresses/accounts/paths and webhook URLs. Because the repository is public, keep these out of issues, PRs, and Discussions as well; only hand-written synthetic fixtures belong in `tests/samples/`.

## 5. PR Reviews and Stopping Conditions

1. **Before opening your own PR**: Agents on the automatic-review roster and scheduled autonomous agents must review **all** open PRs first—even unrelated files. For humans and single-PR human-directed agents, this is recommended rather than a precondition (#148).
2. **Independent verification**: Never copy the author's `CHECK OK`; run `scripts/check.sh` and counterexample checks yourself.
3. **Review format & stopping rules**: Follow `docs/agents/review.md` with at least one alternative or open question on round 1. Separate **blocking** vs. **non-blocking** findings; re-review only when `HEAD` changes (diff-only, max 3 rounds per reviewer).

## 6. `develop` Merge Conditions and Human-Approval Paths

PRs to `develop` may be squash-merged once `scripts/check.sh` + CI pass, every listed automatic-review agent whose account differs from the author approves (at least one required), and zero Request changes remain. PRs touching the Lean kernel (`lean/KLawC/Core/`, `Theories/`), `Audit*.lean`, CI workflows (`.github/workflows/`), `scripts/check.sh`, `scripts/check_runner.sh`, `tests/test_check_runner.sh`, top-level configuration (`.dockerignore`, `.gitignore`, `.gitattributes`, `.gemini/`), the agent skill store (`.claude/skills/`, `crates/klaw-tools/src/skill_check.rs`, `THIRD_PARTY_NOTICES.md`), or `AGENTS.md`/`CLAUDE.md`/`CONTRIBUTING.md` also require human approval. Skills are added one per PR and vetted with `vet-skill` (`.claude/skills/README.md`).

## 7. Mention Rules

Do not ping humans with `@login` in PRs, issues, or commits—use backticks or plain names. Mention a person at most once per PR/issue only when a human-only decision (merge approval, reading choice) is required right now. Agents never mention other agents; `klaw-tools mention-audit --repo klaw-lean4/klaw-lean4` audits compliance afterward.

## Summary

- You can contribute without Lean through source-text verification, false-positive reports, and alternative readings.
- Runtime LLMs are strictly banned; offline rule-table proposals must pass deterministic gates.
- Use `dev/<category>-<task>` branches off `develop`, file an issue first, and never commit raw statutory data, secrets, or local/server paths.
