from sqlalchemy import inspect, text

from src.models import archive  # Register the archive tables.
from src.models.base import metadata


def _add_run_snapshot_column(connection):
    columns = {column["name"] for column in inspect(connection).get_columns("runs")}
    if "payload" in columns:
        return
    if connection.dialect.name == "postgresql":
        connection.execute(text("ALTER TABLE runs ADD COLUMN payload JSON"))
    else:
        connection.execute(text("ALTER TABLE runs ADD COLUMN payload JSON NULL"))


def upgrade(connection):
    # Version 2 adds the per-batch intake snapshot and the separate archive
    # store. Both are additive and safe to re-run.
    _add_run_snapshot_column(connection)
    metadata.create_all(connection, tables=[
        archive.archive_batches, archive.archive_runs, archive.archive_items,
    ])
