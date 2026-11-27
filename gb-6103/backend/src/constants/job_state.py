from enum import StrEnum


class JobState(StrEnum):
    QUEUED = "queued"
    DONE = "done"
    FAILED = "failed"


class ArchiveState(StrEnum):
    RUNNING = "running"
    DONE = "done"


class ArchiveOutcome(StrEnum):
    ARCHIVED = "archived"
    RETAINED = "retained"
