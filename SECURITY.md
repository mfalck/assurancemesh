# Security policy

AssuranceMesh holds control assessments, test results and findings; treat a flaw that exposes or
changes them as serious.

## Supported versions

Fixes are made on `main` and released as a new patch version of the newest minor version.

## Reporting a vulnerability

Please do not open a public issue, pull request or discussion about a vulnerability. Report it through
the repository's **Security** tab, **Report a vulnerability**. Only the maintainers can see the report.

Include what an attacker can do and what they need first, the version, and the steps to reproduce it,
preferably as a small test. Use invented data only.

You should hear back within a week. A fix comes with a test that fails without it.

## Keep in mind

- `serve --no-login` is for one person on this computer. With others on the network, use tokens.
- The database file holds the controls, findings and your conclusions: keep it where only you,
  or the server's account, can read it. AssuranceMesh makes a new SQLite file readable by its owner only.
- Keep real findings, reports and customer data out of this repository; the tests use invented data only.
