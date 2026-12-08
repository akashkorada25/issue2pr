from cachelib import LRUCache

def test_get_refreshes():
    c = LRUCache(2)
    c.put("a", 1); c.put("b", 2)
    assert c.get("a") == 1
    c.put("c", 3)
    assert "a" in c and "b" not in c

def test_put_existing_refreshes():
    c = LRUCache(2)
    c.put("a", 1); c.put("b", 2); c.put("a", 10)
    c.put("c", 3)
    assert c.get("a") == 10 and "b" not in c

def test_missing_default():
    assert LRUCache(1).get("nope", 42) == 42
