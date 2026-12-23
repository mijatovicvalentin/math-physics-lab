# PostgreSQL migrations and recovery

The API expects the full schema. Apply numbered SQL files once, in ascending order, using a migration role with permission to create and alter tables. Keep an external record of the last successful filename for each database. This project has no automatic migration ledger.

| File | Changes |
| --- | --- |
| [001_init.sql](001_init.sql) | Base tables, domain and problem indexes, five example problems. |
| [002_reusable_solutions.sql](002_reusable_solutions.sql) | Searchable symbols, solver metadata and final answer. |
| [003_solution_attempts.sql](003_solution_attempts.sql) | Verification notes, reuse flag and promotion constraint. |
| [004_step_discussions.sql](004_step_discussions.sql) | Solution and step links, composite foreign key and thread index. |

## Before upgrading

Pause application writes. Check the target database and schema with `SELECT current_database(), current_schema();`. Use a PostgreSQL client compatible with the server, configure the connection using libpq settings and a password file, and keep backups outside the repository. Choose a new archive filename for each run.

```powershell
pg_dump --format=custom --file=../mathlab-before-upgrade.dump --dbname=mathlab
if ($LASTEXITCODE -ne 0) { throw "Backup failed" }
pg_restore --list ../mathlab-before-upgrade.dump
```

Test a [custom-format archive](https://www.postgresql.org/docs/current/app-pgdump.html) by restoring into a new empty database. Check row counts, a saved solution and its step comments before relying on the backup. Back up roles and grants separately as needed.

```powershell
createdb mathlab_restore_check
if ($LASTEXITCODE -ne 0) { throw "Choose a fresh restore database" }
pg_restore --exit-on-error --single-transaction --dbname=mathlab_restore_check ../mathlab-before-upgrade.dump
```

## Applying SQL

For a **new empty** local database named `mathlab`, run from the project root. For an existing installation, select only pending files. Each script manages its own transaction. Stop on the first failure, check which earlier scripts committed and resolve the error before continuing.

```powershell
Get-ChildItem -LiteralPath db/migrations -Filter '*.sql' | Sort-Object Name | ForEach-Object {
    psql -X -v ON_ERROR_STOP=1 --dbname=mathlab --file $_.FullName
    if ($LASTEXITCODE -ne 0) { throw "Migration failed" }
}
```

The [PostgreSQL container](https://github.com/docker-library/docs/blob/master/postgres/README.md#initialization-scripts) initializes an empty volume only. For an existing Compose volume, back it up first and run each pending script explicitly. For example, if 003 is the last successful file, run the following command.

```powershell
docker compose --env-file .env.docker exec db sh -c 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -f /docker-entrypoint-initdb.d/004_step_discussions.sql'
```

For Compose backups, run `pg_dump` inside the database service with `--file` and use `docker compose --env-file .env.docker cp` to copy the archive out. Keep the existing volume during recovery. If rollback is needed, restore the last tested backup into a separate database, validate it with the matching application version, then switch the connection. Never rerun 001 over populated tables.

Add a new numbered migration for the next change. Keep seed values as raw LaTeX bodies. Run the delimiter check and full test suite before deploying.
