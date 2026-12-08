from textkit.slug import slugify

def test_basic():
    assert slugify("Hello, World!") == "hello-world"

def test_accents():
    assert slugify("Café Déjà Vu") == "cafe-deja-vu"
