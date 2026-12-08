# Pagination skips the first page and miscounts pages
`paginate(list(range(25)), page=1, per_page=10)` returns items 10-19, but pages are documented as
1-based so page 1 should be items 0-9. Also `total_pages` is 2 for 25 items with 10 per page (should be 3),
so `has_next` is wrong on page 2. An empty list should report 1 page.
