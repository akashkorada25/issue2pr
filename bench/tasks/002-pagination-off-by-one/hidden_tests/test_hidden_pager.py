from pager import paginate

def test_first_page():
    assert paginate(list(range(25)), 1, 10).items == list(range(10))

def test_last_page():
    p = paginate(list(range(25)), 3, 10)
    assert p.items == [20, 21, 22, 23, 24]
    assert p.has_next is False

def test_total_pages_rounds_up():
    assert paginate(list(range(25)), 1, 10).total_pages == 3
    assert paginate(list(range(20)), 1, 10).total_pages == 2

def test_has_next_middle():
    assert paginate(list(range(25)), 2, 10).has_next is True

def test_empty():
    assert paginate([], 1, 10).total_pages == 1
