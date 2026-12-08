from notes import Note

def test_add_tag_normalises():
    n = Note("x", ["a"])
    n.add_tag("  B ")
    assert n.tags == ["a", "b"]
