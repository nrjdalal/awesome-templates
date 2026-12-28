# Project Status — v0.13.0 → v0.14.0

Rows for the changes in v0.14.0 (2026-12-28), following the release archive rule in
[`sync-guidelines.md`](../../../ai/shared/skills/sync-guidelines.md). The table in
`.claude/rules/project-status.md` was empty at the release, so they were written here
directly. Narrative for these changes lives in `CHANGELOG.md` under `[0.14.0]`.

| Feature | Issue | Impact |
|---------|-------|--------|
| Optional AWS Lambda deployment of the API server (SAM template, web adapter) | #6 | Not deployed to AWS yet; admin, WebSocket, worker and scheduler stay on a server; guide in `docs/operations/aws-lambda.md` |
| Tokens and admin sessions bound to the account's current password | ADR 069 | Everyone signs in once after the upgrade; a password change ends all sessions of the account |
| `authorize_action`: admin pages check session and permission for every action | ADR 069 | Own admin pages must call it; `test_action_coverage.py` checks that |
| Admin permissions are saved only as reviewed; unknown keys are shown and removable | - | `AdminAccountUseCase` takes `username` and `expected_permissions` |
| `DATABASE_SSL_MODE` / `DATABASE_SSL_CA` for the application and the migrations | - | `stg`/`prod` need TLS by default; guide in `docs/operations/database-connections.md` |
| Every wait for the database ends in `stg`/`prod` | #504, #505 | MySQL statements get a time limit; dead connections are replaced |
| MySQL 8.4: migrations and `create_all` work, tested in CI | #503 | Older MySQL databases need a repair and one `ALTER TABLE`; see `docs/operations/rdb-migrations.md` |
| `*` in `ALLOWED_HOSTS` is refused in `stg`/`prod` | #521 | `ALLOWED_HOSTS_ALLOW_ANY=true` accepts it |
| Application image built from pinned Python and uv images | #523 | Updates come as monthly Dependabot pull requests |
| CI runs the agent tests and checks the admin grids in a browser | #517, #519 | New `browser` job and dependency group |
