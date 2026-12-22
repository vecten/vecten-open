# What is the smallest role that manages access without reading rows?

Six permissions were enough. On 22 December 2026 a throwaway account with only this custom role listed datasets and tables, read schemas and descriptions, and read and set access on a dataset and a table:

- `bigquery.datasets.get`
- `bigquery.datasets.update`
- `bigquery.tables.list`
- `bigquery.tables.get`
- `bigquery.tables.getIamPolicy`
- `bigquery.tables.setIamPolicy`

BigQuery refused its attempts to read rows, run a query and delete a table. `bigquery.datasets.getIamPolicy` and `setIamPolicy` were not needed. Removing permissions from the six was not tried, so "smallest" means smallest tested. The role, the dataset and the account were removed.

## Granted on single datasets

The role also works when it is granted in a dataset's own access list instead of on the project. A second account held it on two datasets out of three:

| Action | The two datasets | The third |
| --- | --- | --- |
| Read and set access on the dataset and its table | Allowed | Refused, `403` |
| List tables and read a schema | Allowed | Refused |
| Set access on a table created after the grant | Allowed | Not tried |
| Read rows | Refused | Refused |
| Give itself READER | **Allowed** | Refused |

The account saw only its two datasets when it listed the project's, and could not create one. The grants had settled when checks ended after 115 s.

So the MCP can be given this role on chosen datasets only, and every other dataset stays out of its reach. The chosen datasets must exist before the grant, so the setup creates them rather than leaving that to the first dbt build. A dataset that is deleted and created again needs the grant again.

## Raw schema grants

The [access control specification](../../../specs/mcp/access-control/spec.md) lets an admin grant a group `raw_<source>` and revoke it, and each connector's `access.groups` seeds such grants. The MCP can apply them on BigQuery only where it holds this role. Leaving every raw dataset out would therefore break that requirement.

The decision: the MCP gets the role on `raw_<source>` only when that connector's `access.groups` names a group. Every other raw dataset stays out of its reach, and granting one is refused with a message that says what to change. On the raw datasets that are listed, the limit below applies.

## The limit of this role

**An account that sets access can grant itself access.** The account gave itself READER on the dataset and then read the rows. Granting the role on single datasets limits this to those datasets. The role stops accidental reads and shows deliberate ones in the audit log, but it does not stop a compromised MCP from reading data. The operator documentation must say so.

A deleted custom role keeps its ID reserved, so the setup script must restore the role instead of creating it again.
