from cachelib import LRUCache

def test_capacity():
    c = LRUCache(2)
    for k in "abc":
        c.put(k, k)
    assert len(c) == 2 and "a" not in c
