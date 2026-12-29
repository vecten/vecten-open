# Does a reader of a view need access to the tables behind it?

Yes. BigQuery runs a view with the rights of the person who queries it, unlike Postgres. A throwaway script tested it on 22 December 2026 with two datasets and one account that was given READER on the second only, and removed them.

| The account queries | Result |
| --- | --- |
| A table in the granted dataset | Works, 14 s after the grant |
| A view there over a table in the other dataset | **Refused**, `403`, naming the table behind the view |
| The same view, after the other dataset authorized the view's dataset | Works, 12 s later |
| The table behind it | Still refused |

## What this means

The scaffold builds `staging` as views and `core` and `marts` as tables, so a grant on `marts` works by default. A mart changed to a view would be refused for everyone who does not also hold `core`.

Authorized datasets solve this, but not for raw data. If `raw_<source>` authorized `staging`, the MCP could reach it: the MCP sets access on `staging`, so it could give itself the right to create a view there that reads the raw tables.

So `core` and `marts` stay tables on BigQuery, checked by a convention test. A group that is granted `staging` also needs the raw datasets its views read.
