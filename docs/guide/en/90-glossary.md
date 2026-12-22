---
id: glossary
order: 90
lang: en
title: Glossary
summary: Plain-language definitions of legal, logic/math, Lean/verification, and compiler and klaw pipeline terms used throughout this guide, with chapter cross-references.
updated: 2026-12-20
basis_commit: d2866da6823b
sources:
  - docs/RIGOR.md
  - README.md
  - AGENTS.md
  - crates/klaw-build/src/main.rs
  - lean/KLawC/Core/Deontic.lean
  - lean/KLawC/Core/Refs.lean
  - scripts/check.sh
keywords:
  - glossary
  - terms
---

# Glossary

## 1. Legal Terms

| Term | Korean | Meaning | Ch. |
|---|---|---|---|
| **Addenda** | 부칙 (*buchik*) | Final provisions on effective dates and transitional rules | 2, 7 |
| **Administrative fine** | 과태료 (*gwataeryo*) | Non-criminal monetary penalty subject to statutory ceilings | 2, 10 |
| **Amendment instruction** | 개정문 | Statutory wording command ("In Art. N, replace 'A' with 'B'") | 2, 15 |
| **Annex / Schedule** | 별표 (*byeolpyo*) | Appended table (fine schedules, fee tables) | 2, 10 |
| **Article / Para / Subpara / Item** | 조·항·호·목 | Statutory hierarchy: 제N조 → ① → 1. → 가. | 2 |
| **Branch number** | 가지번호 | Inserted numbering like 제3조의2 (encoded as `3002`) | 2 |
| **Citation / Cross-reference** | 인용 | Expression pointing to another provision or statute | 2, 7 |
| **Constitutional nonconformity** | 헌법불합치 | Ruling keeping an unconstitutional provision temporarily until an amendment deadline | 2, 7 |
| **Delegation** | 위임 (*wiim*) | "Prescribed by Presidential Decree", delegating rules to a lower tier | 2, 7, 10 |
| **First / second sentence** | 전단 / 후단 | First and second sentences within a two-sentence paragraph | 2 |
| **Law family** | 법령 가족 | An Act with its Presidential Decree & Ministerial Rules (`family_key`) | 2, 9 |
| **Legal hierarchy** | 위계 (*wigye*) | Constitution → Act → Decree → Rule → Admin Rule; Ordinance → Local Rule | 2, 11 |
| ***Lex specialis*** | 특별법 우선 | More specific norm overrides general norm at the same tier | 4, 9 |
| **Modality** | 양상 (*yangsang*) | `OBL` (obligation), `PROH` (prohibition), `PERM` (permission), `NOPOWER` | 2, 3 |
| ***Mutatis mutandis*** | 준용 (*junyong*) | Applying another article with necessary substitutions | 2, 7, 8 |
| ***Ne bis in idem* (same-session bar)** | 일사부재의 | Bar against re-introducing a rejected bill in the same session (National Assembly Act Art. 92) | 14 |
| **Open texture** | 열린 개념 | Indeterminate phrases ("justifiable ground") left uninterpreted | 4, 11 |
| **Presidential Decree / Ministerial Rule** | 시행령 / 시행규칙 | Subordinate Presidential Decrees and Prime Ministerial / Ministerial Rules under an Act | 2 |
| **Proviso** | 단서 (*danseo*) | "Provided, That …" (`다만`), stating an exception to the main text | 2, 4 |
| **Statutory reservation** | 법률유보 | Duty/restriction requires statute or higher-tier delegation | 2, 4, 9 |

## 2. Logic & Math Terms

| Term | Meaning | Ch. |
|---|---|---|
| **Atom** | Uninterpreted proposition identified by an integer ID | 3, 4 |
| **Constraint / CNF** | Conjunctive normal form clauses constraining relationships among atoms | 3, 4 |
| **Default logic** | Reasoning where rules apply unless an exception holds (Catala style) | 4 |
| **Disjoint** | Two intervals/sets with empty intersection | 3, 10 |
| **Dominator** | Node every path from the root must pass through | 3, 18 |
| **Farkas certificate** | Non-negative multipliers proving linear constraints are infeasible | 3, 10 |
| **Graph** | Collection of nodes and directed edges representing citations or *junyong* | 3, 18 |
| **Interval (`Iv`)** | Numeric range distinguishing closed (`이상`/`이하`) and open (`초과`/`미만`) endpoints | 3, 10 |
| **Linear inequality (`Lin`)** | Inequality of the form `a·x ≤ b` over integer variables | 3, 10 |
| **Literal** | Atom or its negation; `(Nat × Bool)` where `true` = negated | 3 |
| **Principle of explosion** | Classical logic effect where one `False` proves anything | 4, 11 |
| **Proposition** | Statement determined to be true or false | 3 |
| **SCC** | Strongly connected component (maximal mutually reachable subgraph) | 3, 7, 18 |
| **Truth value (`Bool`)** | Concrete Boolean values `true` and `false` | 3 |
| **Universal (`∀`) / Existential (`∃`)** | Quantification over "all cases/readings" vs. "at least one case/reading" | 3 |
| **Valuation (`Val`)** | Truth assignment `Nat → Bool` to all atoms | 3 |
| **Witness** | Concrete valuation or value proving an existential (`∃`) claim | 3, 9 |

## 3. Lean & Verification Terms

| Term | Meaning | Ch. |
|---|---|---|
| **Axiom** | Premise accepted without proof; klaw permits only Lean's 3 standard axioms | 5, 11 |
| **Axiom audit (`#audit_axioms`)** | Build-time check that every declaration uses only `propext`, `Classical.choice`, `Quot.sound` | 5, 11 |
| **Banned tokens** | Forbidden tokens (`axiom`, `opaque`, `sorry`, `admit`, `implemented_by`, `native_decide`, `partial def`, etc.) blocked by `check.sh` | 5, 15 |
| **Coverage** | Share of statutory sentences or citations successfully parsed or resolved | 8, 13 |
| **Cross-verification** | Cross-checking pipeline front-end/checker outputs with independent Lean 4 kernel re-verification (`klaw-emit`, `leanchecker`) | 6, 7 |
| **`decide` / `native_decide`** | Kernel evaluation (allowed) vs. compiled native execution (banned) | 5 |
| **General theorem** | Reusable theorem proved once by hand and applied across generated modules | 4, 5, 11 |
| **Golden vectors** | Reference input/output pairs in the `klaw-spec` contracts, used to check stage implementations against the contract | 6, 15, 16 |
| **Kernel** | Small trusted type-checker inside Lean (`leanchecker --fresh` re-runs it) | 5, 15 |
| **`leanchecker`** | `leanchecker --fresh` tool replaying compiled `.olean` declarations from scratch in CI | 5, 15 |
| **`opaque`** | Uninterpreted constant; the current `check.sh` bans declarations everywhere under `lean/KLawC/` (no exception) | 4, 11 |
| **Soundness** | Theorem that a fast `Bool` check passing implies the `Prop` spec holds | 7, 10, 11 |
| **`sorry` / `native_decide`** | Skipping proofs or trusting compiled native code; strictly banned in klaw | 5 |
| **Structural recursion** | Recursion decreasing on input structure so `decide` reduces cleanly | 5 |
| **TCB** | Trusted Computing Base—minimal components that must be trusted | 5, 15 |

## 4. Compiler & klaw Terms

| Term | Meaning | Ch. |
|---|---|---|
| **Anaphora** | Cross-sentence reference ("in such cases", "such term") | 8 |
| **Bucket / Shard** | Laws/refs in 128 hash buckets; generated modules in 400-module shards (`S000.lean`, …) for scalable builds | 12 |
| **CFG** | Context-free grammar defining valid phrase and clause structures | 8 |
| **Cover (`Cover.lean`)** | Total 4-way classification including unparsed `.opaque` units | 4, 9, 11 |
| **Fidelity** | Measured agreement between Norm IR slots and source statutory clauses (`pilot/KLaw/Fidelity.lean`) | 8, 14, 15 |
| **Formalization failure** | Unparsed sentence counted honestly in `coverage.json` | 1, 8 |
| **Full snapshot build** | `klaw-build full`: audits XML for all source types (`klaw-audit`) and runs normative analysis across every source category | 6, 17 |
| **Granularity** | How finely norm slots (subject, act, object, condition, time, amount) are structured | 8, 15 |
| **Incremental run (`--incremental`)** | Re-checking only changed statutes and reverse-citation dependents | 6, 18 |
| **IR** | Intermediate representation between raw text and Lean | 6, 8 |
| **Lattice (word tagger)** | Word sequence carrying all candidate part-of-speech tags per token | 8 |
| **Lexer** | Stage splitting raw text into citation tokens, particles, and predicates | 8 |
| **Linker (`klaw-resolve`)** | Stage resolving statutory cross-references to absolute `(law, art, para, item, mok)` addresses | 6, 7 |
| **Noun-phrase layer (`klaw-knp`)** | Kiwi morphemes + CYK grammar parsing subject and object noun phrases | 8 |
| **Predicate rule table (`PRED_RULES`)** | Declarative regex table mapping sentence endings to modalities (`OBL`, `PROH`, etc.) | 8 |
| **Reaching definitions** | Dataflow pass tracking which statutory definitions reach each usage site | 8, 18 |
| **Reading** | One distinct minimum-cost grammatical interpretation; klaw preserves all readings | 3, 4, 8 |
| **Reading truncation (`readings_truncated`)** | Marker set when equal-minimum-cost distinct IRs exceed `K = 12` | 8, 15 |
| **Roundtrip** | Text roundtrip (`klaw-xml`) and IR roundtrip (`klaw-norm`) measurements; figures are dated snapshots | 6, 8, 15 |
| **S-attributed SDD** | Syntax-directed definition computing parent meaning solely from child attributes | 8 |
| **SPPF** | Shared Packed Parse Forest storing all Earley parses compactly | 8 |
| **Targeted slice** | `klaw-build slice`: builds a target with its cited same-or-higher-tier documents, parent statutes, and the Constitution | 6, 17 |
