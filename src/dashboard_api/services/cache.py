"""A small in-memory cache keyed by data version.

Answers only change when the pipeline loads new data, so each answer is kept until the data version moves on.
In memory per process, as agreed: no Redis until there's a measured need.
"""

import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable


class VersionedCache:
    """Least-recently-used cache whose entries are dropped when the data version changes.

    Thread-safe; FastAPI runs synchronous endpoints in a thread pool. When several requests miss the same key
    at once (a page loads 6–8 sections together), only the first computes it and the others wait for its result,
    so the warehouse is asked once.
    """

    def __init__(self, max_entries: int = 512) -> None:
        """Create an empty cache.

        Args:
            max_entries: Oldest entries are evicted beyond this many.
        """
        self._max = max_entries
        self._version: str | None = None
        self._entries: OrderedDict[Hashable, object] = OrderedDict()
        self._lock = threading.Lock()
        self._key_locks: dict[Hashable, threading.Lock] = {}

    def get_or_compute[T](self, version: str, key: Hashable, compute: Callable[[], T]) -> T:
        """Return the cached value for ``key`` at ``version``, computing it once on a miss.

        Args:
            version: Current data version.
            key: Hashable description of the request (endpoint name + parameters).
            compute: Builds the value on a miss. If it raises, nothing is cached and the error propagates.

        Returns:
            The cached or newly computed value.
        """
        hit, value = self._lookup(version, key)
        if hit:
            return value  # type: ignore[return-value]
        with self._lock:
            key_lock = self._key_locks.setdefault((version, key), threading.Lock())
        with key_lock:
            # Another request may have filled it while this one waited.
            hit, value = self._lookup(version, key)
            if hit:
                return value  # type: ignore[return-value]
            value = compute()
            with self._lock:
                if version == self._version:
                    self._entries[key] = value
                    if len(self._entries) > self._max:
                        self._entries.popitem(last=False)
                self._key_locks.pop((version, key), None)
        return value

    def _lookup(self, version: str, key: Hashable) -> tuple[bool, object]:
        """Look a key up, clearing everything when the version has changed.

        Args:
            version: Current data version.
            key: Cache key.

        Returns:
            ``(found, value)``.
        """
        with self._lock:
            if version != self._version:
                self._entries.clear()
                self._version = version
            if key in self._entries:
                self._entries.move_to_end(key)
                return True, self._entries[key]
        return False, None
