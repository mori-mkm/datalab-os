"""Resource bounds for the local gateway; deliberately independent of the analytics stack."""
from __future__ import annotations

import json
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic

from starlette.responses import JSONResponse


class BodyLimitMiddleware:
    """Bound actual ASGI body bytes before FastAPI parses them, including chunked requests."""

    def __init__(self, app, max_bytes: int = 1024 * 1024):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for name, value in scope.get("headers", []):
            if name.lower() == b"content-length":
                if not value.isdigit() or len(value) > 20 or int(value) > self.max_bytes:
                    return await self._reject(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(chunk) > self.max_bytes - len(body):
                return await self._reject(scope, receive, send)
            body.extend(chunk)
            if not message.get("more_body", False):
                break
        first = True

        async def replay():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            # Preserve later disconnect notifications for SSE/streaming responses.
            return await receive()

        return await self.app(scope, replay, send)

    @staticmethod
    async def _reject(scope, receive, send):
        response = JSONResponse({"detail": {"code": "limit_exceeded"}}, status_code=413)
        await response(scope, receive, send)


class ExecutorSaturated(Exception):
    pass


class BoundedExecutor:
    """No unbounded work queue; a slot belongs to the future until it really finishes."""

    def __init__(self, max_workers: int = 8):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="gateway-tool")
        self._slots = threading.BoundedSemaphore(max_workers)

    def submit(self, fn, *args):
        if not self._slots.acquire(blocking=False):
            raise ExecutorSaturated
        try:
            future = self._pool.submit(fn, *args)
        except BaseException:
            self._slots.release()
            raise
        future.add_done_callback(lambda _: self._slots.release())
        return future

    def shutdown(self, **kwargs):
        self._pool.shutdown(**kwargs)


class BoundedAuditLog:
    """Local rolling JSONL, not immutable. At most three 1 MiB files by default.

    Over-quota attempts are aggregated per verified principal, at most one
    individual over-quota record per minute; pending counts are flushed with
    that principal's next retained record. Pending counts are process-local.
    """

    def __init__(self, path: Path, max_bytes: int = 1024 * 1024, backups: int = 2,
                 clock=monotonic):
        if max_bytes <= 0 or backups < 1:
            raise ValueError("invalid audit retention")
        self.path, self.max_bytes, self.backups = path, max_bytes, backups
        self.clock = clock
        self.lock = threading.Lock()
        self._last_limited: dict[str, float] = {}
        self._pending: dict[str, int] = defaultdict(int)

    def _file(self, index: int) -> Path:
        return self.path if index == 0 else self.path.with_name(f"{self.path.name}.{index}")

    def _tail(self, path: Path):
        """Read only a bounded suffix, discarding a partial first record."""
        f = path.open("rb")
        try:
            size = f.seek(0, 2)
            start = max(0, size - self.max_bytes)
            if start:
                f.seek(start - 1)
                aligned = f.read(1) == b"\n"
                if not aligned:
                    f.readline(self.max_bytes)
            else:
                f.seek(0)
            return f
        except BaseException:
            f.close()
            raise

    def _rotate(self):
        self._file(self.backups).unlink(missing_ok=True)
        for i in range(self.backups - 1, 0, -1):
            if self._file(i).exists():
                self._file(i).replace(self._file(i + 1))
        if self.path.stat().st_size > self.max_bytes:
            # Bound a pre-existing, unrotated log as well.
            with self._tail(self.path) as f:
                tail = f.read(self.max_bytes)
            self._file(1).write_bytes(tail)
            self.path.unlink()
        else:
            self.path.replace(self._file(1))

    def append(self, record: dict):
        with self.lock:
            record = dict(record)
            principal = record.get("principal")
            limited = isinstance(principal, str) and record.get("error_code") == "rate_limited"
            if limited:
                now = self.clock()
                if now - self._last_limited.get(principal, float("-inf")) < 60:
                    self._pending[principal] += 1
                    return
                self._last_limited[principal] = now
            if isinstance(principal, str) and self._pending.get(principal):
                record["rate_limited_suppressed_before"] = self._pending[principal]
            data = (json.dumps(record, ensure_ascii=False, default=str) + "\n").encode("utf-8")
            if len(data) > self.max_bytes:
                raise ValueError("audit record exceeds retention size")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size + len(data) > self.max_bytes:
                self._rotate()
            with self.path.open("ab") as f:
                f.write(data)
            if isinstance(principal, str):
                self._pending.pop(principal, None)

    def records(self):
        """Chronological, line-by-line, bounded by the retained files; no full-file read."""
        with self.lock:
            for index in range(self.backups, -1, -1):
                try:
                    f = self._tail(self._file(index))
                except FileNotFoundError:
                    continue
                with f:
                    for line in f:
                        try:
                            record = json.loads(line)
                        except (ValueError, UnicodeError, RecursionError):
                            continue
                        if isinstance(record, dict):
                            yield record

    def pending_count(self) -> int:
        with self.lock:
            return sum(self._pending.values())
