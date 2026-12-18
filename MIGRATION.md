# Migration Record

- **Source**: Imported from `klaw-lean4/klaw-lean4@607125d8552e86190ad545dce7369da3eb3c2ee7`
- **Target**: `klaw-lean4/klaw-web`
- **Rust Toolchain Pin**: `1.100.1` (used for `klaw-gov` / `klaw-tools` in CI)

## Imported Paths

- `web/` (`klaw-portal` React + Vite + Playwright app)
- `site/` (Jekyll GitHub Pages site)
- `docs/guide/` (bilingual user guide)
- `docs/portal-quickstart.md`
- `LICENSE`

## Split Adjustments

- Added `scripts/check.sh`, `README.md`, `SPEC.md`, `MIGRATION.md`, `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `CONTRIBUTING.md`, and `.gitignore`.
- Added `.github/CODEOWNERS`, `PULL_REQUEST_TEMPLATE.md`, and `ISSUE_TEMPLATE/*`.
- Added `.github/workflows/ci.yml` (`check` + `governance`), `deploy.yml` (artifact build + self-hosted production deploy on `main`), `pages.yml`, and `guide-pdf.yml`.
- Sanitized default local dev port references in `web/` and `docs/portal-quickstart.md` to `8080` so no internal port numbers appear in the public repository.
