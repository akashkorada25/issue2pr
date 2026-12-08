import pytest
from timeparse import parse_duration

@pytest.mark.parametrize("text,secs", [("2h", 7200), ("45m", 2700), ("90s", 90), ("1h5s", 3605),
                                       ("1h2m3s", 3723), (" 10M ", 600), ("0s", 0)])
def test_valid(text, secs):
    assert parse_duration(text) == secs

@pytest.mark.parametrize("text", ["", "abc", "5", "1m2h", "1h1h", "h"])
def test_invalid(text):
    with pytest.raises(ValueError):
        parse_duration(text)
