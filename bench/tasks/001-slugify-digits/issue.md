# slugify() removes numbers from titles
Blog post URLs are losing numbers. `slugify("Top 10 Python Tips")` returns `top-python-tips`
but should return `top-10-python-tips`. Same for `slugify("Release v2.5")` -> expected `release-v2-5`.
