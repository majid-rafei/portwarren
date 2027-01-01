"""Listen on one port and spread its connections over several ssh forwards.

Runs on its own thread, so that a busy transfer never freezes the window.
"""
from __future__ import annotations

import asyncio
import threading
from collections import Counter

CHUNK = 65536


class Balancer:
    def __init__(self, host: str, port: int):
        """Start listening. Raises OSError if the port cannot be used."""
        self._targets: tuple[tuple[str, int], ...] = ()   # (link key, local port)
        self.active: Counter[str] = Counter()             # open connections per link
        self.served: Counter[str] = Counter()             # all connections per link
        self._turn = 0
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        try:
            self._server = self._call(asyncio.start_server(self._serve, None if host == "*" else host, port))
        except BaseException:
            self._halt()
            raise

    def set_targets(self, targets) -> None:
        self._targets = tuple(targets)

    def close(self) -> None:
        if self._loop.is_closed():
            return
        self._call(self._shutdown())
        self._halt()

    # ---------- on the balancer's thread

    def _call(self, job):
        return asyncio.run_coroutine_threadsafe(job, self._loop).result(5)

    def _halt(self) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)
        self._loop.close()

    async def _shutdown(self) -> None:
        self._server.close()
        tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _order(self) -> list[tuple[str, int]]:
        """The least busy link first; equally busy links take turns."""
        targets = self._targets
        if not targets:
            return []
        self._turn = (self._turn + 1) % len(targets)
        turned = targets[self._turn:] + targets[:self._turn]
        return sorted(turned, key=lambda t: self.active[t[0]])

    async def _serve(self, reader, writer) -> None:
        try:
            for key, port in self._order():
                try:
                    far_reader, far_writer = await asyncio.open_connection("127.0.0.1", port)
                except OSError:
                    continue
                self.active[key] += 1
                self.served[key] += 1
                try:
                    await asyncio.gather(_copy(reader, far_writer), _copy(far_reader, writer))
                finally:
                    self.active[key] -= 1
                    far_writer.close()
                return
        except OSError:
            pass
        finally:
            writer.close()


async def _copy(reader, writer) -> None:
    """One direction. An end of data is passed on; the other direction carries on."""
    while data := await reader.read(CHUNK):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()
