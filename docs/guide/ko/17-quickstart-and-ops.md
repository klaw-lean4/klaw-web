---
id: quickstart-and-ops
order: 17
lang: ko
title: 직접 실행해 보기
summary: Rust와 Lean 4 환경, 모든 원문 유형의 XML 감사가 포함된 전체 빌드·부분 빌드, 검사(check.sh), 견본 실행, 검토 카드와 해설서 PDF 갱신을 안내합니다.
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
  - 빠른 시작
  - 실행 명령
  - check.sh
  - 견본
  - 해설서 갱신
---

# 직접 실행해 보기

이 장은 저장소를 받아 내 컴퓨터에서 직접 돌려 보고 싶은 분을 위한 실행 안내입니다.

## 1. 필요한 도구

| 도구 | 버전 | 용도 |
|---|---|---|
| Rust | `1.100.1` (`cargo`) | 오케스트레이터(`klaw-build`), 파서·검사기·출력기(`klaw-emit`), 관리 도구(`klaw-tools`) |
| Lean 4 | `v4.35.0` | 커널과 생성 정리 검증 (`elan`으로 설치, `lean/lean-toolchain` 참조) |
| Kiwi (선택) | `libkiwi` (`0.25.x`) | 명사구 층 `klaw-knp` 동적 라이브러리 |
| pandoc + XeLaTeX (선택) | pandoc 3.x | 이 해설서 PDF 빌드용 (`klaw-tools guide-build`) |

## 2. 전체 검사 한 번에 돌리기

저장소가 건강한지 확인하는 가장 빠른 방법입니다.

```bash
bash scripts/check.sh
```

검사 단계별 진행 상황과 종료 상태가 출력되며, 마지막 줄이 `CHECK OK`이면 Rust 워크스페이스 빌드·단위 시험, Lean 커널(`lean/`)·시범판(`pilot/`) 빌드와 공리 감사가 통과한 것입니다. 이는 가능한 모든 결함이 없음을 보증하는 뜻은 아닙니다.

## 3. 견본으로 끝에서 끝까지 실행하기

가짜 법령 견본 디렉터리로 파이프라인 전체를 돌려 봅니다.

```bash
klaw-build all --raw tests/samples/sample --out /tmp/kx
cd /tmp/kx/lean && lake build
```

결과 파일은 `/tmp/kx/` 아래에(`summary.json`, `conflicts.jsonl`, `quantity_conflicts.jsonl` 등), 생성된 Lean 프로젝트는 `/tmp/kx/lean/` 아래에 생깁니다.

손으로 쓴 커널과 시범판만 따로 빌드할 수도 있습니다.

```bash
cd lean && lake build          # 커널·일반 정리·약사법 예 + 공리 감사
cd lean && lake env leanchecker --fresh KLawC
cd pilot && lake build         # 헌법·국회법 시범판
```

## 4. 검토 카드와 차이 보고서 도구

```bash
# 발견을 검토 카드 마크다운으로 변환
klaw-tools render-review --build /tmp/kx --out /tmp/kx/REVIEW_CARDS.md

# 두 실행 사이의 발견 차이 보고서
klaw-tools render-review --diff /tmp/old /tmp/kx --out /tmp/diff.md
```

## 5. 실데이터 돌리기

`law.go.kr` Open API로 법령 본문 XML을 내려받은 스냅샷 또는 디렉터리가 있다면 `klaw-build`로 실행합니다.

```bash
# 법률·시행령·시행규칙 단독 실행
klaw-build all --raw /path/to/law/body --out /tmp/out --jobs 4

# 자치법규 (상위 법률을 문맥으로 함께 줌)
klaw-build all --raw /path/to/ordinance/body --context /path/to/law/body --out /tmp/ord --jobs 4

# 큰 코퍼스를 조각으로 나누어 실행 (8조각 중 0번째)
klaw-build all --raw /path/to/body --out /tmp/part0 --part 0/8

# 스냅샷 전체 감사(klaw-audit) + 전 원문 유형 빌드
klaw-build full --snap /path/to/snapshot --out /tmp/full

# 대상 법령과 인용 위계 슬라이스 빌드
klaw-build slice --base /tmp/full/law --target "개인정보 보호법 시행령" --out /tmp/part --dry-run
```

`full`은 발견된 모든 원문 유형의 `body/`·`list/` XML을 `klaw-audit`로 병렬 점검해 유형별 카탈로그 수, XML 유효성, 루트 태그, 본문 가용성, 구조 오류를 `source_audit.json`에 기록합니다. 잘못된 XML은 빌드를 실패시킵니다. 규범 분석은 모든 원문 유형에 적용합니다(#258). 법령·행정규칙·자치법규를 먼저 빌드하고, 나머지 여섯 유형은 법령을 문맥으로 놓고 같은 단계(인용 해석 → 문장 문법 → 충돌 검사 → Lean)를 탑니다(`--no-docs`로 생략). 유형별로 읽는 칸은 6장 11절에 있습니다. `slice`는 대상을 포함해 인용하는 같은 위계·상위 위계 문서와 이름상 부모 법령을 따라가며, `--down`은 대상을 직접 인용하는 문서도 추가합니다. 계획은 `--dry-run`으로 확인할 수 있습니다.

## 6. 이 해설서를 갱신하고 PDF로 만들기

코드를 수정한 뒤 어느 장을 다시 봐야 하는지 확인하고, 색인과 PDF를 다시 만듭니다.

```bash
# origin/develop 이후 바뀐 소스가 설명된 장 찾기
klaw-tools guide-check --affected

# 장의 머리말에서 docs/guide/index.json 과 docs/guide/README.md 차례 다시 만들기
klaw-tools guide-check --write

# 한국어·영어 PDF 다시 만들기 (docs/guide/pdf/)
klaw-tools guide-build

# 형식·ko/en 짝·색인 검사 (신선도는 경고)
klaw-tools guide-check
# 생성된 PDF의 원문 해시 검사
klaw-tools guide-check --check-pdf
```

`--strict`는 신선도 경고까지 실패로 처리할 때만 사용합니다. 각 검사와 기준 커밋 규칙은 `docs/guide/MAINTAINING.md`에 있습니다.
