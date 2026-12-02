# Exit codes

Every `vecten` command exits with one of these codes. The set is stable within a minor
release. `vecten dbt <args>` forwards dbt's own exit code and is the one exception.

| Code | Name | Meaning |
|---|---|---|
| 0 | OK | The command did what was asked. |
| 1 | INTERNAL | An unexpected error inside vecten; please report it. |
| 2 | USAGE | Invalid input: an unknown key, a value outside the allowed set, a missing answer. |
| 3 | PREREQUISITE | A prerequisite is missing, or a dispatched GitHub run has no confirmed outcome. If the error includes `resume`, watch that run. |
| 4 | REFUSED | The command's preconditions are not met: not in a project, not bootstrapped, a changed cloud. |
| 5 | TOOL_FAILED | An external tool vecten ran exited with an error: docker compose, terraform, gh, dbt. |
| 6 | CONFIG | `vecten.toml` or `vecten-answers.yml` could not be parsed. |

If a watch ends while the run is waiting, queued, pending, requested or in progress, or
GitHub cannot return its conclusion, follow the existing run with the printed `resume`
command. A waiting run may need environment approval. A completed unsuccessful run exits 5.
For deploy and promote, `after_success` explains how to update the local project records.
Watching with `gh` alone leaves those records unchanged. Repeating deploy or promote starts
another workflow.

Back to the [docs index](README.md).
