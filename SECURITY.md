# Security policy

SystemRevive runs as root on machines that may hold sensitive data, and it ships
a Secure Boot chain. Please report vulnerabilities privately through the
repository's security advisory feature rather than in public issues.

In scope:
- Anything that lets the AI or an input file cause actions outside the playbook catalog
- Secrets (BitLocker or LUKS keys) written to disk or logs
- Boot chain problems (outdated shim/GRUB SBAT levels, unsigned code reachable under Secure Boot)
- Writes to a target disk without the required backup or consent
