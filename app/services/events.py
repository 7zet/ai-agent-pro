from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(slots=True)
class Event:
    kind: str
    space_id: int
    actor_id: int
    task_id: int | None = None
    data: dict = field(default_factory=dict)


def emit(session: AsyncSession, event: Event) -> None:
    session.info.setdefault("events", []).append(event)


def drain(session: AsyncSession) -> list[Event]:
    return session.info.pop("events", [])
