## ADDED Requirements

### Requirement: Confirm the role named by the operator

When the CLI confirms a pending group binding, the server SHALL check the requested role matches the recorded role and verify its current warehouse grants before recording confirmation.

#### Scenario: The pending role has changed

- **WHEN** an administrator confirms a group binding and supplies a different role from the one currently recorded
- **THEN** the server refuses the request and leaves the binding unchanged.
