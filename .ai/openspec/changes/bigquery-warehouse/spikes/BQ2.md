# Does a workload identity pool in the project serve people as well as a workforce pool?

It works, with no organization role. On 22 December 2026 the BQ1 experiment ran again with a workload identity pool that lives in the project. The same two test people exchanged a test-signed token and queried BigQuery as themselves: the group member read the table and the non-member was refused.

The test reused BQ1's script and removed the pool, the bindings and the dataset.

## Differences from BQ1

| | Workforce pool (BQ1) | Workload pool (BQ2) |
| --- | --- | --- |
| Where it lives | The organization | The project |
| Role needed to create it | Workforce Pool Admin on the organization | A project role |
| Exchange names a `userProject` | Yes | No |
| Access token lifetime | 898 s, the pool's session | 297 s, the rest of the ID token's life |
| Principal in the job history | `.../locations/global/workforcePools/<pool>/subject/<person>` | `.../projects/<number>/locations/global/workloadIdentityPools/<pool>/subject/<person>` |
| `user_email` | Empty | Empty |
| New project roles worked after | 35 s and 47 s | 56 s |
| Dataset grant worked after | 12.6 s, then 1.5 s | 12 s, then 1 s |
| Dataset revoke worked after | 12.9 s, then 13.1 s | 12.4 s, then 23.4 s |

The timings are single runs. A project role that had worked for almost two minutes was refused once and then worked again, as in BQ1.

The audit log records both kinds the same way. Each query's entry carries the person in `authenticationInfo.principalSubject`, and `principalEmail` is empty. Refused queries are logged too, with status code 7.

## What this means

Route B is technically available to a customer who cannot get an organization role, or whose project belongs to no organization. Google documents workload pools for software, not people, so choosing it is a policy question and not a technical one. The two routes differ only in setup, the exchange request and the principal's prefix.
