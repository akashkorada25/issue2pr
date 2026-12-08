from miniparse import parse, parse_line

def test_quoted_comma():
    rows = parse('name,email\n"Doe, Jane",jane@example.com\n')
    assert rows == [{"name": "Doe, Jane", "email": "jane@example.com"}]

def test_escaped_quote():
    assert parse_line('"say ""hi""",x') == ['say "hi"', "x"]

def test_strip_unquoted():
    assert parse_line(" a , b ") == ["a", "b"]
