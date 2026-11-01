"""Small resource containers whose ownership ends when the last user leaves."""
from collections import OrderedDict
from collections.abc import MutableMapping
from contextlib import contextmanager
import asyncio
import sys
import threading
import time


async def join_thread(function, *args, **kwargs):
    """A cancelled database consumer must join its native operation before close."""
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


class KeyedLockPool:
    """Count both holders and waiters so removing an idle key is race free."""

    def __init__(self):
        self._guard = threading.Lock()
        self._entries = {}

    @contextmanager
    def hold(self, key):
        with self._guard:
            entry = self._entries.setdefault(key, [threading.Lock(), 0])
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self._guard:
                entry[1] -= 1
                if not entry[1]:
                    del self._entries[key]

    def __len__(self):
        with self._guard:
            return len(self._entries)


def retained_size(value, seen=None):
    seen = set() if seen is None else seen
    if id(value) in seen:
        return 0
    seen.add(id(value))
    size = sys.getsizeof(value)
    if isinstance(value, dict):
        size += sum(retained_size(k, seen) + retained_size(v, seen) for k, v in value.items())
    elif isinstance(value, (list, tuple, set, frozenset)):
        size += sum(retained_size(v, seen) for v in value)
    elif hasattr(value, "__dict__"):
        size += retained_size(vars(value), seen)
    return size


class BoundedCache(MutableMapping):
    """Caller synchronizes access; eviction never changes persisted truth."""

    def __init__(self, max_entries=64, max_bytes=16 * 1024 * 1024, ttl=300):
        self.max_entries, self.max_bytes, self.ttl = max_entries, max_bytes, ttl
        self._items = OrderedDict()
        self.bytes = 0

    def prune(self):
        now = time.monotonic()
        for key, (_, _, expires) in list(self._items.items()):
            if expires <= now:
                del self[key]

    def __getitem__(self, key):
        self.prune()
        value, _, _ = self._items[key]
        self._items.move_to_end(key)
        return value

    def __setitem__(self, key, value):
        self.prune()
        self.pop(key, None)
        size = retained_size(key) + retained_size(value)
        if size > self.max_bytes:
            return
        self._items[key] = (value, size, time.monotonic() + self.ttl)
        self.bytes += size
        while len(self._items) > self.max_entries or self.bytes > self.max_bytes:
            del self[next(iter(self._items))]

    def __delitem__(self, key):
        _, size, _ = self._items.pop(key)
        self.bytes -= size

    def __iter__(self):
        self.prune()
        return iter(tuple(self._items))

    def __len__(self):
        self.prune()
        return len(self._items)
