# Extension services: outstanding live checks

These checks are still open after releases 0.1.1 to 0.2.1. The numbers refer to the
[original tasks and recorded results](tasks.md), where each partial run is recorded; section 8
of the tasks repeats 3.5, 4.8 and 4.10. Use the
[release runbook](../../../../../docs/releasing.md#the-releases-own-list) to record results.

- [ ] 1.3 live (Scaleway): `iptables -I DOCKER-USER -i <bridge> -d 169.254.169.254 -j DROP`
  blocks a container on that bridge and only it on the Scaleway Ubuntu image, and survives a
  Docker restart. Amazon Linux 2023 passed in 0.1.1rc2.
- [ ] 3.5 and 8.1 deploy (Scaleway): a service cannot obtain the instance role or the VM key,
  also while the VM reboots, and Airflow and the MCP server still read their secrets. AWS
  passed in 0.1.1rc2.
- [ ] 4.8 and 8.2 deploy (Scaleway minimal): the renewal timer's dry run
  (`certbot renew --dry-run`) covers `portal.<domain>`. AWS passed in full in 0.1.1rc2; the
  Scaleway record, certificate and public route passed in 0.1.2rc4.
- [ ] 4.10 and 8.4 deploy: apex binding (`@`) on a domain below its zone. AWS (record,
  certificate and gate) passed in 0.1.1rc2 and Scaleway (HTTPS with its own certificate) in
  0.1.2rc4. Whether the two partial runs together close it is the maintainer's call.
- [ ] 8.7 deploy, optional: a Teams bot template receives a Bot Framework message on its public
  route and posts a proactive message; a Slack bot verifies a signed Events API request. Needs a
  bot app.
