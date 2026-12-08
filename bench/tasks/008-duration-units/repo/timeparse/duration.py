import re

_PATTERN = re.compile(r"^(\d+)h(\d+)m$")


def parse_duration(text: str) -> int:
    """Parse a duration like '1h30m' into seconds."""
    m = _PATTERN.match(text.strip())
    if not m:
        raise ValueError(f"invalid duration: {text!r}")
    hours, minutes = int(m.group(1)), int(m.group(2))
    return hours * 3600 + minutes * 60
