# BigQuery as a third warehouse

BigQuery itself should decide what each person reads, as Postgres and Snowflake do. It has no users or roles, so most of this design is about how a Vecten sign-in becomes someone BigQuery knows. [Proposal](proposal.md) · [Tasks](tasks.md)

## Not part of this change

- Using a person's own Google account and its existing BigQuery rights.
- Teams without a Google Cloud organization. [A pool in the project works too](spikes/BQ2.md), but Google documents that kind for software.
- Several environments in one BigQuery project.
- An MCP over BigQuery on the laptop.
- Row and column policies, reservations and loads through Cloud Storage.

## Choices

| Question | Choice | Why |
| --- | --- | --- |
| How people reach BigQuery | A workforce pool that trusts the MCP | [It works, and the job history names the person](spikes/BQ1.md) |
| The MCP's right to manage access | A custom role on single datasets | [It cannot read rows, but it can give itself access](spikes/BQ6.md), so it gets few datasets |
| Raw data | The role only where `access.groups` names a group | Admins can still grant raw data, and the rest stays out of the MCP's reach |
| Marts as views | Refused by a convention test | [A view needs access to the tables behind it](spikes/BQ9.md) |
| Read-only | A dry run that checks the statement type, and people who hold read rights only | [BigQuery has no read-only session](spikes/BQ5.md) |
| Datasets on `destroy` | Kept, unless `--delete-data` | As the Snowflake database is |
| Local builds | Real datasets that expire | [No emulator runs dbt or dlt](spikes/BQ7.md) |

## A question, step by step

1. Jane signs in to Vecten as today, by password, Google or Entra.
2. The MCP signs a token that says "`jane_doe`, in `finance`" and exchanges it at Google for an access token of 15 minutes.
3. It checks the statement by a dry run, then runs it as Jane, with a byte limit and the receipt as a label.
4. BigQuery reads the dataset's access list, finds `finance`, and answers or refuses.

### When access ends

| Change | Through the MCP | With a token that has left the MCP |
| --- | --- | --- |
| Person removed from a group, or disabled | The next question | Up to about 16 minutes |
| Group's grant revoked | Seconds, at times minutes | The same |
| Person's subject deleted from the pool | — | Under a minute |

Only an administrator of the pool can delete a subject. The MCP has no role there, because the role would let it change whom the pool trusts.

## Who creates what

| Object | Made by |
| --- | --- |
| The pool and its provider | An organization administrator, with the printed script |
| The right to run queries, for the pool's group `vecten` | The data project's owner, with the same script |
| The MCP's role and the loader's project binding | `bootstrap` on Google Cloud; elsewhere the script |
| Datasets, the loader's write access, the MCP's role on datasets | The BigQuery Terraform root |
| Groups' access | The MCP |

Terraform and the MCP both write a dataset's access list. Terraform therefore adds single entries and never manages the whole list, and the MCP writes with the version it read.

### Removing raw access

If `access.groups` is emptied while a group can still read the raw dataset, taking the MCP's role away first would leave a grant nobody manages. `deploy` stops and names the command that revokes it. The next deploy then takes the role away.

## Hosts outside Google Cloud

They have no Google identity, so the operator stores a credential for each component and one for Terraform. Runtime code does not ask which cloud it is on: it uses the credential if there is one and the host's identity otherwise.

## What stays open

- The MCP can give itself read access on the datasets it manages. The audit log shows it.
- Under `minimal` one host runs both components, so the MCP's identity can also read and write as the loader.
- BigQuery's own charges are not in `estimate`, and the byte limit covers neither dbt nor dlt.

## Compiler and packages

- The compiler writes some SQL as text for Postgres and Snowflake. [Three changes](spikes/BQ8.md) make every golden case valid.
- `dbt-bigquery` declares Python up to 3.13. [It builds on 3.14](spikes/BQ3.md), and so does `dbt-snowflake`, which declares the same range. The convention package needs two small changes.
- `dlt[bigquery]`, `dbt-bigquery` and `google-cloud-bigquery` join the platform package, and `google-cloud-bigquery` the MCP's.

## Still to prove while building

- **Google fetching the MCP's keys.** The experiment uploaded a key. The server's key rotates, so the pool must fetch the published set from the issuer's address.
- **dbt with the loader's rights.** The build ran as the project's owner.
- **The build inside the Airflow image.** The live build used the image's versions on macOS.
- **A separate job project.** The sandbox has one project.
- **How long the dry run takes**, since every question now waits for it.
- **The startup check**, which has to learn the server's own rights from Google.

## Risks

- **The organization requirement** turns away teams without one.
- **Hidden Snowflake assumptions.** Much code asked "Postgres or not". The warehouse kind is now checked exhaustively, so a missing BigQuery case fails.
- **Test costs.** Each query bills at least 10 MB per table. The fixture is small, its datasets expire, and the sandbox has a budget alert.
