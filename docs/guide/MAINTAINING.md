# 해설서 유지 절차 / Maintaining the Guide

이 문서는 사람과 AI 에이전트가 함께 따르는 해설서 갱신 절차입니다. 저장소 전체 규칙은 [AGENTS.md](../../AGENTS.md)를 따릅니다(브랜치 `dev/docs-…`, 이슈 먼저, PR은 `develop`으로).

## 1. 장(章) 파일의 머리말

장 파일은 모두 다음 머리말로 시작합니다. 머리말이 이 장에 대한 **하나뿐인 원본 정보**이고, `index.json`과 `README.md` 차례는 여기서 만들어집니다. `klaw-tools guide-check`와 `scripts/check_guide.py`가 동일한 줄 단위 YAML 부분집합을 쓰므로, 주석은 값 옆 인라인(`key: val # 주석`)이 아니라 단독 `# …` 줄로만 적고(값 안의 `#audit_axioms`처럼 공백 뒤에 붙은 `#단어` 토큰은 주석이 아니라 본문으로 허용합니다) 시작·종료 구분선은 공백 없는 `---` 줄을 씁니다.

```yaml
---
# 파일 이름의 번호 뒤 부분과 같아야 함 (06-pipeline.md → pipeline)
id: pipeline
# 파일 이름의 번호와 같아야 함
order: 6
# ko 또는 en (디렉터리와 같아야 함)
lang: ko
title: 파이프라인 한 바퀴
summary: 한 줄 요약 (색인과 차례에 쓰임)
# 내용을 마지막으로 원문·코드와 대조한 날 (엄격한 YYYY-MM-DD 형식)
updated: 2026-12-19
# 그때 대조한 코드의 커밋 (7~40자리 소문자 16진수 해시)
basis_commit: d2866da6823b
# 이 장이 설명하는 소스 파일·디렉터리 (저장소 루트 기준 정규화 상대 경로)
sources:
  - crates/klaw-build/src/main.rs
keywords:
  - 파이프라인
---
```

- `updated`와 `basis_commit`은 **문장을 고친 날**이 아니라 **내용을 코드와 대조한 시점**입니다. 오탈자만 고쳤다면 바꾸지 않아도 됩니다.
- `basis_commit`은 반드시 `develop`에 있는 커밋(`git merge-base HEAD origin/develop` 또는 `origin/develop`)을 적습니다. 작업 브랜치의 커밋을 적으면 squash 머지 뒤 `develop`의 조상이 아니게 됩니다.
- `sources`는 ko·en 짝이 같아야 합니다. 장이 새 파일을 설명하게 되면 두 언어 모두에 넣습니다.
- `sources`는 저장소 루트 기준으로 정규화된 상대 경로입니다. `./x`, `x//y`, `../x`, 절대 경로, 끝의 `/`, 같은 경로의 중복은 검사기가 거부합니다.
- `updated`는 하이픈이 포함된 `YYYY-MM-DD` 실제 달력 날짜여야 하고(`20261219` 같은 축약형 불가), `basis_commit`은 7~40자리 소문자 16진수 커밋 해시여야 합니다. `HEAD`나 브랜치·태그 이름은 쓸 수 없습니다.
- `title`과 `summary`는 비어 있지 않은 값이어야 합니다. 머리말에 같은 칸을 두 번 쓰거나, 목록 칸이 아닌 칸 뒤에 `  - …` 항목을 쓰면 오류입니다.
- 본문은 코드 블록 밖에서 `# 제목` 하나로 시작하고, 그 제목은 머리말 `title`과 같아야 합니다(코드 블록 안의 `# 주석`은 제목이 아닙니다).
- 장 `id`와 `order`는 언어 안에서 유일해야 하고, 한 언어에 장이 하나도 없거나 필수 부록(`90-glossary.md`)이 빠지면 실패합니다.

## 2. 코드를 바꾼 사람이 할 일

1. `klaw-tools guide-check --affected` 를 돌립니다(커밋하지 않은 수정·스테이징·추적하지 않는 새 파일도 봅니다). `origin/develop` 이후 바뀐 파일이 어느 장의 `sources`에 있는지 알려 줍니다. (기준을 바꾸려면 `--affected main`처럼 씁니다.)
2. 알려 준 장을 ko·en 모두 다시 읽고, 코드와 다른 곳을 고칩니다. 한국어판(`ko/`)은 상세 해설판, 영어판(`en/`)은 핵심 요약(축약) 대조판이므로 절 수 구성 차이는 `README.md`의 언어별 상태표에 측정값 그대로 드러내되, 두 언어의 `updated`·`basis_commit`·명령·수치는 함께 맞춥니다. 고칠 것이 없으면 그대로 두어도 되지만, 대조했다는 뜻으로 `updated`·`basis_commit`을 올립니다.
3. `CHANGELOG.md` 맨 위 날짜 아래에 한 줄을 남깁니다: `- [장 id] 무엇을 왜 고쳤는지 (#이슈)`.
4. `python3 scripts/check_guide.py --write` 및 `klaw-tools guide-check --write` 로 색인, 주 차례, 언어별 갱신일·절 수 대조표를 다시 만듭니다.
5. `python3 scripts/check_guide.py` 와 `klaw-tools guide-check` 가 통과하는지 확인합니다(기계 하한: 장 21쌍 이상, 용어집 4절·73항 이상 — 아래로 줄이면 공허 통과로 실패합니다. 자가시험은 건너뛸 수 있는 플래그가 없고 `--write`로도 생략되지 않으며(`--write`는 자가시험 실패 시 색인·차례를 고치지 않고 실패합니다). `codeblock.lua`의 `SYM_SINGLE`/`SYM_RANGES` 항목과 `header.tex`의 기호 라우팅 데이터 줄은 짝을 맞춰 수정할 수 있지만, 그 밖의 코드·주석 한 글자라도 바뀌면 구조 SHA-256(`LUA_STRUCTURE_SHA256`/`TEX_STRUCTURE_SHA256`)이 달라져 실패하므로 리뷰 후 핀을 함께 갱신합니다. `basis_commit` 조상 검사는 shallow 클론이나 `.git` 없는 디렉터리에서 건너뛰지 않고 실패합니다(`fetch-depth: 0` 필요). 워크플로의 `runs-on`은 `ubuntu-24.04`처럼 정확한 러너 이미지를, `node-version`은 정확한 `x.y.z`를, `apt`/`apt-get`/`aptitude`/`nala install` 패키지는 `pkg=version`으로 고정해야 하며(`-latest`·메이저만 표기·버전 없는 apt 계열 설치 및 `apt upgrade`, 버전 고정이 불가능한 `pip`/`pip3`/`conda`/`snap`/`flatpak`/`brew`/`dpkg -i`/`apk`/`dnf`/`pacman` 설치와 `@sha256:<64-hex>` 없는 `docker`/`podman`/`nerdctl run|pull|create` 및 `docker build`는 실패합니다; 옵션이 `install` 앞에 오거나 `runs-on`이 flow 매핑·인용 키·들여쓰기 없는 블록 시퀀스여도 같은 규칙을 적용합니다). CI는 가이드 검사 도구(`check_guide`/`guide-check`/`klaw-tools`)에 `--write`·`--skip-self-test`를 넘기지 않으며(`echo --write` 등 무관한 출력은 허용), 인용 밖 백틱 명령 치환·단일 패스 POSIX 셸 백슬래시 이스케이프(`pn\pm` 및 YAML 큰따옴표 `"pn\\pm"` 차단, 셸 이중 백슬래시 리터럴 `pn\\pm`·작은따옴표 리터럴 백틱 `'`hi`'`·스텝 표시용 `name:` 필드는 오탐 없이 허용)·인라인 인터프리터로 명령 게이트를 우회하거나 로컬 composite/docker action의 `run:`·`runs:`에서 버전 미고정 패키지 설치·`image:` 누락(`container: {}`, `container: {options: ...}`, `runs: {using: docker}` 포함)·미고정 컨테이너 이미지(로컬 `Dockerfile` 포함 전건 `@sha256:<64-hex>` 필수)·`shell: bash` 외의 `shell:` 지정을 쓰면 실패합니다. 인터프리터는 허용된 `python3 scripts/check_guide.py [--test-pdf] [--check-pdf]` 명령 줄 외에는 호출 형태와 무관하게 거부하며(`sudo -E`/`env -i`/`command`/`timeout`/`setsid` 같은 래퍼, `x86_64-linux-gnu-python3`·`pythonw`·`node.exe` 같은 접두·접미·확장자 변형, flow 스텝 `- {run: ...}`, `bash -lc`/`sh -c`/`dash -c`/`ash -c`/`mksh -c`/`pwsh` 및 파이프·표준입력·`-exec`·`source`/`.`·`script -c` 서브셸 실행, `awk`/`luajit`/`deno`/`bun`/`R`/`R4.3`/`Rscript`/`julia`/`tclsh`/`groovy`/`groovysh`/`jbang`/`jshell`/`java`/`cmake -P`/`go run`/`zig run`/`crystal run`/`nim r`/`swift`/`guile`/`racket`/`gosh`/`janet`/`hy`/`ghci`/`runghc`/`ocaml`/`bb`/`matlab -batch`/`nu`/`xonsh` 포함, `yarn global add`·`pnpm i -g` 같은 전역 설치, `yarn@stable` 같은 이동 태그 `corepack prepare`/`use`/`install`/`pack`(다중 스펙 전건 검사)·`corepack up`, `yarn set version stable`·`yarn plugin import`, `pnpm env use lts`·`pnpm self-update`, 플래그 선행 형태(`npm -g install`, `pnpm --dir web add`)와 `npm`/`yarn`/`pnpm create`·`update`·`upgrade`도 거부하며 정확한 `x.y.z` 고정 `corepack prepare`/`install`/`pack`·`yarn set version 4.5.0`·`pnpm env use --global 22.11.0`와 lockfile 설치(`npm ci` 패키지 인자 없음, `pnpm install --frozen-lockfile`, `yarn install --immutable`)만 허용하는 서브커맨드 allowlist로 검사하며(`pnpm i some-pkg`·무옵션 `pnpm`/`yarn install`·`npm isntall` 별칭·알 수 없는 값 옵션·플래그 선행 `corepack`/`pnpm env --global use` 거부, `docker image pull`도 다이제스트 필수, `rustup component/target add`·`rustup self update`·플래그 선행 rustup 거부, `cargo`는 `--rev` SHA 고정 `install --locked`만 허용하고 `cargo +stable`·`cargo run`/`script` 거부, `npx --call`·값 옵션 뒤 미고정 패키지 거부, git 서브커맨드는 읽기 전용 allowlist만 허용(`difftool`/`bisect run`/`fetch-pack` 거부), `cargo install --config`/`--index`/`--registry` 거부, `docker builder build`·다중 이미지 `pull` 전건 다이제스트 검사, rustup 추가 채널 거부, 인용 안 `;`·`|`·`<<EOF`·`[[`는 리터럴로 마스킹, `/usr/bin/docker`·`/usr/bin/npm` 같은 경로형 허용 도구도 같은 세부 게이트 적용, `sort --compress-program`·git pager 옵션 거부), `run:` 각 셸 세그먼트의 선두 명령은 검토된 allowlist(`echo`·`printf`·`mkdir`·`cp`·`mv`·`rm`·`ls`·`cat`·`test`·`sha256sum`·`git`·`cargo`·`rustup`·`klaw-gov`·`klaw-tools`·`python3`·`npm`·`npx`·`yarn`·`pnpm`·`corepack`·`apt` 계열·`docker`/`podman`/`nerdctl` 등)만 허용해 열거되지 않은 인터프리터·러너·도구(`chezscheme`·`petite`·`sml`·`ocamlrun`·`fsharpi`·`agda`·`dart run`·`emacs --script`·`nvim -l`·`quickjs`·`ecl`·`gforth`·`rdmd`·`odin run`·`v run` 포함)도 래퍼·파이프·flow/block 형태와 무관하게 거부하며, 새 워크플로 도구는 게이트 allowlist 검토·갱신이 필요), `apt-get install -- pkg`의 `--` 뒤 패키지와 묶인 단축 옵션(`-yt noble`), 다중행 스칼라(콜론 없는 단일 토큰 이미지·러너 포함)·여러 줄 flow 매핑의 `container:`/`image:`/`runs-on:`도 같은 규칙으로 검사합니다. `header.tex`의 `\XeTeXcharclass`는 16진 따옴표 형태(`"2B50`)만 라우팅 데이터로 인정하고, `codeblock.lua`의 `SYM_SINGLE`/`SYM_RANGES` 표 안 일반 주석과 등호 단계 장괄호 주석(`--[=[ ... ]=]`)/문자열(`[=[ ... ]=]`)은 항목으로 세지 않습니다. 기본 실행과 CI는 표 열 수·제목 단계/중복 앵커·퇴역 경로·용어집 행 대칭·`codeblock.lua`/`header.tex` 기호 범위 1:1 동치·색인 일치와 내장 음성·양성 대조 자가시험을 실패 게이트로 검사합니다; PDF 빌드 뒤 CI(`guide-pdf.yml`)는 `python3 scripts/check_guide.py --test-pdf`와 `klaw-tools guide-check --root /tmp/guide-workspace --check-pdf`(`python3 scripts/check_guide.py --check-pdf`도 동일 해시·매니페스트 규칙 지원)로 누락 글자(`Missing character`, `\tracinglostchars=3`)와 해시 일치까지 확인합니다). PDF는 저장소에 커밋하지 않고(`.gitignore`), `.github/workflows/guide-pdf.yml`이 고정된 커밋 해시(SHA) 입력 위에서 `docs/guide/**` 변경 PR·머지 시 자동으로 빌드해 Actions 산출물로 올립니다. 로컬에서 직접 확인하려면 `klaw-tools guide-build`를 돌리고, 만든 뒤에는 `--check-pdf`로 원문 해시 일치를 확인합니다. 신선도 경고까지 로컬에서 실패로 보려면 `--strict`를 씁니다. 허브(`klaw-lean4`) 저장소에는 해설서 PDF를 자동 빌드하는 CI 워크플로가 없고 그쪽 명령은 `cargo run --locked --bin klaw-tools -- guide-check` 형태이며, 두 저장소의 해설서 사본이 갈라질 수 있어 정합은 #1000에서 추적합니다.

## 3. 새 장을 더할 때

1. `ko/NN-이름.md`와 `en/NN-이름.md`를 같은 번호·이름으로 만듭니다. 번호는 읽는 순서입니다. 부록은 90번대를 씁니다.
2. 머리말을 채우고, 본문은 `# 제목` 하나로 시작합니다(장 안의 다른 제목은 `##` 이하).
3. `--write` 로 색인을 만들고 `guide_check`가 `ok`인지 봅니다.

## 4. 쓰는 원칙

해설서도 저장소의 원칙을 따릅니다.

- **사실만 적습니다.** 법이 옳은지, 입법 의도가 무엇인지 쓰지 않습니다. 예시는 "도구가 무엇을 확인했는가"로 씁니다.
- **공식 자료만 인용합니다.** 법령 원문, 판례, 헌재결정례, 법령해석례. 학설과 논문은 쓰지 않습니다. 컴파일러·논리학 교과서는 기법 설명에만 씁니다.
- **등급을 부풀리지 않습니다.** "오류", "모순" 같은 말은 Lean 정리로 확인된 것에만 씁니다.
- **처음 보는 독자를 기준으로 씁니다.** 전문 용어는 처음 나올 때 풀어 쓰고 [용어집](ko/90-glossary.md)에 넣습니다. 수식보다 예를 먼저 듭니다.
- **수치는 출처를 붙입니다.** README·RIGOR·ROADMAP의 어느 스냅샷 수치인지 적습니다. 스냅샷이 바뀌면 수치를 고치거나 "(2026-12-09 스냅샷)"처럼 시점을 남깁니다.
- PDF로도 읽히므로 GitHub 전용 문법(`> [!NOTE]`, `<details>`, mermaid)은 쓰지 않습니다. 그림은 코드 블록 안의 글자 그림이나 표로 그립니다. `$` 기호로 수식을 쓰지 않습니다.

## 5. PDF 만들기

- 필요: pandoc 3.x, XeLaTeX(TeX Live, MiKTeX 또는 TinyTeX). 추가 LaTeX 패키지 없이 기본 묶음에 있는 `fontspec`, `fancyvrb`, `xcolor`, `etoolbox`만 씁니다. `xelatex`이 PATH에 없으면 빌드 스크립트가 흔한 TinyTeX 위치를 찾아 봅니다.
- 글꼴 기본값: Windows는 맑은 고딕(본문)·Consolas(코드)·굴림체(코드 속 한글)·Segoe UI Symbol(기호), macOS는 Apple SD 산돌고딕 Neo·Menlo, Linux는 Noto Sans CJK KR·DejaVu Sans Mono·Noto Sans Mono CJK KR. 바꾸려면 `--main-font`, `--mono-font`, `--hanmono-font`, `--sym-font` 또는 같은 뜻의 환경변수(`GUIDE_MAIN_FONT` 등)를 씁니다. 명령줄 인자가 환경변수보다 먼저이며, 글꼴을 쓰지 않는 `--md-only` 는 글꼴 환경변수를 검사하지 않습니다(#903).
- 한국어 판은 어절(띄어쓰기) 단위로만 줄을 나눕니다. 코드 블록의 긴 줄은 92칸(한글 2칸)에서 접힙니다.
- `pdf/manifest.json`에는 원문 해시가 남습니다. 원문을 고치고 PDF를 다시 만들지 않으면 `guide_check`가 경고합니다.

## 6. 에이전트를 위한 요약

- 색인: `docs/guide/index.json` → `source_to_chapters["crates/klaw-build/src/main.rs"]` 처럼 찾습니다.
- 교차 저장소 `index.json` 호환 예외 기록: `docs/guide/index.json` 상단의 `how_to_use[2]`와 `pdf_build_cmd` 두 문자열은 상위 `klaw-lean4` 저장소 `crates/klaw-tools/src/guide_check.rs`(`build_index`)가 바이트 단위로 대조하는 고정 출력입니다. 상위 `klaw-tools` 생성기가 갱신되기 전까지는 이 두 필드만 `scripts/check_guide.py`에 명시적 예외(`UPSTREAM_KLAW_TOOLS_LOCKED_INDEX_FIELDS`)로 기록하고, `index.json`의 나머지 모든 필드(`chapters`, `source_to_chapters` 등)는 퇴역 경로 검사를 엄격히 적용합니다.
- 검사: `python3 scripts/check_guide.py` 및 `klaw-tools guide-check`(허브에서는 `cargo run --locked --bin klaw-tools -- guide-check`) (실패 = 형식·짝·색인·차례·표 열·중복 제목 앵커·퇴역 경로·기호표 불일치·자가시험 실패, 경고 = 신선도·PDF).
- 해설서 갱신은 실행 파이프라인과 무관합니다. 해설서를 이유로 코드나 Lean을 바꾸지 않습니다.
- 해설서 문장은 LLM이 초안을 써도 되지만, 수치·파일 경로·정리 이름은 반드시 저장소에서 다시 확인합니다.

## English summary

- Every chapter starts with the line-based YAML front matter subset above (full-line `#` comments only, strict `YYYY-MM-DD` `updated`, 7..40 lowercase hex `basis_commit`); it is the single source of truth for `index.json` and the table of contents.
- After changing code, run `klaw-tools guide-check --affected` (it also sees uncommitted, staged, and untracked files), update the listed chapters in **both** languages, bump `updated`/`basis_commit`, add a line to `CHANGELOG.md`, run `python3 scripts/check_guide.py --write` (or `klaw-tools guide-check --write`), verify `python3 scripts/check_guide.py`, and rebuild PDFs with `klaw-tools guide-build` if you can. CI itself must never pass `--write` to guide-checking tools or `--skip-self-test`; workflow pinning also rejects unquoted backtick/single-pass POSIX backslash-escape/inline-interpreter obfuscation (only `python3 scripts/check_guide.py [--test-pdf] [--check-pdf]` is allowlisted, regardless of wrappers, target-triplet/suffix/extension variants like `x86_64-linux-gnu-python3`/`pythonw`/`node.exe`, flow-step `run:` entries, non-`bash` `shell:` keys, `bash -lc`/`sh -c`/`dash -c`/`ash -c`/`mksh -c`/`pwsh`, pipe/stdin/`-exec`/`source`/`.`/`setsid`/`script` subshell invocations, or extra interpreters/runners such as `awk`/`luajit`/`deno`/`bun`/`R`/`R4.3`/`Rscript`/`julia`/`tclsh`/`groovy`/`groovysh`/`jbang`/`jshell`/`java`/`cmake -P`/`go run`/`zig run`/`crystal run`/`nim r`/`swift`/`guile`/`racket`/`gosh`/`janet`/`hy`/`ghci`/`runghc`/`ocaml`/`bb`/`matlab -batch`/`nu`/`xonsh`, global installs such as `yarn global add`/`pnpm i -g`, moving-tag `corepack prepare`/`use`/`install`/`pack` such as `yarn@stable` (every spec token checked) and `corepack up`, `yarn set version stable`/`yarn plugin import`, `pnpm env use lts`/`pnpm self-update`, flag-leading forms (`npm -g install`, `pnpm --dir web add`) and `npm`/`yarn`/`pnpm create`/`update`/`upgrade`, while allowing exact `x.y.z`-pinned `corepack prepare`/`install`/`pack`, `yarn set version 4.5.0`, `pnpm env use --global 22.11.0` and lockfile installs (`npm ci` without package arguments, `pnpm install --frozen-lockfile`, `yarn install --immutable`) under a subcommand allowlist (rejecting `pnpm i some-pkg`, bare `pnpm`/`yarn install`, npm aliases such as `npm isntall`, unknown value options, and flag-leading `corepack`/`pnpm env --global use`; `docker image pull` also requires a digest, `rustup component/target add`/`rustup self update`/flag-leading rustup are rejected, `cargo` may only run `--rev` SHA-pinned `install --locked` so `cargo +stable` and `cargo run`/`script` are rejected, `npx --call` and unpinned packages after npx value options are rejected, git subcommands are a read-only allowlist (`difftool`/`bisect run`/`fetch-pack` rejected), `cargo install --config`/`--index`/`--registry` are rejected, `docker builder build` is rejected and every `pull` image must be digest-pinned, extra rustup channels are rejected, quoted `;`/`|`/`<<EOF`/`[[` are masked as literals, path-qualified allowed tools such as `/usr/bin/docker`/`/usr/bin/npm` pass the same detail gates, and `sort --compress-program`/git pager options are rejected), and the lead command of every `run:` shell segment must be in the reviewed allowlist (`echo`/`printf`/`mkdir`/`cp`/`mv`/`rm`/`ls`/`cat`/`test`/`sha256sum`/`git`/`cargo`/`rustup`/`klaw-gov`/`klaw-tools`/`python3`/`npm`/`npx`/`yarn`/`pnpm`/`corepack`/apt family/`docker`/`podman`/`nerdctl`, etc.), so unlisted interpreters/runners/tools (including `chezscheme`/`petite`/`sml`/`ocamlrun`/`fsharpi`/`agda`/`dart run`/`emacs --script`/`nvim -l`/`quickjs`/`ecl`/`gforth`/`rdmd`/`odin run`/`v run`) are rejected regardless of wrapper/pipe/flow/block form and a new workflow tool requires a reviewed gate allowlist update and keeping literal single-quoted backticks, double-backslash shell literals `pn\\pm`, step `name:` labels, and `echo --write` free of false positives), unpinned package/container installs (`apt`/`apt-get`/`aptitude`/`nala` require `pkg=version`; `apt upgrade`, `pip`/`pip3`/`conda`/`snap`/`flatpak`/`brew`/`dpkg -i`/`apk`/`dnf`/`pacman`, `docker build`, and non-`@sha256:<64-hex>` `docker`/`podman`/`nerdctl` runs are rejected), and `image:`-missing or unpinned `container:`/`runs:` forms (`container: {}`, `container: {options: ...}`, `runs: {using: docker}`, local `Dockerfile`, multi-line scalar, and flow mappings), while `\XeTeXcharclass` requires the hex-quoted form and Lua table comments/level-k long-bracket comments and strings (`--[=[ ... ]=]`, `[=[ ... ]=]`) are not counted as entries. The hub (`klaw-lean4`) has no CI workflow that builds guide PDFs (its command form is `cargo run --locked --bin klaw-tools -- guide-check`), and the two guide copies can diverge; consistency is tracked in #1000.
- Follow the repository rules: factual, value-neutral statements only; official legal sources only; do not inflate grades.
- Avoid GitHub-only markdown (alerts, `<details>`, mermaid) and `$` math, since the same sources are typeset to PDF.
