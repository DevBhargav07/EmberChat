"""Checks for the startup schema guard."""

from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, text

from app.schema import missing_schema_parts


def test_missing_schema_parts_reports_a_missing_column():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    Table(
        "sample",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String),
    )
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE sample (id INTEGER PRIMARY KEY)"))
        assert missing_schema_parts(connection, metadata) == ["sample.name"]

        connection.execute(text("ALTER TABLE sample ADD COLUMN name VARCHAR"))
        assert missing_schema_parts(connection, metadata) == []


def test_missing_schema_parts_reports_a_missing_table():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    Table("absent", metadata, Column("id", Integer, primary_key=True))
    with engine.begin() as connection:
        assert missing_schema_parts(connection, metadata) == ["absent"]
