from time import time

from fastapi import HTTPException
from sqlalchemy import insert, select

from src.constants.job_state import JobState
from src.domain.scenario import CONFIG
from src.models.cases import cases
from src.models.runs import runs
from . import audit, archive


def query():
    return select(runs, cases.c.title.label("case_title")).join(cases, cases.c.id == runs.c.case_id)


def get(db, run_id):
    run = db.execute(query().where(runs.c.id == run_id)).mappings().first()
    if run is not None:
        return {**dict(run), "archived": False}
    # A batch released to the archive stays reachable by its original number.
    return _archived(db, run_id)


def _archived(db, run_id):
    entry = archive.archived_run(db, run_id)
    if entry is None:
        raise HTTPException(404, "执行批次不存在")
    return entry


def list_entries(db):
    live = [{**dict(row), "archived": False} for row in db.execute(
        query().order_by(runs.c.id.desc()).limit(100)
    ).mappings()]
    # Released batches remain listed by their original number so dispatch can
    # still find and download them after the duty tables are cleaned out.
    released = [{**entry, "archived": True} for entry in archive.archived_entries(db)]
    return sorted(live + released, key=lambda entry: entry["id"], reverse=True)[:100]

def enqueue(db, case_id, parameter, actor):
    if parameter > CONFIG["max_parameter"]:
        raise HTTPException(422, f"参数不能超过 {CONFIG['max_parameter']}")
    # Lock the shared case and copy its materials into the batch. An archival
    # sweep cannot release the case under an accepted batch, and the batch keeps
    # its own intake even if the case is archived later.
    case = db.execute(select(cases).where(cases.c.id == case_id).with_for_update()).mappings().first()
    if case is None:
        raise HTTPException(404, "资料不存在")
    change = db.execute(insert(runs).values(
        case_id=case_id, status=JobState.QUEUED, parameter=parameter, actor=actor,
        payload=case["payload"], created_at=int(time()),
    ))
    run_id = change.inserted_primary_key[0]
    audit.record(db, "enqueue", actor, "run", run_id)
    return get(db, run_id)


def export(db, run_id):
    """Return the downloadable batch, from the duty tables when present and from
    the archive otherwise, so the original acceptance number always resolves."""
    live = db.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
    if live is not None:
        from . import reviews  # Local import avoids a service import cycle.
        entry = get(db, run_id)
        entry["payload"] = live["payload"]
        entry["review"] = reviews.get(db, run_id)
        entry["archived"] = False
        return entry
    entry = archive.archived_run(db, run_id)
    if entry is None:
        raise HTTPException(404, "执行批次不存在")
    entry["review"] = archive.archived_review(db, run_id)
    entry["archived"] = True
    return entry
