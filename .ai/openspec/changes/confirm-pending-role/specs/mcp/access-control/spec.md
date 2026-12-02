## ADDED Requirements

### Requirement: Confirm the role named by the operator

When the CLI confirms a pending group binding, the server SHALL check the requested role matches the recorded role and verify its current warehouse grants before recording confirmation.

#### Scenario: The pending role has changed

- **WHEN** an administrator confirms a group binding and supplies a different role from the one currently recorded
- **THEN** the server refuses the request and leaves the binding unchanged.

#### Scenario: Confirm before binding

- **WHEN** an administrator confirms a named role before creating its binding
- **THEN** the server refuses and names the bind command to run first.

#### Scenario: The warehouse takes time to check the binding

- **WHEN** the CLI waits for a bind or confirmation response
- **THEN** it allows five minutes for the read while the API continues serving other requests
- **AND** if the read times out, it directs the operator to list groups in that environment
  to check whether the server completed the request.

#### Scenario: Other administration during a binding check

- **WHEN** an administrator grants, revokes or changes a group while a binding check is waiting
  on the warehouse
- **THEN** that request waits for the check to finish, and the server keeps answering every
  other request meanwhile.
