# Migration Workflow (Current Minimal Versioning)

The controller now uses a minimal migration ledger based on a `schema_migrations` table.

## What exists now

- SQL migration files live under `sql/`
- `services/controller/app/init_db.py` creates `schema_migrations` if missing
- each SQL filename is recorded after successful application
- already-applied SQL files are skipped on later runs

Current migration files:

- `001_init.sql`
- `002_controller_runtime.sql`
- `003_retry_policy.sql`
- `004_observability_views.sql`

## How it works

On startup/init:

1. ensure `schema_migrations` exists
2. read applied filenames
3. apply only SQL files whose filename has not yet been recorded
4. record the filename once the SQL file succeeds

## Important limitation

This is still a minimal migration workflow, not a full migration framework.

It does **not** yet provide:

- down migrations / rollback
- checksums
- dependency graphing
- branch conflict resolution
- rich migration metadata

## Operator checks

Inspect applied migrations:

```bash
docker exec ai-factory-postgres-1 \
  psql -U ai_factory -d ai_factory \
  -c "select filename, applied_at from schema_migrations order by filename;"
```

## Current policy

- add new schema changes as new numbered SQL files
- do not edit old migration filenames after they have been applied in a real environment
- prefer forward-only migrations

## Future direction

If the project keeps growing, the next step is to move from this minimal ledger to a more formal migration system with:

- checksums
- richer metadata
- possibly an established migration framework
