"""Startup check: does the database have every table and column the models use?

``Base.metadata.create_all`` creates missing tables, but it never adds a column
to a table that already exists. Only Alembic migrations do that. This check
turns a missing migration into one clear error at startup instead of a 500 on
the first request that reads the new column.
"""

from __future__ import annotations

from sqlalchemy import inspect
from sqlalchemy.engine import Connection
from sqlalchemy.schema import MetaData


def missing_schema_parts(connection: Connection, metadata: MetaData) -> list[str]:
    """Tables and columns the models need but the database does not have."""
    inspector = inspect(connection)
    existing_tables = set(inspector.get_table_names())
    missing: list[str] = []
    for table_name, table in metadata.tables.items():
        if table_name not in existing_tables:
            missing.append(table_name)
            continue
        existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
        missing.extend(
            f"{table_name}.{column.name}"
            for column in table.columns
            if column.name not in existing_columns
        )
    return missing
