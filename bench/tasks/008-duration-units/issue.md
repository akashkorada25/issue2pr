# Support any combination of h/m/s in parse_duration
`parse_duration("1h30m")` works, but `"2h"`, `"45m"`, `"90s"` and `"1h5s"` raise ValueError.
Units must appear in h, m, s order, each at most once, case-insensitive, and at least one unit is
required. Invalid input such as `""`, `"abc"`, `"5"` or `"1m2h"` should still raise ValueError.
