"""Async runtime operations used by cancellable workflows."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Protocol


class AsyncOperations(Protocol):
    def shield(self) -> AbstractContextManager[None]: ...

    def is_cancelled(self, exc: BaseException) -> bool: ...

    async def checkpoint(self) -> None: ...

    async def run_sync[T](self, operation: Callable[[], T]) -> T: ...
