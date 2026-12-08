# LRUCache evicts keys that were just read
With capacity 2: put a, put b, get a, put c -> `a` is evicted, but `a` was used most recently so `b`
should be evicted. Updating an existing key with put() should also count as a use.
