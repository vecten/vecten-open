## ADDED Requirements

### Requirement: The mcp_apps setting

The settings operations SHALL include `mcp_apps`, a boolean defaulting to `false`, readable
with `read_settings` and settable with `POST /api/admin/settings/set`. A change SHALL take
effect for tool and resource lists requested after it, and SHALL be an access event.

#### Scenario: Admin turns apps on

- **WHEN** an admin posts `{"key":"mcp_apps","value":true}`
- **THEN** `read_settings` reports `mcp_apps: true` and an access event records the change

#### Scenario: Invalid value

- **WHEN** an admin posts `{"key":"mcp_apps","value":"yes"}`
- **THEN** the call is refused naming the key and the value, and the setting is unchanged
