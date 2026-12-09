# Design

The CLI uses a role-specific confirmation operation. The server compares the supplied role with the pending binding under the same lock used to verify the warehouse grant and record confirmation. Administrators using the existing panel can still confirm a binding by group.
