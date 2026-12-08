import pytest
from numstats import median

def test_even():
    assert median([4, 1, 3, 2]) == 2.5

def test_empty():
    with pytest.raises(ValueError):
        median([])

def test_generator():
    assert median(x for x in [5, 1, 9]) == 5
