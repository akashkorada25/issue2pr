# Tags added to one note show up on other notes
```python
a = Note("groceries"); a.add_tag("home")
b = Note("standup")
print(b.tags)  # ['home']  <- expected []
```
Passing your own list should also not be mutated by add_tag.
