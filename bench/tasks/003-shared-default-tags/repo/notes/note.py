class Note:
    def __init__(self, title: str, tags: list[str] = []):
        self.title = title
        self.tags = tags

    def add_tag(self, tag: str) -> None:
        tag = tag.strip().lower()
        if tag and tag not in self.tags:
            self.tags.append(tag)
