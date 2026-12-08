from miniparse import parse

def test_simple():
    assert parse("name,age\nAda, 36\n") == [{"name": "Ada", "age": "36"}]

def test_empty():
    assert parse("") == []
