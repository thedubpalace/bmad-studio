# bmad-studio

Web UI and CLI around the BMAD Method in Veda: pipeline config, agents, and per-project flows.

- Every file write goes through preview → confirm → atomic write → backup, and can be reverted.
- Git: shows status for veda and the `.claude/agents` submodule and can commit files the app wrote. It never pushes.
- Login uses the same credential as app-dashboard, with its own session, CSRF token, rate limit and audit log.

Requirements, design and architecture are managed in Veda (`.veda/projects/bmad-studio/` in the veda repo).

## Run

```powershell
copy .env.example .env   # then fill in VEDA_ROOT, BMAD_STUDIO_SESSION_SECRET, BMAD_STUDIO_CREDENTIALS_ENV_FILE
powershell -NoProfile -ExecutionPolicy Bypass -File start-service.ps1
```

- Listens on `127.0.0.1:5024` only. Health check: `GET http://127.0.0.1:5024/health`.
- `start-service.ps1` builds `web/` once if `web/dist` is missing.
- External access goes through a reverse proxy (`BMAD_STUDIO_TRUSTED_PROXIES`, `BMAD_STUDIO_COOKIE_SECURE`,
  `--no-proxy-headers`, subpath via `X-Forwarded-Prefix`): see [docs/reverse-proxy.md](docs/reverse-proxy.md).
  Use a dedicated host name; a subpath on a host shared with other apps is not supported.

## CLI

Run through `uv` (`python -m`), not the `bmad-studio` executable:

```powershell
uv run --project <path-to-bmad-studio> python -m bmad_studio.cli flow resolve <project> [--json] [--track full|quick]
uv run python -m bmad_studio.cli flow validate [<project>] [--file <path>] [--json]
uv run python -m bmad_studio.cli flow schema --out docs/flow-schema.json
uv run python -m bmad_studio.cli openapi --ts web/src/api/types.ts
uv run python -m bmad_studio.cli serve
```

Flow format: [docs/flow.md](docs/flow.md), schema [docs/flow-schema.json](docs/flow-schema.json).

## Development

```powershell
uv run python -m pytest -q        # backend (tests always use a temporary VEDA_ROOT)
cd web; npm test; npm run build   # frontend (run inside web/)
```

The UI is English (REQ-052). User-facing strings live in `web/src/i18n/en.ts`; `tests/test_language.py` and
`web/src/language.test.ts` fail if Thai appears in product text.
