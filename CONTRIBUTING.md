# Contributing

## Development setup

Requirements: Python 3.11+, Node 22+, npm, and (for the full stack) Docker with
the Compose plugin.

```bash
git clone <your-fork> Telvyn-Hybrid-AI
cd Telvyn-Hybrid-AI
cp .env.example .env
python3 infra/scripts/generate_secrets.py
```

### API

```bash
make api-install
make test-api
make lint-api
```

Run the API locally (it defaults to SQLite only if you set `DATABASE_URL`; the
example points at Postgres):

```bash
cd apps/api
../../.venv/bin/uvicorn app.main:app --reload
```

API docs: `http://localhost:8000/api/docs`.

### Web

```bash
make web-install
make web-dev
```

The dev server rewrites `/api/*` to `http://localhost:8000` by default. Set
`API_INTERNAL_URL` to change that target.

### Full stack

```bash
make up
make health
make logs
```

The database is migrated by the one-shot `migrate` service before the API
starts. To apply new migrations to a running stack:

```bash
make migrate
```

## Changes

- Keep the layering: routers handle HTTP, services hold provider/chat logic,
  models own persistence. Do not put provider calls in routers.
- All tenant-owned queries must be scoped by `org_id` and authorized through
  the existing dependency helpers.
- Never log request bodies, provider keys, session tokens, or CSRF tokens.
- New API behavior needs a test. Cross-tenant behavior needs an explicit denial
  test.
- Database changes need an Alembic revision (`alembic revision --autogenerate`)
  and a migration round-trip (`upgrade head`, `downgrade base`, `upgrade head`).
- Web changes must pass `npm run lint`, `npm run typecheck`, and `npm run build`.
- Keep secrets and generated data out of git. `.env`, `.backups`, and build
  output are ignored.

## Commit and PR expectations

- One logical change per commit; explain the why in the message.
- Include the commands you ran and their results in the PR description.
- Do not mark roadmap items complete unless the code exists and has a test or a
  recorded manual verification.
- Security-sensitive changes should mention the threat model and any new
  failure modes.

## License

By contributing, you agree that your contribution is licensed under the MIT
License in `LICENSE`.
