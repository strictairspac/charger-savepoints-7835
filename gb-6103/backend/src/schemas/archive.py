from pydantic import BaseModel, Field


class ArchiveInput(BaseModel):
    # Cutoff is a Unix timestamp (seconds). Batches finished and signed before
    # it are eligible to leave the duty workbench.
    cutoff: int = Field(strict=True, ge=1)


class ArchiveItem(BaseModel):
    run_id: int
    outcome: str
    reason: str
    created_at: int


class ArchiveBatch(BaseModel):
    id: int
    cutoff: int
    actor: str
    status: str
    created_at: int
    finished_at: int | None
    archived_count: int
    retained_count: int
    items: list[ArchiveItem] = []
