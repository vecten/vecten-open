# Changelog fragments

A change a user would notice adds one file here, in the same pull request:
`<name>.<section>.md`, where `<name>` is short and unique (the branch name works) and
`<section>` is one of `added`, `changed`, `deprecated`, `removed`, `fixed` or `security`.
The file holds the entry as it will read in [CHANGELOG.md](../CHANGELOG.md), starting `- `:

```markdown
- `vecten status --json` prints the environment's state as JSON.
```

One file per pull request means two pull requests never conflict over the changelog. At release,
`make changelog VERSION=<version>` moves every fragment into the version's section and removes
the files; the unit suite fails a fragment it cannot read.

Until then the fragments here, not `[Unreleased]` in CHANGELOG.md, list what is coming in the
next release.
