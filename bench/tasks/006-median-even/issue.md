# median() is wrong for an even number of values and crashes on empty input
`median([1, 2, 3, 4])` returns 3 but should be 2.5. `median([])` raises IndexError; it should raise
`ValueError` like `mean()` does.
