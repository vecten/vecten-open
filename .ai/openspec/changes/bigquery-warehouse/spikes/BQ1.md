# Can people reach BigQuery through workforce identity federation, with Vecten as the identity provider?

Yes. On 22 December 2026, two test people without Google accounts exchanged a token signed by a throwaway test key for a Google access token and ran BigQuery queries as themselves. Access followed the group in the token: the member read the table, and BigQuery refused the non-member. BQ1 meets its pass condition, so route A of the design holds and route B is not needed.

A throwaway script ran in the sandbox project as the live-check account, which holds Owner on the project and Workforce Pool Admin on the organization. It removed the dataset, the bindings and the pool afterwards.

## What was set up

- A workforce pool with a session of 900 seconds, the shortest Google allows.
- An OIDC provider with an uploaded public key and an issuer URL that does not exist, so Google does not fetch keys from the MCP.
- Job User and Service Usage Consumer on the project for the pool's group `vecten`.
- READER on one EU dataset for the pool's group `analyst`.

The exchange must name the project number as `userProject` in its options. The access token it returned lasted 898 seconds.

## Results

| Question | Result |
| --- | --- |
| Does the exchange return an access token? | Yes, `200` |
| Does a query run as the subject? | Yes |
| Is a group member admitted by the dataset entry? | Yes, and the total was right (18) |
| Is a non-member refused? | Yes, `403 accessDenied`, and never admitted |
| What does the job record? | `principal_subject` is `principal://iam.googleapis.com/locations/global/workforcePools/<pool>/subject/<person>`. `user_email` is empty |
| How long until new project roles worked? | 35 s and 47 s |
| How long until a dataset grant worked? | 12.6 s, then 1.5 s |
| How long until a dataset revoke worked? | 12.9 s, then 13.1 s |
| Is a deleted subject refused? | Yes, within 0.5 s: "The subject extracted from the incoming token is deleted" |
| Can a deleted subject be restored? | Yes, and it was accepted 4 s later |
| Can a deleted provider's or pool's name be reused? | No, `409`. The name stays taken for 30 days. `undelete` restores it at once with its configuration |
| Is a grant on one pool enough? | Yes, once the pool exists. That account edited its pool and listed its providers, but could not list the organization's pools or create one |

### Tokens issued before a removal

A Google token keeps the groups it was issued with. A second run took two members of `analyst`, removed one from the group and deleted the other's subject from the pool, and kept using the tokens they already had:

| Change | A token issued afterwards | The token they already had |
| --- | --- | --- |
| Removed from the group | Refused at once, `403` | Read the table until about 16 minutes after it was issued. Its stated life was 898 s |
| Subject deleted from the pool | Not tried in this run | Worked 1 s later, refused with `401` by 43 s |

Removing the group's own grant on a dataset does not wait for tokens: the revoke times in the first table were measured with a token issued before the revoke.

The timings are single runs in one project. Google documents longer delays, so tests and the operator documentation should keep the wait the plan sets.

## What this changes

1. **Audit by `principal_subject`.** `user_email` is empty for federated people, so anything that reads the job history must use the subject.
2. **Send a minimal public key.** Google refused the key as PyJWT exports it ("Invalid JWKs") and accepted it with only `kty`, `n`, `e`, `kid`, `alg` and `use`. The export also carries `key_ops`, which is the likely cause; it was not tested alone.
3. **Wait for several successes in a row.** New project roles worked, failed again once, then settled. One success does not prove that a grant is in place.
4. **Restore, do not re-create.** The setup script must `undelete` a deleted pool or provider of its own name.
5. **The organization role is needed only to create the pool.** An administrator can create the pool, grant Workforce Pool Admin on it, and hold the wider role no longer.
6. **Deleting a subject blocks that person's name for 30 days.** Adding the same person again must restore the subject, or every sign-in fails. Use it only to cut someone off.
7. **Removal from a group takes up to about 16 minutes to end access.** The specification must state this window. The MCP can shorten it for queries that go through it, by dropping the person's Google token when their groups change. A token that has left the MCP lasts until it expires. To end access sooner, delete the subject.
