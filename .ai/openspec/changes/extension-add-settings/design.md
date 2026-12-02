# Design

Keep the raw assignments until the candidate extension supplies its manifest. Interpret
each value using the declared type, then validate the settings before committing the project
files together. A TOML date, time or non-finite number can be a string identifier. For those
ambiguous values, check the candidate manifest in a temporary installation before changing
the CLI environment.
