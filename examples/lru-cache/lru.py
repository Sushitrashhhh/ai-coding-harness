"""Least-recently-used cache."""


class LRUCache:
    def __init__(self, capacity: int):
        raise NotImplementedError

    def get(self, key, default=None):
        """Return the value and mark the key as most recently used."""
        raise NotImplementedError

    def put(self, key, value) -> None:
        """Insert or update; evict the least recently used key when full."""
        raise NotImplementedError

    def __len__(self) -> int:
        raise NotImplementedError
