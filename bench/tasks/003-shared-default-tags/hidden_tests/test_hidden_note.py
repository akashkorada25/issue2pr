from notes import Note

def test_independent_defaults():
    a = Note("a"); a.add_tag("home")
    b = Note("b")
    assert b.tags == []

def test_does_not_mutate_callers_list():
    mine = ["x"]
    n = Note("n", mine)
    n.add_tag("y")
    assert mine == ["x"]
    assert n.tags == ["x", "y"]
