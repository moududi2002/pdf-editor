"""Runs all PDF parsing in separate, resource-limited processes.

MuPDF is not thread-safe, and PDFs are untrusted input: a crash, memory bomb or
endless loop in a document must not take the API down.
"""
from __future__ import annotations

import asyncio
import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from typing import Any, Callable

from .config import settings
from .pdf.objects import EditError


def _init(mem_mb: int) -> None:
    import signal

    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        import resource  # not available on Windows

        resource.setrlimit(resource.RLIMIT_AS, (mem_mb << 20, mem_mb << 20))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, ValueError, OSError):
        pass


class Workers:
    def __init__(self) -> None:
        self.pool: ProcessPoolExecutor | None = None
        self.sem = asyncio.Semaphore(settings.workers)

    def _get(self) -> ProcessPoolExecutor:
        if self.pool is None:
            self.pool = ProcessPoolExecutor(settings.workers, mp_context=mp.get_context("spawn"), initializer=_init, initargs=(settings.worker_memory_mb,), max_tasks_per_child=500)
        return self.pool

    def reset(self) -> None:
        if self.pool:
            for p in list((self.pool._processes or {}).values()):
                p.kill()
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.pool = None

    async def run(self, fn: Callable, *args: Any, timeout: int | None = None) -> Any:
        async with self.sem:
            fut = asyncio.get_running_loop().run_in_executor(self._get(), fn, *args)
            try:
                return await asyncio.wait_for(asyncio.shield(fut), timeout or settings.op_timeout)
            except asyncio.TimeoutError:
                fut.add_done_callback(lambda f: f.cancelled() or f.exception())
                self.reset()
                raise EditError("The operation took too long and was stopped") from None
            except BrokenProcessPool:
                self.reset()
                raise EditError("This PDF made the processing engine fail; the document was left unchanged") from None
            except MemoryError:
                raise EditError("The document needs more memory than allowed") from None


workers = Workers()
