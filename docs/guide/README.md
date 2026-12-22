# klaw-lean4 해설서 / The klaw-lean4 Guide

이 디렉터리는 **법, 논리학, Lean을 몰라도 읽을 수 있는 사람용 문서**입니다. 기여자와 검토자를 위한 기술 문서(`docs/RIGOR.md`, `docs/ROADMAP.md`, `AGENTS.md`)와 따로 둡니다. 기술 문서가 "무엇을 어떤 기법으로 하는가"를 짧게 적는다면, 이 해설서는 "그것이 무슨 뜻이고 왜 그렇게 하는가"를 처음부터 풀어 씁니다.

This directory holds **human-oriented documentation for readers with no background in law, logic, or Lean**. It is kept apart from the contributor-facing technical documents. Every chapter exists in Korean (`ko/`) and English (`en/`): Korean (`ko/`) is the **full narrative edition**, while English (`en/`) is a **concise abridged companion edition** covering the same pipeline invariants, theorems, CLI commands, and 1:1 glossary/workflow reference.

- **판본 구성 / Edition Scope**: 한국어판(`ko/`)은 비전공자용 예시·배경까지 풀어 쓴 **전체 상세 해설판**이고, 영어판(`en/`)은 같은 장 번호와 기술 사실·명령·정리를 압축해 대응시킨 **핵심 요약(축약) 대조판**입니다(16장 협업 규칙·90장 용어집·91장 FAQ는 1:1 대칭판). 장별 언어 갱신일·기준 커밋·절(`##`) 수는 아래 **언어별 갱신일·분량 대조표**에서 투명하게 분리해 표시합니다.

## 읽는 법 / How to read

- **PDF로 읽기 / Read as PDF**: CI 워크플로(`guide-pdf`)가 `klaw-guide-ko.pdf`·`klaw-guide-en.pdf`를 GitHub Actions 산출물로 빌드합니다. 로컬에서 직접 만들려면 `klaw-tools guide-build`를 실행합니다(`docs/guide/pdf/`는 `.gitignore` 대상). 허브(`klaw-lean4`) 저장소에는 해설서 PDF를 빌드하는 CI 워크플로가 없어 그쪽에서는 `cargo run --locked --bin klaw-tools -- guide-build`로 만들며, 두 저장소의 해설서 사본 정합은 #1000에서 추적합니다.
- **GitHub에서 읽기 / Read on GitHub**: 아래 차례의 링크를 누릅니다. / Follow the links in the table below.
- 처음이라면 1~6장을 순서대로 읽고, 나머지는 궁금한 장만 골라 읽어도 됩니다. 모르는 낱말은 [용어집](ko/90-glossary.md)에 있습니다.
- New readers: chapters 1–6 in order, then pick what interests you. Unknown terms are in the [glossary](en/90-glossary.md).

## 차례 / Contents

<!-- guide-toc:start -->
| # | 장 (한국어) | Chapter (English) | 갱신 / Updated |
|---|---|---|---|
| 00 | [읽기 전에](ko/00-preface.md) | [Before You Read](en/00-preface.md) | 2026-12-20 |
| 01 | [한눈에 보는 klaw](ko/01-overview.md) | [klaw at a Glance](en/01-overview.md) | 2026-12-20 |
| 02 | [법령의 기초](ko/02-law-basics.md) | [Statutory Basics](en/02-law-basics.md) | 2026-12-20 |
| 03 | [논리와 수학의 기초](ko/03-logic-basics.md) | [Logic and Math Basics](en/03-logic-basics.md) | 2026-12-20 |
| 04 | [법 해석 원칙을 수학으로 옮기기](ko/04-legal-reasoning.md) | [Translating Legal Principles into Math](en/04-legal-reasoning.md) | 2026-12-20 |
| 05 | [Lean과 증명 검사기](ko/05-lean-basics.md) | [Lean and the Proof Checker](en/05-lean-basics.md) | 2026-12-20 |
| 06 | [파이프라인 한 바퀴](ko/06-pipeline.md) | [A Tour of the Pipeline](en/06-pipeline.md) | 2026-12-20 |
| 07 | [구조 검사](ko/07-structure-checks.md) | [Structural Checks](en/07-structure-checks.md) | 2026-12-20 |
| 08 | [문장을 읽는 법](ko/08-sentence-layer.md) | [How Sentences Are Read](en/08-sentence-layer.md) | 2026-12-20 |
| 09 | [규범 충돌 검사와 해소](ko/09-norm-checks.md) | [Normative Conflict Checks &amp; Resolution](en/09-norm-checks.md) | 2026-12-20 |
| 10 | [수치 검사](ko/10-numeric-checks.md) | [Numeric Checks](en/10-numeric-checks.md) | 2026-12-20 |
| 11 | [Lean 커널 정리 해설](ko/11-lean-kernel.md) | [Inside the Lean Kernel](en/11-lean-kernel.md) | 2026-12-20 |
| 12 | [생성되는 Lean 코드 읽는 법](ko/12-generated-lean.md) | [Reading Generated Lean Code](en/12-generated-lean.md) | 2026-12-20 |
| 13 | [등급과 출력 파일 읽는 법](ko/13-grades-and-outputs.md) | [Grades and Output Files](en/13-grades-and-outputs.md) | 2026-12-20 |
| 14 | [헌법·국회법 정족수 시범판](ko/14-pilot-constitution.md) | [Constitution &amp; National Assembly Pilot](en/14-pilot-constitution.md) | 2026-12-20 |
| 15 | [신뢰 경계와 한계](ko/15-trust-and-limits.md) | [Trust Boundaries and Limitations](en/15-trust-and-limits.md) | 2026-12-20 |
| 16 | [기여와 협업 규칙](ko/16-contributing-and-workflow.md) | [Contributing and Workflow](en/16-contributing-and-workflow.md) | 2026-12-20 |
| 17 | [직접 실행해 보기](ko/17-quickstart-and-ops.md) | [Running It Yourself](en/17-quickstart-and-ops.md) | 2026-12-20 |
| 18 | [컴파일러 분석 기법 해설](ko/18-compiler-techniques.md) | [Compiler Analysis Techniques](en/18-compiler-techniques.md) | 2026-12-20 |
| 90 | [용어집](ko/90-glossary.md) | [Glossary](en/90-glossary.md) | 2026-12-20 |
| 91 | [자주 묻는 질문](ko/91-faq.md) | [Frequently Asked Questions](en/91-faq.md) | 2026-12-20 |
<!-- guide-toc:end -->

### 언어별 갱신일·분량 대조 / Per-Language Update & Scope Status

`klaw-tools guide-check` 호환 주 차례에 더해, 한국어판(`ko/`)과 영어 축약 대조판(`en/`)의 갱신일·기준 커밋·`##` 절 수를 언어별로 분리해 기록합니다(`python3 scripts/check_guide.py`가 머리말·본문과 자동 대조).

<!-- guide-lang-status:start -->
| # | 장 ID | 한국어 갱신 (`basis_commit`) | English Updated (`basis_commit`) | 절 수 (`##` ko / en) | 절 수 대조 (en/ko) |
|---|---|---|---|---|---|
| 00 | `preface` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 6 / 6 | 절 수 동일 (6/6절) |
| 01 | `overview` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 10 / 10 | 절 수 동일 (10/10절) |
| 02 | `law-basics` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 9 / 7 | 핵심 요약 (7/9절) |
| 03 | `logic-basics` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 14 / 10 | 핵심 요약 (10/14절) |
| 04 | `legal-reasoning` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 12 / 11 | 핵심 요약 (11/12절) |
| 05 | `lean-basics` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 10 / 7 | 핵심 요약 (7/10절) |
| 06 | `pipeline` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 14 / 4 | 핵심 요약 (4/14절) |
| 07 | `structure-checks` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 11 / 4 | 핵심 요약 (4/11절) |
| 08 | `sentence-layer` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 14 / 5 | 핵심 요약 (5/14절) |
| 09 | `norm-checks` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 13 / 3 | 핵심 요약 (3/13절) |
| 10 | `numeric-checks` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 10 / 7 | 핵심 요약 (7/10절) |
| 11 | `lean-kernel` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 26 / 4 | 핵심 요약 (4/26절) |
| 12 | `generated-lean` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 7 / 4 | 핵심 요약 (4/7절) |
| 13 | `grades-and-outputs` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 5 / 3 | 핵심 요약 (3/5절) |
| 14 | `pilot-constitution` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 5 / 3 | 핵심 요약 (3/5절) |
| 15 | `trust-and-limits` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 9 / 4 | 핵심 요약 (4/9절) |
| 16 | `contributing-and-workflow` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 7 / 4 | 핵심 요약 (4/7절) |
| 17 | `quickstart-and-ops` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 6 / 6 | 절 수 동일 (6/6절) |
| 18 | `compiler-techniques` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 7 / 2 | 핵심 요약 (2/7절) |
| 90 | `glossary` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 4 / 4 | 절 수 동일 (4/4절) |
| 91 | `faq` | 2026-12-20 (`d2866da6823b`) | 2026-12-20 (`d2866da6823b`) | 10 / 9 | 핵심 요약 (9/10절) |
<!-- guide-lang-status:end -->

## 디렉터리 구성 / Layout

| 경로 | 내용 |
|---|---|
| `ko/`, `en/` | 장(章) 원본 마크다운. 같은 번호·이름의 파일이 짝입니다 |
| `index.json` | 에이전트용 색인. 장마다 제목·요약·갱신일·기준 커밋·설명하는 소스를 담고, `source_to_chapters`로 "이 파일을 바꾸면 어느 장을 고쳐야 하나"를 바로 찾습니다. **손으로 고치지 않습니다** |
| `CHANGELOG.md` | 문서 갱신 기록. PDF 부록으로도 들어갑니다 |
| `MAINTAINING.md` | 문서를 고치고 갱신하는 절차 (사람과 에이전트 공통) |
| `pdf/` | 로컬 빌드 시 PDF가 생성되는 위치(`.gitignore` 대상) |
| `tools/` | PDF 조판 설정 (`header.tex`, `codeblock.lua`) |

## 갱신 / Keeping it current

문서는 코드와 함께 바뀌어야 합니다. 절차는 [MAINTAINING.md](MAINTAINING.md)에 있고, 요점은 다음과 같습니다.

```bash
python3 scripts/check_guide.py      # 표 열·제목 단계/중복 앵커·퇴역 경로·언어별 상태표·기호표 기계 검증
klaw-tools guide-check --affected   # 내 변경 때문에 다시 봐야 할 장
klaw-tools guide-check --write      # 머리말에서 index.json·차례 다시 만들기
klaw-tools guide-check --strict     # 형식·색인·신선도 검사
klaw-tools guide-build              # 로컬에서 PDF 직접 만들기 (선택, CI가 자동 빌드)
# 허브(klaw-lean4)에서는 cargo run --locked --bin klaw-tools -- <명령> 형태를 씁니다
```

In short: when you change a source file listed in a chapter's front matter, update that chapter (both languages), bump `updated` and `basis_commit`, add a line to `CHANGELOG.md`, then regenerate the index and PDFs. A guide copy also lives in the `klaw-web` repository; keeping the two copies in sync is tracked in #1000.
