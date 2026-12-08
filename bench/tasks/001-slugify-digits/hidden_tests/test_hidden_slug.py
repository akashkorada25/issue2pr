from textkit.slug import slugify

def test_keeps_digits():
    assert slugify("Top 10 Python Tips") == "top-10-python-tips"

def test_version():
    assert slugify("Release v2.5") == "release-v2-5"

def test_custom_sep():
    assert slugify("Room 101", sep="_") == "room_101"
