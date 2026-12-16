from dataclasses import dataclass, field
from uuid import uuid4


@dataclass
class Task:
    topic: str
    payload: object
    response_topic: str
    match: dict
    final_match: dict
    started_at: float
    start: float
    deadline: float
    ack_deadline: float
    internal_id: str = field(default_factory=lambda: str(uuid4()))
    mid: int | None = None
    submitted: bool = False
    publish_state: str = "PENDING"
    published_at: float | None = None
    responses: list = field(default_factory=list)
    device_finals: dict = field(default_factory=dict)
    final: dict | None = None
    status: str = "WAITING"
    reason: str = ""
    elapsed: float | None = None

    def finish(self, status, reason, now):
        if self.status == "WAITING":
            self.status, self.reason = status, reason
            self.elapsed = now - self.start
