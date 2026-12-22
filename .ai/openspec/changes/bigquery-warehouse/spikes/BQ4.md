# Can dlt load into BigQuery without a staging bucket, and with which roles?

Yes. On 22 December 2026, dlt 1.31.0 on Python 3.14.4 ran append, merge and replace loads into an EU dataset with no staging bucket. Each result held the expected rows.

A throwaway script loaded two batches per mode, first with the sandbox owner's application default credentials and then as a throwaway loader account.

## The loader's roles

| Setup | Append | Replace | Merge |
| --- | --- | --- | --- |
| Job User on the project, WRITER on `raw_<source>` | Pass | Pass | **Fails**: `403`, no `bigquery.datasets.create` |
| The same, and WRITER on `raw_<source>_staging` | Pass | Pass | Pass |
| Job User only, no dataset made in advance | Fails, `403` | Not reached | Not reached |

Merge needs a second dataset, because dlt loads the new rows into `<dataset>_staging` first. If that dataset exists, the loader needs no permission to create datasets.

## What this changes

1. **Create two datasets per source**, `raw_<source>` and `raw_<source>_staging`, and give the loader WRITER on both. The alternative is `bigquery.datasets.create` on the project, which is wider.
2. **Use default credentials.** dlt refuses google-auth's impersonated credentials object. The test passed the impersonated account's token as plain OAuth credentials, so the minimal-role run did not go through default credentials. The owner run did.
3. The optional BigQuery Storage client is not installed. dlt warns about it when it reads data back, and loads do not need it.
