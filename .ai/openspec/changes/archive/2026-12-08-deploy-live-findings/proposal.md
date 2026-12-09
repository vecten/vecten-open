# Deploy findings from the 0.2.1rc1 live checks

The 0.2.1rc1 live checks found three deploy faults, recorded as issues #269, #270 and #271.

- On Azure, `init` of a state blob that does not exist yet writes an empty one under a lease
  that Terraform takes once, without the lock wait. A push's plan and `vecten deploy`
  initialising a new environment together collide, and one fails at once. Terraform's
  `-lock-timeout` does not reach this lease, so vecten runs the losing command again, as it
  already does for the S3 lock race.
- On Scaleway, a create the provider retried left several database instances of one name.
  vecten finds an instance by name and took the first, so deploy waited on a stuck duplicate,
  and `destroy` would have taken its final snapshot of an empty duplicate before destroying
  the real instance. vecten now refuses with exit 4, naming every instance's ID and status.
- A failed Terraform step drops every error line that may hold a secret. The filter dropped
  any line containing "private", so a failure about a private network showed no error at all.
  The filter now drops "private key" only, and the message says how many lines it withheld.
