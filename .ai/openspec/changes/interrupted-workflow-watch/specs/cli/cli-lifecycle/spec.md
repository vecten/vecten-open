## ADDED Requirements

### Requirement: Report the outcome of the GitHub workflow run

The CLI SHALL report a final workflow outcome only when GitHub reports the run completed and supplies its conclusion.

#### Scenario: The watch ends during an apply

- **WHEN** the watch exits and GitHub reports the run is in progress
- **THEN** the CLI exits with code 3 and prints the run URL and the command to resume watching it.
