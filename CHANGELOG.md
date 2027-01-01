# Changelog

## Unreleased

### Corrected

- A text in a CSV file cannot become a formula in a spreadsheet that separates with `;`, as Danish Excel does (CoreMesh
  0.2.1).
- A test keeps how its sample was chosen: at random or by judgement, the tolerable share, the confidence, the exceptions
  expected and the list it was picked from. The form says what the sample shows with those figures. A test with nothing
  tested cannot have passed. **Over the API too.**
- A rule about reports does not accept a type 1 report, and names reservations, exceptions, what the report leaves out and a
  bridge letter. A bridge letter is recorded with the review, and never counts as the auditor's. **A rule's answer can
  change.**
- Every review of a report is kept and shown (`GET /reports/{id}/history`). What a report expects of us has an id
  (`user_entity_refs`), so that a link to it survives a corrected wording.
- The list of controls has the day it was made, the places, the period, the last test, what a conclusion rests on that is
  weak, and the missing periods. The status has the missing periods too, and ContractMesh reads them.
- An approval says when both sides were recorded from the same login.
- Others who save while a large scan is stored wait instead of getting an error, and the API answers 503 when it takes too
  long.

- That a control works can no longer be concluded on a test that was not performed, that was of its design or its
  implementation, or that was made in another place. A basis that may not carry the conclusion is shown beside it and under
  *Needs attention*: a failed test, evidence that is not reviewed, not sufficient, expired or not linked to the control, no
  period, or a period that is not covered (`weak_basis`). The conclusion itself stays.
- How often a control runs, once said, and whether it is in use are only changed with a reason, and the control shows the
  changes: they decide which periods lack proof. **Over the API it needs `X-Change-Reason`.** The control also says when
  evidence that counts for a period has not been reviewed.
- A finding is only made less severe, or found later, with a reason (over the API `X-Change-Reason`), and shows the changes.
  Evidence that a review found not sufficient does not close it.
- Tests, conclusions and decisions with an earlier day show the day they were recorded. A decision on a policy or an
  exception from more than a month ago needs a comment. `audit-log` shows who recorded what, when and why.
- The rules about proof, tests and reports: proof from one place does not hide that another has none, a place that only an
  old test is about is said, and so is a supplier without a report when others have one. **A rule's answer can change.**
- A control in several places is as its worst place: one concluded to work at one supplier no longer hides one that does
  not at another. The status also names the places nobody has assessed (`not_assessed_in`), and ContractMesh reads the
  same. **A control's conclusion can change without anyone assessing it.**
- A host that had open vulnerabilities and is not in a complete scan leaves the rules about vulnerabilities unknown until it
  is seen again or someone confirms that it is gone. So does a scan with nothing in it. *Confirm what is gone…*,
  `scan confirm` and `POST /scan-sources/{source}/confirm`. A large drop on a host is asked about. It holds for scans
  imported from now on.
- `complete` over the API must be true or false: `"false"` as text counted as true, and everything became fixed.
- The rules about tests and reports: a place in use without a test is said, a place no longer used does not count, and one
  supplier's report does not hide another's.
- What has happened cannot be dated in the future: a test, a measurement, a conclusion, a finding, a report's issue, a
  review and an accepted risk. The period of a test or measurement ends at the latest the day it was done.
- A failed test that was performed before the conclusion but recorded after it counts among the tests that failed since,
  unless it is from before the period the conclusion is about or before all the tests it rests on.
- A control's status names its open high and critical findings (`severe_findings`), for the control and each place, so
  that ContractMesh can tell a new one from an old.
- `verify-audit`, and the check of a backup, also compare the records with the log, so that one changed, added or removed
  in the database itself shows.

### Added

- **CSV files that open in columns in a Danish Excel**, separated with `;` and with `1234,5` (CoreMesh 0.2.3): `export
  --danish-excel` on the command line, `?danish_excel=true` in the API. Without it the files are as before.
- A control's status says how often it runs and the last day there is proof for that it did (`frequency`, `proven_until`).
  RiskMesh asks for recent proof of a control that runs often before its effect counts.
- How many items to test in a control: the test form says how many are needed, from the population, and what the sample
  shows of them all when it is recorded, e.g. "at most 4.9% are wrong" after 60 without exceptions. Also with
  `assurancemesh sample` and over the API (`/sample-size`, `/sample-result`), for another tolerable share or confidence.
  It chooses no result and changes no conclusion.
- Vulnerability scans: an export from any scanner, as CSV or Excel, is followed from scan to scan, with how long each
  vulnerability has been open. A new kind of rule answers whether they are fixed in time, and is unknown when the scan is
  too old or not complete, or when nothing says how old a vulnerability is. On the new *Vulnerability scans* page, with
  `scan import`, `scan list` and `scan status`, and over the API (`/scans`, `/scan-sources`).
- Rules that are checked automatically, such as "no critical finding open for more than 14 days": about findings, proof,
  tests, assurance reports and the measurements of a control objective. A rule is met, not met or unknown, says why, and is
  unknown when what would show it is missing or too old. It changes no conclusion. New limits are a version with a reason,
  and the answers can be kept each day (`rule check`). On the new *Rules* page, under *Needs attention*, over the API
  (`/rules`, `/rule-checks`) and with `rule list` and `rule status`. The new tables are made when a database from before is
  opened.
- Policies: what is required and where the text is kept, who is responsible, the control objectives and controls it
  concerns, and its versions. A version is in force when someone else than its author has approved it and said when it is
  to be reviewed next; the earlier one is in force until then. On the new *Policies* page, over the API (`/policies`)
  and with `policy list` and `policy status`.
- Exceptions from a policy: what is departed from, where, why and until when. Someone else than the one who asked
  approves it. It lapses after its last day; more time is a new exception. It changes no conclusion. On the new *Policy
  exceptions* page, over the API (`/exceptions`) and with `policy exceptions`. The new tables are made when a database
  from before is opened.
- *Needs attention* also shows policies that wait for approval, were sent back or are to be reviewed, and exceptions that
  wait, end soon, have lapsed or were given under an earlier version.
- Tasks for findings: numbered steps with a deadline and who is responsible. Someone else than the one who did a task
  approves it, or sends it back. An approval is of one version and is kept with what that version said; a change
  afterwards needs a new one. An approved task changes neither the finding nor a conclusion. On the new *Tasks* page, over
  the API (`/tasks`) and with `task list`. The new tables are made when a database from before is opened.
- *Needs attention* also shows findings that are due soon, and tasks that are late, due soon or waiting for approval.
- Control objectives: from provisions (DORA, NIS2, ISO 27001) to a target that can be measured, with who is responsible, the
  controls that serve it, measurements with their evidence, and a person's conclusion. Nothing makes an objective met by
  itself; what later speaks against the conclusion is shown beside it and under *Needs attention*. In the desktop program,
  over the API (`/objectives`) and with `objective list` and `objective status`. The new tables are made when a database
  from before is opened.
- Where a control is in place shows each change of it: what it was and became, why, who and when, also changes made before
  this (`GET /implementations/{id}/changes`). Changing whether it is in place, or since when, needs a reason once it has
  been implemented (over the API: `X-Change-Reason`).
- Sign-ins are in the audit log as `SIGN_IN`, with the caller's address: each sign-in with the identity provider,
  and the first use of an API token or session from an address in a day (or since `serve` started).

### Changed

- uvicorn must be at least 0.54.0, psycopg 3.3.11 and PySide6 6.12.1. Older ones were accepted, but not tested.
  Install again after updating (`pip install -e`).
- The desktop program opens on *Needs attention*.

- The desktop program starts in English until another language is chosen, as RiskMesh does; before, it followed the
  computer's language. A language that was chosen is kept.
- Single sign-on is CoreMesh 0.2's `coremesh.sso` instead of AssuranceMesh's own copy; settings, routes and session
  tokens are as before. CoreMesh is now `coremesh[sql,http,oidc,sso]` 0.2.0.

- Single sign-on with OpenID Connect (`ASSURANCEMESH_OIDC_*`), with the identity provider RiskMesh and
  ContractMesh use: a person is `issuer|subject` in the audit log, gets the role their claims map to, and a
  session token (`ams_`) of 8 hours. Someone the map gives no role is refused, and the refusal is logged.
- A control can run half-yearly. Its half-years (from January and from July) without proof are shown, as months, quarters
  and years are. The Excel import knows "halvårlig", "semi-annual" and the like.
- Changing or removing a finding's deadline needs a reason (over the API: `X-Change-Reason`). The finding shows each
  change with what the deadline was, why, who and when, also changes made before this (`GET /findings/{id}/deadlines`).

### Security

- A database password is hidden in more cases when an address is shown (CoreMesh 0.2.2).
- CoreMesh is installed by address and checksum, not by its name, which anyone could take on PyPI.

### Fixed

- Moving from RiskMesh keeps a control's type. Corrective and directive controls became preventive. **Check the type of
  controls that were moved before this**: RiskMesh now takes it from here.
- A control that is in place and lacks proof for no period can be opened in the desktop program again. It showed only an
  error ("zip() argument 2 is longer than argument 1").
- The test that every API route names its role checked no route with FastAPI 0.165, which keeps included
  routers nested; it now finds them, and fails if it finds fewer than 20.
- A test that failed the same day as the assessment, and was recorded after it, is counted as failed since. Only tests
  from the day after were, so ContractMesh was not told.
- Moving from RiskMesh keeps a control's references to every framework (CIS Controls, GDPR, an internal policy ...). Only
  those to ISO/IEC 27001 were moved, without saying so, and RiskMesh's next sync then removed the others there too. The
  numbers of ISO/IEC 27001:2013 are no longer said to be of 2022.
- Assurance reports from PDF: the Danish "manglende konklusion" is read as a disclaimer, also when the report says "efter
  vores opfattelse". A clean report whose auditor expresses no opinion on a part is marked as unsure, with a note to check
  it, and "no exceptions noted, though one was late" is left for a person to read.

### Added

- `import-riskmesh` moves who did a control test, its method, dimension, sample and exceptions, and its notes say what
  stays in RiskMesh.
- A desktop program (`assurancemesh gui`, the `gui` extra) in Danish and English: controls with their history, tests and
  conclusions, what needs attention, findings, assurance reports and evidence.
- Controls from an Excel workbook (`assurancemesh control import`, and in the desktop program): first what each row would
  become, then all or none. Nothing is concluded from the workbook.
- Findings from an Excel workbook (`assurancemesh finding import`, and in the desktop program). What a list says is
  closed is stored as remedied until someone names the evidence.
- Assurance reports from PDF (`assurancemesh report read` and `report import`, and "From PDF…" in the desktop program; the
  `pdf` extra): a draft that a person corrects before it is stored, with a finding for each exception.
- `assurancemesh finding list` and `report list`.
- Periods without proof that a recurring control ran: the finished months, quarters or years since it was implemented that
  neither evidence nor a performed test covers, for each place it is implemented. In the overview, the API and the desktop
  program, on the attention page and on the control. A missing period is to be looked into, and changes no conclusion.
- Evidence that expires soon, beside the evidence that has expired.
- The history of evidence: every review is kept with what it looked at, and a wrong reference, period or control is
  corrected with a reason, without losing what it was (`GET /evidence/{id}`, `POST /evidence/{id}/correct`, and in the
  desktop program). Evidence corrected after its review is marked. A review from before this version becomes the first.
  Evidence whose period ends before it starts is refused.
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
