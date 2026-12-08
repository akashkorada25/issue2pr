import pytest
from timeparse import parse_duration

def test_h_m():
    assert parse_duration("1h30m") == 5400

def test_invalid():
    with pytest.raises(ValueError):
        parse_duration("abc")
