import csv


def parse_line(line: str) -> list[str]:
    """Parse one line of CSV into fields (RFC 4180 quoting)."""
    row = next(csv.reader([line.rstrip("\n")], skipinitialspace=True), [])
    return [field.strip() for field in row]


def parse(text: str) -> list[dict[str, str]]:
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return []
    header = parse_line(lines[0])
    return [dict(zip(header, parse_line(l))) for l in lines[1:]]
