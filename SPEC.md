# klaw-web Specification

## Scope

`klaw-web` owns the user-facing web surfaces of the Klaw ecosystem:

1. **Portal (`web/`)**: Single-page React/TypeScript application (`klaw-portal`) for browsing statutes, verification results, and worker status.
2. **Project Site (`site/`)**: Jekyll static documentation and landing site published via GitHub Pages.
3. **User Guide (`docs/guide/`)**: Bilingual (Korean / English) guide sources built into PDFs via `klaw-tools`.

## External Contracts

- **Consumes**: `klaw-spec/openapi/v1/openapi.yaml` (REST API schema for `klaw-serve` endpoints consumed by `web/src/api/client.ts`).
- **Build Tools**: `klaw-tools` from `klaw-lean4/klaw-lean4@v0.1.0` for guide validation/PDF generation and site data generation.
- **Governance**: `klaw-gov` from `klaw-lean4/klaw-spec@v2.0.0` (`279ada60fc04653824f82a2191eab00d3f2f5e2d`).

## Verification

- `bash scripts/check.sh` must pass (`npm ci && npm run build`, plus Playwright viewport tests when Chromium is available or on CI) and print `CHECK OK`.
- No internal hostnames, private IP addresses, or server filesystem paths may appear in the repository.
