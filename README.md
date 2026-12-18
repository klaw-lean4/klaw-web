# klaw-web

Web portal (`klaw-portal`), public project site (`site/`), and bilingual user guide (`docs/guide/`) for the Klaw Korean-statute formal verification ecosystem.

## Structure

- `web/` — `klaw-portal` React + TypeScript + Vite + Tailwind CSS web application
- `site/` — Jekyll static site for GitHub Pages
- `docs/guide/` — Bilingual (Korean / English) user guide sources and PDF build metadata
- `docs/portal-quickstart.md` — Local portal quickstart guide
- `scripts/check.sh` — Local & CI verification script

## Quick Start

```bash
cd web
npm ci
npm run dev
```

To build and verify:

```bash
bash scripts/check.sh
```

## Contracts & Related Repositories

- API specification: [`klaw-lean4/klaw-spec`](https://github.com/klaw-lean4/klaw-spec) (`openapi/v1/openapi.yaml`)
- Core compiler & tools: [`klaw-lean4/klaw-lean4`](https://github.com/klaw-lean4/klaw-lean4)

## License

Apache-2.0 — see [LICENSE](LICENSE).
