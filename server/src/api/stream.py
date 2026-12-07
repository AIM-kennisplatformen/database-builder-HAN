"""Shared lifecycle mechanics for API server-sent event streams."""

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import dataclass
from enum import StrEnum

import anyio
from fastapi.sse import ServerSentEvent
from pydantic import BaseModel

from api.progress import ProgressEventLimiter


async def stream_events_with_idle_notification(
    events: AsyncGenerator[ServerSentEvent],
    build_waiting_event: Callable[[], ServerSentEvent],
    interval_seconds: float,
) -> AsyncGenerator[ServerSentEvent]:
    """Measure silence between outbound events without cancelling the active operation."""
    queue: asyncio.Queue[ServerSentEvent | None] = asyncio.Queue(maxsize=1)
    producer_scope = anyio.CancelScope()

    async def enqueue_events() -> None:
        with producer_scope:
            try:
                async with aclosing(events):
                    async for event in events:
                        await queue.put(event)
            finally:
                await queue.put(None)

    producer = asyncio.create_task(enqueue_events())
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=interval_seconds)
            except TimeoutError:
                yield build_waiting_event()
                continue
            if event is None:
                await producer
                return
            yield event
            if event.event in ("complete", "error"):
                return
    finally:
        producer_scope.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.gather(producer, return_exceptions=True)


class StreamEventKind(StrEnum):
    PROGRESS = "progress"
    NON_TERMINAL = "nonterminal"
    COMPLETE = "complete"
    ERROR = "error"


@dataclass(frozen=True)
class StreamEvent:
    """An endpoint payload plus its role in the stream lifecycle."""

    name: str
    data: BaseModel
    kind: StreamEventKind
    exclude_none: bool = True

    def __post_init__(self) -> None:
        if self.kind is StreamEventKind.NON_TERMINAL:
            if self.name in (StreamEventKind.COMPLETE, StreamEventKind.ERROR):
                raise ValueError("nonterminal event cannot use a terminal name")
        elif self.name != self.kind.value:
            raise ValueError("event name must match its lifecycle kind")


class StreamLifecycle:
    """Rate-limit progress, serialize events, and enforce one terminal event."""

    def __init__(
        self,
        progress_limiter: ProgressEventLimiter,
        missing_outcome: StreamEvent,
    ) -> None:
        if missing_outcome.kind is not StreamEventKind.ERROR:
            raise ValueError("missing_outcome must be an error event")
        self._progress_limiter: ProgressEventLimiter = progress_limiter
        self._missing_outcome: StreamEvent = missing_outcome
        self._terminal_sent: bool = False

    def encode(self, event: StreamEvent) -> ServerSentEvent | None:
        if self._terminal_sent:
            raise RuntimeError("stream produced events after its terminal event")
        if event.kind is StreamEventKind.PROGRESS:
            if not self._progress_limiter.should_emit():
                return None
        elif event.kind in (StreamEventKind.COMPLETE, StreamEventKind.ERROR):
            self._terminal_sent = True

        return ServerSentEvent(
            event=event.name,
            data=event.data.model_dump(exclude_none=event.exclude_none),
        )

    def finish(self) -> ServerSentEvent | None:
        """Emit the configured safe error if updates ended without an outcome."""
        if self._terminal_sent:
            return None
        self._terminal_sent = True
        return ServerSentEvent(
            event=self._missing_outcome.name,
            data=self._missing_outcome.data.model_dump(
                exclude_none=self._missing_outcome.exclude_none
            ),
        )
