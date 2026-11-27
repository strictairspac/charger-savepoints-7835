from fastapi import APIRouter, Depends, HTTPException

from src.config.resources import engine
from src.controllers.access import identity, operator
from src.schemas.archive import ArchiveBatch, ArchiveInput
from src.services import archive

router = APIRouter(prefix="/archive", tags=["Archive"])


@router.get("/batches", response_model=list[ArchiveBatch], dependencies=[Depends(identity)])
def list_batches():
    with engine.connect() as db:
        return archive.list_batches(db)


@router.get("/batches/{batch_id}", response_model=ArchiveBatch, dependencies=[Depends(identity)])
def batch_detail(batch_id: int):
    batch = archive.detail(batch_id)
    if batch is None:
        raise HTTPException(404, "归档批次不存在")
    return batch


@router.post("/batches", response_model=ArchiveBatch, status_code=201)
def sweep(form: ArchiveInput, user=Depends(operator)):
    try:
        return archive.sweep(form.cutoff, user["username"])
    except archive.ArchiveRefused as exc:
        raise HTTPException(422, str(exc)) from exc
