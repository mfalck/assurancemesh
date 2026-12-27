# What is implemented

As of 26 December 2026. "Done" means that a test shows it. What comes next, for all the Mesh programs, is in
[the shared roadmap](https://github.com/mfalck/coremesh/blob/main/ROADMAP.md).

## Done

| What | Shown by |
|---|---|
| Controls, whose description gets a new version when it changes | `test_assurance.py` |
| Design, implementation and operation concluded apart, on tests or evidence | `test_the_three_dimensions_are_concluded_apart_and_in_order` |
| Where a control is in place, each place with a status of its own | `test_each_implementation_has_its_own_status` |
| What was changed about a place, why, who and when | `test_implementation_history.py` |
| Tests, conclusions and descriptions stay as they were | `test_what_was_tested_and_concluded_stays_as_it_was` |
| Periods without proof that a control ran | `test_periods.py` |
| Findings: closed on evidence, a risk acceptance with who, until when and why | `test_findings_close_with_evidence_and_acceptance_is_recorded_not_made` |
| Evidence: every review kept, a wrong reference corrected with a reason | `test_evidence_history.py` |
| Control objectives: a measurable target, measurements, and a conclusion only a person makes | `test_objectives.py` |
| Tasks for findings: steps, deadlines, and approval of one version by someone else | `test_tasks.py` |
| Policies: versions, approval by someone else, review dates | `test_policies.py` |
| Exceptions from a policy: approved by someone else, limited in time | `test_policies.py` |
| Vulnerability scans from CSV and Excel, followed from scan to scan | `test_scans.py`, with made-up files in the scanners' formats |
| Rules worked out from what is recorded: met, not met or unknown, with why, and the kept answers | `test_rules.py` |
| Controls and findings from Excel | `test_import_controls.py`, `test_import_findings.py` |
| Assurance reports (ISAE 3402, ISAE 3000, SOC) read from PDF into a draft | `test_import_report.py` |
| Moving from RiskMesh, and RiskMesh reading it back | `test_import_riskmesh.py`; `test_round_trip.py`, which needs the other programs and is skipped in CI |
| Single sign-on and session tokens | `test_sso.py`, against a simulated provider |
| Backup and restore, for SQLite | `test_backup_and_status.py` |
| The desktop program, in Danish and English | `test_gui.py` |
| No dependence on ContractMesh or RiskMesh | `test_assurancemesh_does_not_depend_on_contractmesh_or_riskmesh` |

## Partly done, or not

| What | State |
|---|---|
| Measurements of a control objective from another system | Not fetched: recorded by hand or sent over the API. A rule shows when they stop coming |
| Vulnerability scans fetched from a scanner | Not built: a file, or a list over the API |
| An accepted risk on a single vulnerability | Not built: it keeps counting in the rule |
| Reminders by e-mail or chat | Not built. *Needs attention*, `task list --days` and `overview` show them |
| Evidence for one of several places | Not possible: evidence counts for every place the control is in |
| References to services and suppliers | Shown in the desktop program, recorded over the API; a report read from PDF gets its supplier in the form |
| Files over the API | Not built, on purpose: Excel and PDF are read on the user's own computer |
| Users with a password | Not built: API tokens and single sign-on |
| PostgreSQL | Can be used, but the tests run on SQLite only. ContractMesh's run on both |
| Encryption of the database and backups | Not built: use disk encryption |
| Scanned PDFs | Refused: there is no text to read |

Security as a whole is assessed in [ContractMesh's notes](https://github.com/mfalck/contractmesh/blob/main/docs/security.md),
which cover both programs.
