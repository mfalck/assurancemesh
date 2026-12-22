# AssuranceMesh

Is a control designed to do what is needed, is it in place, and does it work over time? AssuranceMesh
keeps the controls, their implementations, the tests performed, assessments of each of the three
questions, findings, assurance reports (ISAE 3402, ISAE 3000, SOC, ISO 27001 certificates, penetration
tests) and references to evidence.

It is one of three programs that call each other over their APIs, with a shared library:

| Program | Owns |
|---|---|
| [ContractMesh](https://github.com/mfalck/contractmesh) | contracts, requirements, compliance, gaps, activities, suppliers, services, customers |
| **AssuranceMesh** | controls, their implementations, tests, assessments, findings and assurance reports |
| [RiskMesh](https://github.com/mfalck/riskmesh) | risks, a control's effect on them, and the calculations |
| [CoreMesh](https://github.com/mfalck/coremesh) (library) | audit chain, API tokens and roles, HTTP guards, correlation ids |

ContractMesh maps contractual requirements to these controls, and RiskMesh reads the controls, their tests, findings
and reports. AssuranceMesh works on its own and calls neither: a test checks that it imports nothing of them. How to run
them together: [CoreMesh's guide](https://github.com/mfalck/coremesh/blob/main/docs/running-together.md).

## What it will not do for you

- **Three questions, three conclusions.** Design, implementation and operating effectiveness are assessed
  apart, each `NOT_ASSESSED` until a person concludes. A documented control is not thereby implemented,
  and an implemented one not thereby effective. Operating effectiveness can only be concluded on tests
  or evidence, and after the implementation.
- **A test result is not a conclusion.** A failed test leaves the assessment as it was; the status shows
  it beside the assessment (`failed_tests_since`), so the reader sees that the conclusion may no longer
  hold.
- **A report shows nothing for a control it does not cover.** An assurance report is linked to controls
  by the person who reviewed it, with what it covers, the carve-outs, the controls the customer must have
  itself, and the exceptions.
- **A risk acceptance is recorded, not made.** A finding is accepted with who decided, when, until when,
  why, and whether internally, by the customer or by a regulator; the three are not inferred from each
  other.
- **History stays.** Tests, assessments and control descriptions are never changed; a new one is added.

## Install and start

```powershell
py -m pip install -e ".[dev]"
py -m assurancemesh.cli control add CTL-BACKUP-01 "Backup of customer data" --description "Backed up daily; a restore is tested each quarter." --ref "ISO/IEC 27001:2022:A.8.13"
py -m assurancemesh.cli control list
py -m assurancemesh.cli overview
py -m assurancemesh.cli token create contractmesh --role viewer
py -m assurancemesh.cli serve                         # http://127.0.0.1:8200/api/v1
```

The database is `assurancemesh.db` here (`ASSURANCEMESH_DB` for another, or PostgreSQL).

### The desktop program

```powershell
py -m pip install -e ".[gui]"
py -m assurancemesh.cli gui
```

The first line is run once, in this folder. The program is in Danish or English (`--language da`), and opens the same
database as the command line; its address is shown at the bottom left.

- **Controls:** search and filter, read a control with its history, and record a test, a conclusion, a finding, where it
  is in place, and a new description. A conclusion that may no longer hold is marked, with why.
- **Needs attention:** what is late, does not work or must be looked at again. Double-click a row to open it.
- **Findings:** their state and deadline, the evidence they are closed on, and accepted risks.
- **Reports and evidence:** register where they are kept, and record what a review found.

What a test or a report shows is never turned into a conclusion: the result and the conclusion start as not chosen or
not assessed. References to ContractMesh's services and suppliers are shown, and are recorded over the API.

Reports are not read from PDF, nor findings from Excel: RiskMesh can do both, but does not store them once AssuranceMesh
owns them. The command line adds and lists controls; everything can be recorded over the API.

## What other programs read

| Route | Gives |
|---|---|
| `GET /api/v1/controls/{id}/status` | the latest conclusion per dimension, with who and when, whether it was on the current description, failed tests since, the tests performed with their exceptions, and open findings by severity |
| `GET /api/v1/controls/status` | the same for every control, or with `?changed_since=` for those changed since then. ContractMesh reads this |
| `GET /api/v1/controls`, `/controls/{id}`, `/findings`, `/reports` | the controls with their versions, implementations and tests, the findings and the assurance reports. RiskMesh reads these (`riskmesh sync`) |

The exception rate is the exceptions over the items tested, and is `null` when no items were counted:
RiskMesh decides what it means for a risk.

## Backup and restore

```powershell
py -m assurancemesh.cli backup D:\backup\assurancemesh-2026-12-22.db
py -m assurancemesh.cli restore D:\backup\assurancemesh-2026-12-22.db --replace
```

A backup can be made while the program runs. It is checked, and never replaces a file. A restore checks it again, keeps
the database that was there beside the new one, and revokes every API token: one revoked since the backup would otherwise
be valid again. Backups are not encrypted. For PostgreSQL, use `pg_dump` and `pg_restore`.

## Security

As ContractMesh: a hash-chained audit log of every change and every refused request (`verify-audit`),
API tokens kept as hashes and with an expiry, roles on every route (deny by default), CoreMesh's HTTP
guards and correlation ids, and CSV exports that a spreadsheet does not run as formulas. See
[SECURITY.md](SECURITY.md). ContractMesh's
[security assessment](https://github.com/mfalck/contractmesh/blob/main/docs/security.md) covers both programs.

## Moving from RiskMesh

`assurancemesh import-riskmesh <export.json>` shows which controls, tests, findings and assurance reports a
RiskMesh export would add, and what stays in RiskMesh (a control's effect on risks, its cost and lifetime);
`--apply` adds them with RiskMesh's ids. No conclusion is made up: every dimension starts not assessed. Try it
on a copy of the database first.

## Licence

Apache-2.0.
