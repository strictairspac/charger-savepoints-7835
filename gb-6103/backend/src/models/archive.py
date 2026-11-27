from sqlalchemy import BigInteger, Column, ForeignKey, Integer, JSON, String, Table

from .base import metadata


# The archive is a store of its own. These tables keep their own names and have
# no foreign key into the live duty tables (cases / runs / reviews); they are
# only ever written from a verified snapshot. Moving a batch out of the
# workbench therefore cannot be undone by a cascade or a join.
#
# Every archive_runs row is a self-contained snapshot: the intake materials,
# the acceptance conclusion and the signed review are copied verbatim under the
# original acceptance number (run id), so dispatch can always download the
# batch as it stood after the live rows are released.
archive_runs = Table(
    "archive_runs", metadata,
    Column("run_id", Integer, primary_key=True),
    Column("batch_id", ForeignKey("archive_batches.id"), nullable=True, index=True),
    Column("case_id", Integer, nullable=False, index=True),
    Column("case_code", String(48), nullable=False),
    Column("case_title", String(120), nullable=False),
    Column("case_description", String(420), nullable=False),
    Column("payload", JSON(none_as_null=True), nullable=False),
    Column("parameter", Integer, nullable=False),
    Column("actor", String(48), nullable=False),
    Column("created_at", BigInteger, nullable=False),
    Column("finished_at", BigInteger, nullable=False),
    Column("result", JSON(none_as_null=True), nullable=False),
    Column("digest", String(64), nullable=False),
    Column("review_actor", String(48), nullable=False),
    Column("review_note", String(500), nullable=False),
    Column("review_created_at", BigInteger, nullable=False),
    Column("archived_at", BigInteger, nullable=False),
    Column("archive_digest", String(64), nullable=False),
)


# One row per archival attempt. An interrupted attempt keeps its cutoff and
# running status, so calling again with the same cutoff resumes that attempt
# and reuses the archive rows already committed instead of writing them twice.
archive_batches = Table(
    "archive_batches", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("cutoff", BigInteger, nullable=False, index=True),
    Column("actor", String(48), nullable=False),
    Column("status", String(16), nullable=False, index=True),
    Column("created_at", BigInteger, nullable=False),
    Column("finished_at", BigInteger, nullable=True),
    Column("archived_count", Integer, nullable=False),
    Column("retained_count", Integer, nullable=False),
)


# Per-batch outcome journal. The compound primary key makes recording an
# outcome idempotent, so replaying an interrupted batch never duplicates work.
archive_items = Table(
    "archive_items", metadata,
    Column("batch_id", ForeignKey("archive_batches.id"), primary_key=True),
    Column("run_id", Integer, primary_key=True),
    Column("outcome", String(16), nullable=False),
    Column("reason", String(320), nullable=False),
    Column("created_at", BigInteger, nullable=False),
)
