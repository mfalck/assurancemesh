# AssuranceMesh

Is a control designed to do what is needed, is it in place, and does it work over time? AssuranceMesh
keeps the policies and control objectives they serve, the controls, their implementations, the tests performed, assessments of each of the three
questions, findings, assurance reports (ISAE 3402, ISAE 3000, SOC, ISO 27001 certificates, penetration
tests) and references to evidence.

It is one of three programs that call each other over their APIs, with a shared library:

| Program | Owns |
|---|---|
| [ContractMesh](https://github.com/mfalck/contractmesh) | contracts, requirements, compliance, gaps, activities, suppliers, services, customers |
| **AssuranceMesh** | policies with their exceptions, control objectives, rules, controls, their implementations, tests, assessments, findings with their tasks, and assurance reports |
| [RiskMesh](https://github.com/mfalck/riskmesh) | risks, a control's effect on them, and the calculations |
| [CoreMesh](https://github.com/mfalck/coremesh) (library) | audit chain, API tokens and roles, HTTP guards, correlation ids |

ContractMesh maps contractual requirements to these controls, and RiskMesh reads the controls, their tests, findings
and reports. AssuranceMesh works on its own and calls neither: a test checks that it imports nothing of them. How to run
them together: [CoreMesh's guide](https://github.com/mfalck/coremesh/blob/main/docs/running-together.md). What is built, and what is not, is in
[docs/status.md](docs/status.md); what comes next is in [the shared roadmap](https://github.com/mfalck/coremesh/blob/main/ROADMAP.md).

## What it will not do for you

- **Three questions, three conclusions.** Design, implementation and operating effectiveness are assessed
  apart, each `NOT_ASSESSED` until a person concludes. A documented control is not thereby implemented,
  and an implemented one not thereby effective. Operating effectiveness can only be concluded on tests
  or evidence, and after the implementation.
- **What a conclusion rests on is said.** That a control works cannot rest on a test that was not performed, was of its
  design or its implementation, or was made in another place. What else may not carry it is shown beside the conclusion and
  under *Needs attention* (`weak_basis`): a failed test, evidence that is not reviewed, not sufficient, expired or not
  linked to the control, no period, or a period that is not covered. The conclusion stays the assessor's.
- **What makes it look better needs a reason:** how often a control runs or whether it is in use, a finding made less
  severe, found later or given another deadline. The change and the reason are shown.
- **When it was recorded is shown** where a test, a conclusion or a decision has an earlier day. Who recorded what, when
  and why: `audit-log`, and over the API `/audit-log`.
- **A test result is not a conclusion.** A failed test leaves the assessment as it was; the status shows
  it beside the assessment (`failed_tests_since`), also when the test was performed before the conclusion but recorded after it, so the reader sees that the conclusion may no longer
  hold.
- **A report shows nothing for a control it does not cover.** An assurance report is linked to controls
  by the person who reviewed it, with what it covers, the carve-outs, the controls the customer must have
  itself, and the exceptions.
- **A missing period is not a conclusion.** A period without proof that a control ran is shown, to be looked into. It
  changes no assessment, and does not say that the control did not run.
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

People can sign in with the identity provider RiskMesh and ContractMesh use (OpenID Connect), so that they are
the same `issuer|subject` in all three: set `ASSURANCEMESH_OIDC_ISSUER`, `_CLIENT_ID`, `_REDIRECT_URI`
(`.../api/v1/auth/oidc/callback`) and `_ROLE_MAP` (e.g. `AssuranceMesh.Testers=editor`); see
`src/assurancemesh/sso.py` for the rest. `/api/v1/auth/oidc/login` sends the browser to the provider, and the
callback answers with a session token (`ams_...`, shown once) that lasts 8 hours. There are no users here: the
role comes from the claims at each sign-in, and someone the map gives no role is refused, and the refusal logged.
Each sign-in is in the audit log with the caller's address (`SIGN_IN`), and so is the first use of an API token
or session from an address in a day. To serve others over https, put a proxy with TLS in front, as
[ContractMesh's security notes](https://github.com/mfalck/contractmesh/blob/main/docs/security.md#tls-a-proxy-in-front-of-serve)
describe (AssuranceMesh is on `127.0.0.1:8200`).

### The desktop program

```powershell
py -m pip install -e ".[gui,pdf]"
py -m assurancemesh.cli gui
```

The first line is run once, in this folder. The program is in English, or in Danish when you choose it at the bottom
left (or `--language da`), and opens the same database as the command line; its address is shown at the bottom left.

- **Controls:** search and filter, read a control with its history, and record a test, a conclusion, a finding, where it
  is in place, and a new description. Changes of where it is in place are shown, with why. A conclusion that may no
  longer hold is marked, with why.
- **Control objectives:** what the controls must achieve, from a provision (DORA, NIS2, ISO 27001) to a target that can be
  measured. See [below](#control-objectives).
- **Policies** and **Policy exceptions:** what is required, which version is in force, and where it is departed from for a
  time. See [below](#policies-and-exceptions).
- **Vulnerability scans:** what the scanners found, followed from scan to scan. See [below](#vulnerability-scans).
- **Rules:** what must hold all the time, worked out from what is recorded. See [below](#rules).
- **Needs attention:** what is late, does not work or must be looked at again. Double-click a row to open it.
- **Findings:** their state and deadline, why a deadline was changed, the evidence they are closed on, and accepted risks.
- **Tasks:** the steps that remedy the findings, what is late, and what waits for approval. See [below](#tasks).
- **Reports and evidence:** register where they are kept, and record what a review found. Every review of evidence is
  kept, with who made it, when, and what it looked at. "Correct…" is for a reference that was registered wrongly: what it
  was is kept too, and a review of something else than what is now registered is marked, until someone reviews it again.
- **Reports, "From PDF…":** reads an assurance report, and shows what it found for you to correct before it is stored.
- **Controls from Excel** and **Findings from Excel:** choose a workbook, see what each row becomes, and store it. Columns
  that are not recognised are chosen by hand.

What a test or a report shows is never turned into a conclusion: the result and the conclusion start as not chosen or
not assessed. References to ContractMesh's services and suppliers are shown, and are recorded over the API; a report
read from PDF gets its supplier in the form.

The command line adds, imports and lists controls, and imports and lists findings and reports. Files are read by the
desktop program and the command line, not over the API; everything can be recorded over the API.

### Periods without proof

A control that runs daily, weekly, monthly, quarterly, half-yearly or yearly should leave proof each time. `overview`, "Needs attention"
and the control itself show the finished periods since it was implemented that have none.

- **Periods:** calendar months for daily, weekly and monthly controls, else calendar quarters, half-years
  (from January and from July) and years. The current one is
  not counted, nor are controls that run continuously or as needed, or are retired. When a control is implemented inside a
  period, only the days from then on count.
- **Proof:** evidence linked to the control, unless a review found it not sufficient, and performed tests of whether it
  works, whatever their result. Both count for the period they state; **without a start and an end they count for none**.
  Evidence that has expired still counts for its period. Assurance reports from others do not count.
- **Covered in part:** a month must be covered to its last day, by one document or several, else the days that lack are
  shown. In a quarter, a half-year or a year the control runs once, so proof from inside it is enough.
- **Implemented in several places:** each is counted for itself. A test can name the place it is about. Evidence cannot, and
  counts for all of them, so evidence from one place can hide that another has none. Only places where the control is
  implemented now are counted.

### Controls from Excel

```powershell
py -m assurancemesh.cli control import D:\kontroller.xlsx --framework "ISO/IEC 27001:2022"
py -m assurancemesh.cli control import D:\kontroller.xlsx --framework "ISO/IEC 27001:2022" --apply
```

The first command writes nothing: it says which columns were read and which were not, and what each row would become. The
second stores the new controls, all or none.

- **What it needs:** a row per control, with its number and what it does. Title, objective, kind, frequency, automated,
  owner, references and notes are read when they are there. English and Danish headers are recognised; name others by
  hand: `--column "description=Our wording"`.
- **References:** several in one cell are separated by a comma, a semicolon or a new line. `A.8.13` needs `--framework`;
  `ISO/IEC 27001:2022:A.8.13` says it itself.
- **Not concluded:** a column that says a control is implemented or effective is not read. All three questions start as
  not assessed.
- **Numbers:** format the number column as text in Excel. As a number, 4.10 is read as 4.1, and Excel can make 4.2 a date.
- **A new edition of the workbook** shows what changed. `--apply --update --reason "Version 1.3"` stores it: a new
  description is a new version, and earlier conclusions are shown as made on the earlier one. An empty cell changes
  nothing, and a control that is no longer in the workbook stays.
- **Rows that cannot be used** stop the import, unless `--skip-errors` leaves them out.

The workbook is not kept; the audit log has its name and SHA-256.

### Findings from Excel

```powershell
py -m assurancemesh.cli finding import D:\fund.xlsx --prefix AUD-2026 --found-on 2026-02-01
py -m assurancemesh.cli finding import D:\fund.xlsx --prefix AUD-2026 --found-on 2026-02-01 --apply
```

An auditor's or a tester's list, a row per finding. As for controls, the first command writes nothing, and `--sheet`,
`--column`, `--update --reason` and `--skip-errors` work the same way.

- **What it needs:** a title, and one more column that is recognised: number, description, recommendation, comment,
  severity, status, found on, deadline, owner, control or source, in English or Danish.
- **Prefix:** numbers in such lists are often 1, 2, 3. The prefix says which list they are from, so `1` becomes
  `AUD-2026-1`. Use the same prefix for the next edition of the list, and it finds its own findings. A row without a
  number gets the next one.
- **Closed** in the list, in words or as a grey row, is stored as remedied: closing a finding here needs evidence.
  `--ignore-colour` when grey means something else. **Accepted** is not stored before it is recorded who accepted the
  risk, and until when. The list never moves a finding back, and a closed finding is not changed.
- **Control:** found by its number, its title or an ISO 27001 reference such as `A.8.13` that only one control has. If
  not, the text is kept in the description.
- **Dates:** `2026-03-31`, `31.3.2026` or a date cell. `03/04/2026` could be either of two and is left out.
- `--report` ties the findings to an assurance report, by its id from `report list`.

### Assurance reports from PDF

```powershell
py -m pip install -e ".[pdf]"
py -m assurancemesh.cli report read D:\soc2.pdf --out D:\draft.json
py -m assurancemesh.cli report import D:\draft.json
py -m assurancemesh.cli report import D:\draft.json --apply
```

The first line is run once. ISAE 3402, ISAE 3000 and SOC 1, 2 and 3 are recognised, in English and Danish. The PDF is
read on this computer; nothing is sent.

1. `report read` writes a **draft**: kind and type, period, opinion, issuer, the tested controls with their results, and
   what you must do yourself. It says which page each came from. What it does not find is empty, with a note.
2. **Compare the draft with the report and correct it.** Every firm lays its reports out differently, so the reading can
   be wrong. Write where the approved copy is kept (`reference`) and the supplier: its id in ContractMesh, or only its
   name when AssuranceMesh knows it. For each tested control, `deviation` is `true`, `false`, or `null` when the result
   does not say it clearly.
3. `report import` says what is missing and what it would store, and `--apply` stores it. Each tested control with an
   exception becomes an exception on the report and a finding, numbered with `finding_prefix`; without a prefix no
   findings are made.

The report is stored as not reviewed: what it shows for your controls is concluded afterwards. The PDF is not kept; the
audit log has its name and SHA-256. The draft holds text from the report: delete it when you are done. A scanned PDF has
no text and is refused, as is one over 20 MB or 600 pages.

## Control objectives

An objective says what must be achieved, for example that customer systems can be restored in time, and has:

- the **provisions** it is there to meet, each with its framework, version and reference (`DORA:2022/2554:Art. 12`),
- a **target**: what is measured, and at least or at most how much,
- who is **responsible**, and the **controls** that serve it. Several controls can serve one objective, and one control
  several,
- **measurements** with their period and the evidence that shows them,
- a person's **conclusion**: met, partly met, not met, or not enough evidence. That it is met, or partly, must rest on
  measurements or evidence they name.

Nothing decides it for you. A measurement that reaches the target does not make the objective met, and neither do controls
that work. When something later speaks against the conclusion, it stays and is marked: a measurement off the target, a
control concluded not to work, a new target, or a review that is overdue. A new target is a new version with a reason;
measurements and conclusions on the earlier one are kept, and compared with the target they were made on.

A requirement in a contract is mapped to an objective in ContractMesh. Objectives are made in the desktop program or over
the API (`POST /api/v1/objectives`, and `/versions`, `/measurements` and `/assessments` under one);
`py -m assurancemesh.cli objective list` shows them.

## Policies and exceptions

The text of a policy stays where the organisation keeps such documents. Here is what it requires in short, where the text
is, who is responsible, and which control objectives and controls it concerns.

- **In force when approved:** a version counts when someone else than its author has approved it, with a day for the next
  review. Until then the earlier version is in force. The name that wrote it is refused, and with a login also the account
  that recorded it. Without a login it rests on the names people type, as for [tasks](#tasks).
- **Reviewed, still holds:** a review without changes is recorded with a new day for the next one.
- **An exception** says what is departed from, where, why, what can go wrong, what is done instead, and its last day. It
  counts when someone else than the one who asked has approved it, and lapses after the last day. More time is a new
  exception that someone approves. It is ended with a reason when it is not needed any more.
- **It changes no conclusion:** a control that does not work does not work better because the exception is approved. The
  exception is shown on the control.
- Versions, exceptions and decisions stay as they were. What was decided before it was recorded gets the day it was decided;
  the day it was recorded is shown beside it, and more than a month back the comment says why.

Over the API: `/api/v1/policies`, with `/versions`, `/decisions` and `/exceptions` under one, and `/api/v1/exceptions`, with
`/decisions` under one. `py -m assurancemesh.cli policy list`, `policy status POL-01` and `policy exceptions` show them.

## Rules

A rule is something that must hold all the time, and that the program can work out from what is recorded:

| Rule | Met when | Unknown when |
|---|---|---|
| Findings not open for too long | no finding of that severity or worse on the controls is older than the limit | nothing shows that anyone looked lately, or a finding that is too old names no control |
| Vulnerabilities not open for too long | no vulnerability of that severity or worse in the [scans](#vulnerability-scans) about the controls is older than the limit | a control has no scan, a scan is not complete or is too old, a host has vanished from it, or nothing says how old a vulnerability is |
| New enough proof that it ran | each control has evidence, or a test of whether it works, for a time within the limit, in each place it is in | |
| New enough test that did not fail | the newest test of each control, in each place it is in, did not fail and is within the limit | there is no test, also in one of the places, or it is too old |
| New enough assurance report | each control is covered by a report that was reviewed, whose period ended within the limit, and whose opinion is not adverse or disclaimed. Each supplier it is in place at needs its own, unless a report names no supplier | |
| The measurement reaches the target | the newest measurement of a control objective reaches its target and is within the limit | there is none, it is too old, or it was made against an earlier target |

- **Never met for lack of data.** An empty list of findings says nothing until something shows that someone looked: evidence
  or a test on the control, within the days you choose. What is known to be wrong counts, however old it is.
- **What is left out is said:** an accepted risk until its date, and retired controls. A finding that is remedied but not
  verified still counts.
- **Nobody types the answer**, and it changes nothing else: no conclusion, finding or objective. *Needs attention* shows the
  rules that are not met or unknown, and the rule says why.
- **Limits have versions.** New limits need a reason, and the earlier ones are kept.
- **Kept answers.** The page shows the answer now. To show later what was known when, keep the answers: one a day for each
  rule, and one more when it changes. With the button, or each morning with the Task Scheduler or cron:

```powershell
py -m assurancemesh.cli rule check
```

Other figures from another system, such as the share of staff who took a course, are sent as measurements of an
objective (`POST /api/v1/objectives/{id}/measurements`), and a rule holds them against its target. If they stop coming,
the rule becomes unknown.

Over the API: `/api/v1/rules`, with `/versions` under one, and `POST /api/v1/rule-checks` to keep the answers.
`rule list` and `rule status RULE-01` show them on the command line.

## Vulnerability scans

An export from Qualys, Nessus, OpenVAS, Defender or another scanner, as CSV or .xlsx (at most 20 MB). The first command
writes nothing; `--apply` stores it. On the *Vulnerability scans* page you see the same before you save.

```powershell
py -m assurancemesh.cli scan import D:\scan.csv --source "Nessus, operation" --date 2026-12-27 --complete --control PATCH-01
```

- **What it needs:** a host, a vulnerability (or a CVE) and a severity in each row. Useful when it is there: the scanner's
  number (QID, plugin id), CVE, when it was first found, and status. The column names are recognised in English, and the most
  common ones in Danish.
- **Severity:** words, CVSS scores or Qualys levels 1-5. Numbers without decimals and none above 5 are read as Qualys levels,
  unless the column is called CVSS. What is only information is counted and not followed.
- **Source:** the same name each time. It says which scan this is, so that it is compared with the one before. Two scans that
  cover different things are two sources.
- **`--complete`:** the scan covered everything this source covers, so what it no longer has is fixed. Do not use it for an
  export that was filtered. A host with open vulnerabilities that is not in the file at all may have been off, or have a new
  name: the rules are unknown until it is seen again or you confirm that it is gone, on the page or with
  `scan confirm "Nessus, operation" --reason "..."`. The same goes for a file with nothing in it.
- **How long it has been open** counts from *first found* in the file, or else from the first scan that has it. What was there
  already in the first scan, without a date, has an unknown age, and the rule says so. One that comes back counts from the
  first time.
- **Dates:** `2026-03-31`, `31.3.2026` or a date cell. `03/04/2026` is read when another date in the file shows the order, or
  with `--date-order DMY` or `MDY`.
- **A row that cannot be read** stops the import, so that a vulnerability is never lost unnoticed.
- **An accepted risk** cannot be recorded on a vulnerability. It keeps counting; record the acceptance on a finding.

A script can send the scan as a list to `POST /api/v1/scans` (at most 20 MB). `GET /api/v1/scan-sources` shows what is open, as
`scan list` and `scan status` do. RiskMesh has its own import, for its KRIs: AssuranceMesh does not send scans to it.

## Tasks

A finding is remedied in numbered steps (`F-01/1`, `F-01/2`), each with who is responsible and a deadline.

- Whoever did a task reports it done: who, when, what was done, and the evidence. **Someone else approves it**, or sends it
  back with a reason. The name that did it is refused, and with a login also the account that reported it. Without a login
  it rests on the names people type. Someone with two accounts, or an application that acts for several people with one
  token, is not something the program can see through.
- An approval is of one version. What the task said, its outcome and its evidence are kept with it. If the wording changes
  afterwards, the task must be done and approved again; if the evidence changes, approved again.
- Approved tasks change nothing else: the finding stays open until someone closes it on evidence, and the conclusions on the
  control stay as they were. A finding cannot be verified or closed while a task is neither approved nor cancelled.
- Moving a deadline and cancelling a task need a reason.

*Needs attention* shows the tasks that are late, due soon or waiting for approval. The program sends no messages. This
lists the same, for one person if you like, and can be run each morning with the Task Scheduler or cron:

```powershell
py -m assurancemesh.cli task list --days 14 --owner "Ida Holm"
```

Over the API: `GET /api/v1/tasks` (`finding`, `owner`, `within_days`), `POST /api/v1/findings/{id}/tasks`, and `/state`,
`/done` and `/decisions` under `/api/v1/tasks/{id}`. A decision names the version that was read, and an older one is refused.

## What other programs read

| Route | Gives |
|---|---|
| `GET /api/v1/controls/{id}/status` | the conclusion per dimension, the worst of the latest in each place, with who and when, whether it was on the current description, failed tests since, the tests performed with their exceptions, open findings by severity, how often the control runs (`frequency`) and the last day there is proof for that it did (`proven_until`, in the place where it is oldest) |
| `GET /api/v1/controls/status` | the same for every control, or with `?changed_since=` for those changed since then. ContractMesh reads this |
| `GET /api/v1/controls`, `/controls/{id}`, `/findings`, `/reports` | the controls with their versions, implementations and tests, the findings and the assurance reports. RiskMesh reads these (`riskmesh sync`) |
| `GET /api/v1/controls/{id}` | also `missing_periods`, the periods without proof that the control ran, and `evidence_expiring`, its evidence that expires within `?within_days=` (30) |
| `GET /api/v1/objectives/status` | every control objective: its target, the newest measurement, the conclusion, and what is concluded about its controls. ContractMesh reads this |
| `GET /api/v1/overview` | what needs attention, with `missing_periods` for each control that has any, and `evidence_expiring` |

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

## How many to test

```
py -m assurancemesh.cli sample --population 250
py -m assurancemesh.cli sample --population 250 --expected 1 --tolerable 10
py -m assurancemesh.cli sample --population 250 --tested 25 --exceptions 1
```

The first says how many of the 250 to test: when none of them is wrong, they show with 95% confidence that fewer than 5%
of all 250 are. The second leaves room for one exception, and accepts up to 10%. The third says what a test that was made
shows. Without a population it is taken to be large, and the answer is the well-known 59 for 5%. For a control that runs
four times a year it is all four. The test form says the same while it is filled in, at 95% and 5%.

This is attribute sampling with exact figures (hypergeometric, or binomial without a population). It holds only when the
items were picked at random, which the program cannot know. The limits are a choice: your auditor or the contract may
want others.

## Security

As ContractMesh: a hash-chained audit log of every change and every refused request (`verify-audit`, which also compares the records with it),
API tokens and single sign-on sessions kept as hashes and with an expiry, roles on every route (deny by default), CoreMesh's HTTP
guards and correlation ids, and CSV exports that a spreadsheet does not run as formulas. See
[SECURITY.md](SECURITY.md). ContractMesh's
[security assessment](https://github.com/mfalck/contractmesh/blob/main/docs/security.md) covers both programs.

## Moving from RiskMesh

`assurancemesh import-riskmesh <export.json>` shows which controls, tests, findings and assurance reports a
RiskMesh export would add, and what stays in RiskMesh (a control's effect on risks, its cost and lifetime);
`--apply` adds them with RiskMesh's ids. No conclusion is made up: every dimension starts not assessed. Try it
on a copy of the database first.

Who did a control test, its method, dimension, sample and exceptions come along when RiskMesh can read all of it back
unchanged. Otherwise the test says `recorded in RiskMesh`, RiskMesh keeps its own details, and the notes name what
was not moved: a method in other words, for example, or where the evidence is kept.

A control's references are moved with their framework: `CIS 7.1`, `GDPR Art. 32` or `Access policy 4.2`. RiskMesh keeps
no version of CIS Controls, NIST CSF or a policy, so it is "not stated" until you write it. A reference that does not
name its framework, such as `GOV-01`, is not moved, and is named. Use a RiskMesh whose sync reads every framework (its
changelog says so): an earlier one keeps only the ISO/IEC 27001 references of a control.

## Licence

Apache-2.0.
