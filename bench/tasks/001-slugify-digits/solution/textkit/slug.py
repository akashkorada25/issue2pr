import re
import unicodedata


def slugify(text: str, sep: str = "-") -> str:
    """Turn arbitrary text into a URL-friendly slug."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", sep, text.lower())
    return text.strip(sep)
