import pytest
from pager import paginate

def test_rejects_bad_page():
    with pytest.raises(ValueError):
        paginate([1, 2, 3], page=0)
