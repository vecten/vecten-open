# How do BigQuery's limits, cancellation and typed parameters behave?

All five parts of the pass condition hold, but the errors do not look as expected: BigQuery reports the byte limit as an internal server error. A throwaway script ran on 22 December 2026 with the Python client.

## Results

| Question | Result |
| --- | --- |
| Query over `maximum_bytes_billed` | Fails with HTTP `500`, `InternalServerError`, reason `bytesBilledLimitExceeded`. The message names the bytes required. Nothing billed |
| Does `LIMIT` lower the bytes? | No |
| Does a filter on the partition column? | Yes |
| `result(timeout=5)` | Returned after 11.7 s, with the job still running |
| Cancelling that job | Took 2.5 s; reason `stopped`, nothing billed |
| `job_timeout_ms=5000` | BigQuery stopped the job after about 16 s, HTTP `499`, reason `stopped` |
| Positional typed parameters | Work, including a NULL string |
| Text such as `2026-01-01T10:00:00` compared with a DATE column | Passes the dry run, **fails when run**: "Invalid date" |
| The same with a time zone, compared with a TIMESTAMP column | Works |
| `DELETE` run as an account with write access | Runs. The job's statement type says `DELETE` |
| Job ID, statement type and bytes | Readable on the job |
| Labels | Found in `INFORMATION_SCHEMA.JOBS` |

## What this changes

1. **Map errors by reason, not by status code.** `bytesBilledLimitExceeded` must become the "too large" answer, and must not be retried as a server failure.
2. **Cancel explicitly after a client timeout.** The client giving up does not stop the job. `job_timeout_ms` is a second line of defence, and it overshoots.
3. **Check the statement type from a dry run before running.** Without it, only the reader's permissions keep a query read-only.
4. **Convert date bounds to the column's type before binding.** A dry run does not catch a wrong value.
5. A query against a missing table did not appear in the job history query, so the audit trail should not rely on that view for every failure. The delay before a job appears there was not measured.
