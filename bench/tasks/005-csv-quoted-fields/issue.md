# parse() splits quoted fields that contain commas
Importing contacts fails for rows like `"Doe, Jane",jane@example.com`: the name is split into two
columns and the email ends up under the wrong header. Quoted fields (including escaped `""` quotes)
should be handled per RFC 4180. Whitespace around unquoted fields should still be stripped.
