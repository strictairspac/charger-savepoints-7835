from time import time

from sqlalchemy import delete, func, insert, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.config.resources import engine
from src.constants.job_state import ArchiveOutcome, ArchiveState, JobState
from src.models.archive import archive_batches, archive_items, archive_runs
from src.models.cases import cases
from src.models.reviews import reviews
from src.models.runs import runs
from src.services.audit import record
from src.utils.serial import content_digest


class ArchiveRefused(ValueError):
    pass


def _conflict_update(db, table, key_columns, values):
    if db.dialect.name == "postgresql":
        statement = pg_insert(table).values(**values).on_conflict_do_update(
            index_elements=key_columns,
            set_={name: values[name] for name in values if name not in key_columns},
        )
    else:
        statement = mysql_insert(table).values(**values).on_duplicate_key_update(
            **{name: values[name] for name in values if name not in key_columns},
        )
    db.execute(statement)


def _candidates(db, cutoff):
    return db.execute(
        select(runs.c.id)
        .select_from(runs.join(reviews, reviews.c.run_id == runs.c.id))
        .where(
            runs.c.status == JobState.DONE,
            runs.c.finished_at.is_not(None),
            runs.c.finished_at < cutoff,
            reviews.c.created_at < cutoff,
        )
        .order_by(runs.c.id)
    ).scalars().all()


def _snapshot(db, run):
    """Build the self-contained record for one batch, or explain what is missing."""
    review = db.execute(select(reviews).where(reviews.c.run_id == run["id"])).mappings().first()
    if review is None:
        return None, "签核记录缺失"
    case = db.execute(select(cases).where(cases.c.id == run["case_id"])).mappings().first()
    payload = run["payload"]
    if payload is None and case is not None:
        payload = case["payload"]
    if not isinstance(payload, dict):
        return None, "送检资料缺失"
    if case is None:
        return None, "所属资料缺失"
    if not isinstance(run["result"], dict) or not run["result"].get("summary"):
        return None, "验收结论缺失"
    if run["digest"] != content_digest(run["result"]):
        return None, "验收结论与摘要不符"
    return {
        "run_id": run["id"],
        "case_id": run["case_id"],
        "case_code": case["code"],
        "case_title": case["title"],
        "case_description": case["description"],
        "payload": payload,
        "parameter": run["parameter"],
        "actor": run["actor"],
        "created_at": run["created_at"],
        "finished_at": run["finished_at"],
        "result": run["result"],
        "digest": run["digest"],
        "review": {
            "actor": review["actor"],
            "note": review["note"],
            "created_at": review["created_at"],
        },
    }, None


def _stored(row):
    return {
        "run_id": row["run_id"],
        "case_id": row["case_id"],
        "case_code": row["case_code"],
        "case_title": row["case_title"],
        "case_description": row["case_description"],
        "payload": row["payload"],
        "parameter": row["parameter"],
        "actor": row["actor"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
        "result": row["result"],
        "digest": row["digest"],
        "review": {
            "actor": row["review_actor"],
            "note": row["review_note"],
            "created_at": row["review_created_at"],
        },
    }


def _verify(row, record):
    """An archive row is trusted only when it re-reads complete and unchanged."""
    if not isinstance(record.get("payload"), dict) or not record["payload"].get("stations"):
        return "档案送检资料缺项"
    if not isinstance(record.get("result"), dict) or not record["result"].get("rows"):
        return "档案验收结论缺项"
    if record["digest"] != content_digest(record["result"]):
        return "档案验收结论核对不上"
    review = record.get("review") or {}
    if not review.get("actor") or not review.get("note"):
        return "档案签核缺项"
    if row["archive_digest"] != content_digest(record):
        return "档案校验和不符"
    return None


def _write(db, snapshot, batch_id):
    """Insert one archive copy. If an interrupted attempt already wrote this
    batch's archive, keep the existing row instead of copying it again."""
    if not snapshot["payload"].get("stations"):
        return "送检资料缺项"
    if not snapshot["result"].get("rows"):
        return "验收结论缺项"
    digest = content_digest(snapshot)
    values = {
        "run_id": snapshot["run_id"],
        "batch_id": batch_id,
        "case_id": snapshot["case_id"],
        "case_code": snapshot["case_code"],
        "case_title": snapshot["case_title"],
        "case_description": snapshot["case_description"],
        "payload": snapshot["payload"],
        "parameter": snapshot["parameter"],
        "actor": snapshot["actor"],
        "created_at": snapshot["created_at"],
        "finished_at": snapshot["finished_at"],
        "result": snapshot["result"],
        "digest": snapshot["digest"],
        "review_actor": snapshot["review"]["actor"],
        "review_note": snapshot["review"]["note"],
        "review_created_at": snapshot["review"]["created_at"],
        "archived_at": int(time()),
        "archive_digest": digest,
    }
    if db.dialect.name == "postgresql":
        db.execute(pg_insert(archive_runs).values(**values).on_conflict_do_nothing(
            index_elements=["run_id"],
        ))
    else:
        db.execute(mysql_insert(archive_runs).values(**values).on_duplicate_key_update(run_id=values["run_id"]))
    return None


def _journal(db, batch_id, run_id, outcome, reason):
    _conflict_update(db, archive_items, ["batch_id", "run_id"], {
        "batch_id": batch_id, "run_id": run_id, "outcome": outcome,
        "reason": reason[:320], "created_at": int(time()),
    })


def _release(db, case_id):
    """Remove shared materials only once no live batch of any kind refers to them."""
    db.execute(select(cases.c.id).where(cases.c.id == case_id).with_for_update())
    remaining = db.scalar(select(func.count()).select_from(runs).where(runs.c.case_id == case_id))
    if remaining == 0:
        db.execute(delete(cases).where(cases.c.id == case_id))


def _one(run_id, batch_id):
    """Copy first, then release. Splitting the two lets an interrupted attempt
    reuse the archive already written instead of making a second copy."""
    with engine.begin() as db:
        run = db.execute(select(runs).where(runs.c.id == run_id).with_for_update()).mappings().first()
        if run is None:
            return ArchiveOutcome.ARCHIVED, "档案已就绪"
        snapshot, problem = _snapshot(db, run)
        if problem:
            return ArchiveOutcome.RETAINED, problem
        problem = _write(db, snapshot, batch_id)
        if problem:
            return ArchiveOutcome.RETAINED, problem

    with engine.begin() as db:
        run = db.execute(select(runs).where(runs.c.id == run_id).with_for_update()).mappings().first()
        if run is None:
            return ArchiveOutcome.ARCHIVED, "档案已就绪"
        snapshot, problem = _snapshot(db, run)
        if problem:
            return ArchiveOutcome.RETAINED, problem
        stored = db.execute(select(archive_runs).where(archive_runs.c.run_id == run_id)).mappings().first()
        if stored is None:
            return ArchiveOutcome.RETAINED, "档案缺项"
        archived_record = _stored(stored)
        problem = _verify(stored, archived_record)
        if problem:
            db.execute(delete(archive_runs).where(archive_runs.c.run_id == run_id))
            return ArchiveOutcome.RETAINED, problem
        if stored["archive_digest"] != content_digest(snapshot):
            db.execute(delete(archive_runs).where(archive_runs.c.run_id == run_id))
            return ArchiveOutcome.RETAINED, "档案与当期资料核对不上"
        case_id = run["case_id"]
        db.execute(delete(reviews).where(reviews.c.run_id == run_id))
        db.execute(delete(runs).where(runs.c.id == run_id))
        _release(db, case_id)
        return ArchiveOutcome.ARCHIVED, "已移出值班库"


def _batch(db, cutoff, actor):
    running = db.execute(
        select(archive_batches.c.id)
        .where(archive_batches.c.cutoff == cutoff, archive_batches.c.status == ArchiveState.RUNNING)
        .order_by(archive_batches.c.id.desc()).limit(1)
    ).scalar()
    if running is not None:
        return running
    return db.execute(insert(archive_batches).values(
        cutoff=cutoff, actor=actor, status=ArchiveState.RUNNING,
        created_at=int(time()), archived_count=0, retained_count=0,
    )).inserted_primary_key[0]


def sweep(cutoff, actor):
    if type(cutoff) is not int or cutoff <= 0:
        raise ArchiveRefused("截止日须为有效日期")
    with engine.begin() as db:
        batch_id = _batch(db, cutoff, actor)
        candidates = _candidates(db, cutoff)
    for run_id in candidates:
        try:
            outcome, reason = _one(run_id, batch_id)
        except Exception as exc:  # One bad batch must not abort the rest.
            outcome, reason = ArchiveOutcome.RETAINED, f"归档失败：{exc}"
        with engine.begin() as db:
            _journal(db, batch_id, run_id, outcome, reason)
    with engine.begin() as db:
        totals = dict(db.execute(
            select(archive_items.c.outcome, func.count())
            .where(archive_items.c.batch_id == batch_id).group_by(archive_items.c.outcome)
        ).all())
        db.execute(archive_batches.update().where(archive_batches.c.id == batch_id).values(
            status=ArchiveState.DONE, finished_at=int(time()),
            archived_count=totals.get(ArchiveOutcome.ARCHIVED, 0),
            retained_count=totals.get(ArchiveOutcome.RETAINED, 0),
        ))
        record(db, "archive", actor, "archive", batch_id)
    return detail(batch_id)


def list_batches(db, limit=50):
    rows = db.execute(select(archive_batches).order_by(archive_batches.c.id.desc()).limit(limit)).mappings()
    return [dict(row) for row in rows]


def detail(batch_id):
    if batch_id is None:
        return None
    with engine.connect() as db:
        batch = db.execute(select(archive_batches).where(archive_batches.c.id == batch_id)).mappings().first()
        if batch is None:
            return None
        items = db.execute(
            select(archive_items).where(archive_items.c.batch_id == batch_id).order_by(archive_items.c.run_id)
        ).mappings()
        return {**dict(batch), "items": [dict(row) for row in items]}


def archived_run(db, run_id):
    row = db.execute(select(archive_runs).where(archive_runs.c.run_id == run_id)).mappings().first()
    if row is None:
        return None
    return {
        "id": row["run_id"],
        "case_id": row["case_id"],
        "case_title": row["case_title"],
        "status": JobState.DONE,
        "parameter": row["parameter"],
        "actor": row["actor"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
        "result": row["result"],
        "failure": None,
        "digest": row["digest"],
        "payload": row["payload"],
        "case_code": row["case_code"],
        "case_description": row["case_description"],
        "archived_at": row["archived_at"],
        "archived": True,
    }


def archived_review(db, run_id):
    row = db.execute(select(archive_runs).where(archive_runs.c.run_id == run_id)).mappings().first()
    if row is None:
        return None
    return {
        "run_id": row["run_id"], "actor": row["review_actor"],
        "note": row["review_note"], "created_at": row["review_created_at"],
    }


def archived_entries(db, limit=100):
    rows = db.execute(select(archive_runs).order_by(archive_runs.c.run_id.desc()).limit(limit)).mappings()
    return [{
        "id": row["run_id"], "case_id": row["case_id"], "case_title": row["case_title"],
        "status": JobState.DONE, "parameter": row["parameter"], "actor": row["actor"],
        "created_at": row["created_at"], "finished_at": row["finished_at"],
        "result": row["result"], "failure": None, "digest": row["digest"],
        "archived_at": row["archived_at"], "archived": True,
    } for row in rows]
