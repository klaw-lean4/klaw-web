# AGENTS.md — klaw-web

## Repository Purpose

`klaw-web` contains the Klaw web portal (`web/`), GitHub Pages site (`site/`), and bilingual user guide (`docs/guide/`).

## Working Rules

1. **Branching**: Default branch is `develop`. Open PRs against `develop`; `main` is for releases/deployments.
2. **Verification**: Run `bash scripts/check.sh` before committing. Every commit must include `Verified-By: bash scripts/check.sh` when applicable.
3. **API Contract**: Keep `web/src/api/` aligned with `klaw-spec/openapi/v1/openapi.yaml`.
4. **Public Hygiene**: Never commit private IPs, internal hostnames, server paths, or internal service ports.
5. **Security**: Never run self-hosted runners on `pull_request` events.
