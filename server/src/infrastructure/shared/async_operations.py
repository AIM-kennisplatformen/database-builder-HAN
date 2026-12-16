"""AnyIO adapter for cancellable workflows."""

from collections.abc import Callable, Generator
from contextlib import contextmanager

import anyio


class AsyncOperationsAnyIO:
    @contextmanager
    def shield(self) -> Generator[None]:
        with anyio.CancelScope(shield=True):
            yield

    def is_cancelled(self, exc: BaseException) -> bool:
        return isinstance(exc, anyio.get_cancelled_exc_class())

    async def checkpoint(self) -> None:
        await anyio.lowlevel.checkpoint()

    async def run_sync[T](self, operation: Callable[[], T]) -> T:
        return await anyio.to_thread.run_sync(operation)
