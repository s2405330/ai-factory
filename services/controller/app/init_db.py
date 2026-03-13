from pathlib import Path

from sqlalchemy import text

from app.repositories.db import engine


def ensure_schema_migrations_table():
    with engine.begin() as conn:
        conn.execute(text("""
            create table if not exists schema_migrations (
              filename text primary key,
              applied_at timestamptz not null default now()
            )
        """))


def _load_applied_migrations() -> set[str]:
    with engine.begin() as conn:
        rows = conn.execute(text("select filename from schema_migrations order by filename")).scalars().all()
        return set(rows)


def run_sql_file(path: Path):
    sql = path.read_text()
    statements = [stmt.strip() for stmt in sql.split(';') if stmt.strip()]
    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
        conn.execute(
            text("insert into schema_migrations(filename) values (:filename) on conflict (filename) do nothing"),
            {"filename": path.name},
        )


def init_db():
    sql_dir = Path('/app/sql')
    ensure_schema_migrations_table()
    applied = _load_applied_migrations()
    for path in sorted(sql_dir.glob('*.sql')):
        if path.name in applied:
            continue
        run_sql_file(path)


if __name__ == '__main__':
    init_db()
