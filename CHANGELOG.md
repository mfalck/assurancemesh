# Changelog

## Unreleased

### Security

- CoreMesh is installed by address and checksum, not by its name, which anyone could take on PyPI.

### Added

- Controls with versions and version-aware framework references; implementations for a service, system or
  supplier (references to ContractMesh).
- Tests with method, period, population, sample and exceptions; assessments of design, implementation and
  operating effectiveness, apart and in order.
- Findings with closure evidence and recorded risk acceptances (internal, customer, regulatory).
- Assurance reports with type, period, opinion, scope, carve-outs, user entity controls and exceptions, and
  their review; evidence references.
- A status per control for ContractMesh and RiskMesh, an overview, a CSV export, an API with tokens and
  roles, a command line, and a hash-chained audit log (CoreMesh).
- The conclusion `INSUFFICIENT_EVIDENCE`; an implementation's environment, function, operator and assessor.
- The status of each implementation beside the control's, and which implementation a conclusion is about.
- Backup and restore of a SQLite database. A database from an earlier version gets the new columns when it is opened.
