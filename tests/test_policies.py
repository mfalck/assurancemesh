"""Policies are in force when someone else has approved them, and exceptions from them end by themselves."""

import datetime as dt

import pytest
from coremesh.errors import ConflictError, NotFoundError, ValidationError
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from test_assurance import am, control  # noqa: F401

from assurancemesh import cli, db, models, policies
from assurancemesh.api import create_app
from assurancemesh.service import AssuranceMesh

TODAY = dt.date.today()
YEAR = TODAY + dt.timedelta(days=365)


def days(n):
    return TODAY + dt.timedelta(days=n)


@pytest.fixture
def later(monkeypatch):
    """Lets time pass."""
    return lambda n: monkeypatch.setattr(policies, "_today", lambda: days(n))


@pytest.fixture
def policy(am, control):  # noqa: F811
    return am.create_policy("POL-1", "Access", "Ida Holm", "MFA for all", "case 17", "Ida Holm",
                            control_ids=[control.key])


@pytest.fixture
def in_force(am, policy):  # noqa: F811
    am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=YEAR)
    return policy


def ask(am, key="EXC-1", until=None, **more):  # noqa: F811
    return am.request_exception("POL-1", key, "No MFA", "Old system", "It cannot", until or days(60), "Ida", **more)


def state(am, key="EXC-1"):  # noqa: F811
    return next(x["state"] for x in am.exceptions() if x["key"] == key)


def test_a_policy_is_in_force_only_when_someone_else_approved_it(am, policy):  # noqa: F811
    st = am.policy_status("POL-1")
    assert (st["in_force"], st["newest_state"], st["requires"]) == (None, "WAITING", None)
    for name in ("Ida Holm", " ida  HOLM "):
        with pytest.raises(ValidationError, match="own work"):
            am.decide_policy("POL-1", 1, "APPROVED", name, review_by=YEAR)
    for review in (None, TODAY):
        with pytest.raises(ValidationError, match="reviewed next"):
            am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=review)
    am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=YEAR)
    st = am.policy_status("POL-1")
    assert (st["in_force"], st["newest_state"], st["requires"], st["review_by"]) == (1, "IN_FORCE", "MFA for all", YEAR)
    with pytest.raises(ConflictError, match="already decided"):
        am.decide_policy("POL-1", 1, "SENT_BACK", "Bo", comment="x")


def test_with_a_login_the_account_counts_and_not_only_the_name(am):  # noqa: F811
    am.act_as("ida", "u1", "editor")
    am.create_policy("POL-1", "Access", "Ida", "MFA", "case 17", "Ida")
    with pytest.raises(ValidationError, match="own work"):
        am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=YEAR)       # another name, the same account
    am.act_as("bo", "u2", "editor")
    am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=YEAR)
    x = ask(am)
    with pytest.raises(ValidationError, match="own work"):
        am.decide_exception(x.id, "APPROVED", "Carl")
    am.act_as("ida", "u1", "editor")
    with pytest.raises(ValidationError, match="own work"):
        am.decide_exception(x.id, "APPROVED", "Ida")                         # another account, the same name
    am.decide_exception(x.id, "APPROVED", "Carl")


def test_the_version_in_force_stays_until_the_new_one_takes_over(am, in_force, later):  # noqa: F811
    am.revise_policy("POL-1", "Passkeys came", "Ida Holm", requires="Passkeys for all")
    assert am.policy_status("POL-1")["in_force"] == 1
    with pytest.raises(ConflictError, match="newer version 2"):
        am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=YEAR)
    with pytest.raises(ValidationError, match="before it is approved"):
        am.decide_policy("POL-1", 2, "APPROVED", "Bo", review_by=YEAR, in_force_from=days(-1))
    am.decide_policy("POL-1", 2, "APPROVED", "Bo", review_by=YEAR, in_force_from=days(10))
    st = am.policy_status("POL-1")
    assert (st["in_force"], st["newest_state"], st["requires"]) == (1, "APPROVED", "MFA for all")
    later(10)
    st = am.policy_status("POL-1")
    assert (st["in_force"], st["requires"]) == (2, "Passkeys for all")
    d = am.policy("POL-1")
    assert [v["state"] for v in d["versions"]] == ["SUPERSEDED", "IN_FORCE"]
    assert d["versions"][1]["version"].reference == "case 17"                # what was not given is as before


def test_a_version_that_was_sent_back_is_followed_by_a_new_one(am, policy):  # noqa: F811
    with pytest.raises(ValidationError, match="sent back"):
        am.decide_policy("POL-1", 1, "SENT_BACK", "Bo")
    am.decide_policy("POL-1", 1, "SENT_BACK", "Bo", comment="Too short")
    assert [x["key"] for x in am.overview()["policies_not_in_force"]] == ["POL-1"]
    am.revise_policy("POL-1", "Said more", "Ida Holm", requires="MFA for all, also suppliers")
    assert [v["state"] for v in am.policy("POL-1")["versions"]] == ["SENT_BACK", "WAITING"]
    assert [x["key"] for x in am.overview()["policies_to_approve"]] == ["POL-1"]


def test_a_review_without_changes_is_recorded(am, in_force, later):  # noqa: F811
    later(400)
    assert am.policy_attention(30)["policies_review_overdue"][0]["key"] == "POL-1"
    am.decide_policy("POL-1", 1, "CONFIRMED", "Ida Holm", review_by=days(700))   # the owner may: nothing is approved
    assert am.policy_attention(30)["policies_review_overdue"] == []
    assert am.policy_status("POL-1")["review_by"] == days(700)
    am.revise_policy("POL-1", "x", "Ida", requires="y")
    with pytest.raises(ConflictError, match="Only the version in force"):
        am.decide_policy("POL-1", 2, "CONFIRMED", "Bo", review_by=days(900))
    with pytest.raises(NotFoundError, match="no version 3"):
        am.decide_policy("POL-1", 3, "APPROVED", "Bo", review_by=days(900))


def test_a_retired_policy_is_not_in_force(am, in_force):  # noqa: F811
    with pytest.raises(ValidationError, match="retired or taken up"):
        am.update_policy("POL-1", state="RETIRED")
    am.update_policy("POL-1", "Replaced by POL-2", state="RETIRED")
    assert am.policy_status("POL-1")["in_force"] is None and am.overview()["policies"] == 0
    for change in (lambda: ask(am), lambda: am.revise_policy("POL-1", "x", "Ida", requires="y"),
                   lambda: am.decide_policy("POL-1", 1, "CONFIRMED", "Bo", review_by=YEAR)):
        with pytest.raises(ConflictError):
            change()


def test_a_policy_needs_an_owner_and_links_that_exist(am):  # noqa: F811
    with pytest.raises(ValidationError, match="owner"):
        am.create_policy("P", "T", " ", "r", "ref", "Ida")
    with pytest.raises(ValidationError, match="where its text is kept"):
        am.create_policy("P", "T", "Ida", "r", " ", "Ida")
    with pytest.raises(NotFoundError):
        am.create_policy("P", "T", "Ida", "r", "ref", "Ida", objective_ids=["none"])
    assert am.policies() == []


def test_what_was_decided_earlier_is_recorded_with_its_own_day(am, policy):  # noqa: F811
    with pytest.raises(ValidationError, match="in the future"):
        am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=YEAR, decided_on=days(1))
    am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=days(-20), decided_on=days(-400),
                     comment="From the minutes")
    st = am.policy_status("POL-1")
    assert st["in_force"] == 1 and st["review_overdue"]
    am.request_exception("POL-1", "EXC-1", "w", "s", "r", days(-10), "Ida", requested_on=days(-100))
    with pytest.raises(ValidationError, match="before it was asked for"):
        am.decide_exception("EXC-1", "APPROVED", "Bo", decided_on=days(-101))
    with pytest.raises(ConflictError, match="last day has passed"):
        am.decide_exception("EXC-1", "APPROVED", "Bo")
    am.decide_exception("EXC-1", "APPROVED", "Bo", "From the minutes", decided_on=days(-99))
    assert state(am) == "EXPIRED"
    with pytest.raises(ConflictError, match="not in force"):                  # the policy was not there yet
        am.request_exception("POL-1", "EXC-2", "w", "s", "r", days(5), "Ida", requested_on=days(-500))


# -- exceptions ------------------------------------------------------------------------------------------------

def test_an_exception_needs_a_policy_in_force_and_a_last_day(am, policy):  # noqa: F811
    with pytest.raises(ConflictError, match="not in force"):
        ask(am)
    am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=YEAR)
    with pytest.raises(ValidationError, match="needs a last day"):
        am.request_exception("POL-1", "E", "w", "s", "r", None, "Ida")
    for until, starts in ((days(-1), None), (days(5), days(6))):
        with pytest.raises(ValidationError, match="last day cannot be"):
            ask(am, until=until, starts=starts)
    for i, missing in enumerate(("key", "departed from", "applies", "why it is needed")):
        given = ["E", "w", "s", "r"]
        given[i] = " "
        with pytest.raises(ValidationError, match=missing):
            am.request_exception("POL-1", *given, days(5), "Ida")


def test_an_exception_counts_from_the_approval_to_its_last_day(am, in_force, later):  # noqa: F811
    ask(am, starts=days(5))
    assert state(am) == "REQUESTED"
    with pytest.raises(ValidationError, match="own work"):
        am.decide_exception("EXC-1", "APPROVED", "ida")
    am.decide_exception("EXC-1", "APPROVED", "Bo")
    seen = []
    for n in (0, 5, 60, 61):
        later(n)
        seen.append(state(am))
    assert seen == ["APPROVED", "IN_FORCE", "IN_FORCE", "EXPIRED"]
    with pytest.raises(ConflictError, match="already decided"):
        am.decide_exception("EXC-1", "REJECTED", "Bo", "too late")


def test_one_that_was_never_approved_cannot_be_after_its_last_day(am, in_force, later):  # noqa: F811
    ask(am)
    later(61)
    assert state(am) == "EXPIRED"
    with pytest.raises(ConflictError, match="last day has passed"):
        am.decide_exception("EXC-1", "APPROVED", "Bo")


def test_more_time_is_a_new_exception_that_someone_approves(am, in_force, later):  # noqa: F811
    first = ask(am)
    am.decide_exception("EXC-1", "APPROVED", "Bo")
    assert [x["key"] for x in am.policy_attention(90)["exceptions_soon"]] == ["EXC-1"]
    later(61)
    assert [x["key"] for x in am.policy_attention(30)["exceptions_expired"]] == ["EXC-1"]
    ask(am, "EXC-2", days(120), renews="EXC-1")
    board = am.policy_attention(30)
    assert board["exceptions_expired"] == [] and [x["key"] for x in board["exceptions_to_approve"]] == ["EXC-2"]
    am.decide_exception("EXC-2", "REJECTED", "Bo", "Fix it")
    assert [x["key"] for x in am.policy_attention(30)["exceptions_expired"]] == ["EXC-1"]   # still to be answered
    am.decide_exception(first.id, "ENDED", "Ida", "MFA is on now")
    assert state(am) == "ENDED" and am.policy_attention(30)["exceptions_expired"] == []
    with pytest.raises(ConflictError, match="already rejected or ended"):
        am.decide_exception("EXC-2", "ENDED", "Bo", "x")


def test_ending_and_rejecting_need_a_reason(am, in_force):  # noqa: F811
    ask(am)
    for decision in ("REJECTED", "ENDED"):
        with pytest.raises(ValidationError, match="Say why"):
            am.decide_exception("EXC-1", decision, "Bo")


def test_an_exception_from_an_earlier_version_is_pointed_out(am, in_force):  # noqa: F811
    ask(am)
    am.decide_exception("EXC-1", "APPROVED", "Bo")
    am.revise_policy("POL-1", "x", "Ida", requires="Passkeys")
    assert am.overview()["exceptions_on_an_older_version"] == []
    am.decide_policy("POL-1", 2, "APPROVED", "Bo", review_by=YEAR)
    assert [x["key"] for x in am.overview()["exceptions_on_an_older_version"]] == ["EXC-1"]


def test_an_exception_changes_no_conclusion(am, in_force, control):  # noqa: F811
    before = am.status(control.id)
    ask(am, control_ids=[control.key])
    am.decide_exception("EXC-1", "APPROVED", "Bo")
    after = am.status(control.id)
    assert after["dimensions"] == before["dimensions"] and after["open_findings"] == before["open_findings"]
    d = am.control(control.key)
    assert [x["key"] for x in d["exceptions"]] == ["EXC-1"] and [p.key for p in d["policies"]] == ["POL-1"]
    assert am.exceptions(control=control.key)[0]["key"] == "EXC-1"


def test_what_was_decided_stays_as_it_was(am, in_force):  # noqa: F811
    x = ask(am)
    am.decide_exception(x.id, "APPROVED", "Bo")
    for cls, field in ((models.PolicyVersion, "requires"), (models.PolicyDecision, "decided_by"),
                       (models.PolicyException, "reason"), (models.ExceptionDecision, "decided_by")):
        with pytest.raises(Exception, match=r"(?i)chang|history|histor"), am.write() as s:
            setattr(s.query(cls).first(), field, "someone")
        with pytest.raises(Exception, match=r"(?i)delet|history|histor"), am.write() as s:
            s.delete(s.query(cls).first())
    assert am.verify_audit()["ok"]


def test_a_database_from_before_gets_the_tables(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    AssuranceMesh(db.open_database(url)).create_control("C", "x", "y")
    engine = create_engine(url)
    with engine.begin() as c:
        for table in ("policy_exception_decisions", "policy_exceptions", "policy_decisions", "policy_versions",
                      "policies"):
            c.execute(text(f"DROP TABLE {table}"))
    engine.dispose()
    old = AssuranceMesh(db.open_database(url))
    old.create_policy("P", "T", "Ida", "r", "ref", "Ida", control_ids=["C"])
    assert old.policies()[0]["key"] == "P"


# -- the API and the command line --------------------------------------------------------------------------------

def test_the_api(am, control):  # noqa: F811
    token = {r: {"Authorization": f"Bearer {am.create_token(r, r)}"} for r in ("viewer", "editor")}
    api = TestClient(create_app(am))
    new = {"key": "POL-1", "title": "Access", "owner": "Ida", "requires": "MFA", "reference": "case 17",
           "written_by": "Ida", "control_ids": [control.key]}
    assert api.post("/api/v1/policies", json=new, headers=token["viewer"]).status_code == 403
    assert api.post("/api/v1/policies", json=new, headers=token["editor"]).status_code == 201
    yes = {"version": 1, "decision": "APPROVED", "decided_by": "Bo", "review_by": YEAR.isoformat()}
    r = api.post("/api/v1/policies/POL-1/decisions", json=yes, headers=token["editor"])
    assert r.status_code == 422 and "own work" in r.text                     # the same account recorded it
    other = {"Authorization": f"Bearer {am.create_token('other', 'editor')}"}
    assert api.post("/api/v1/policies/POL-1/decisions", json=yes, headers=other).status_code == 201
    asked = {"key": "EXC-1", "what": "No MFA", "scope": "Old", "reason": "It cannot", "until": days(9).isoformat(),
             "requested_by": "Ida", "control_ids": [control.key]}
    assert api.post("/api/v1/policies/POL-1/exceptions", json=asked, headers=token["editor"]).status_code == 201
    r = api.post("/api/v1/exceptions/EXC-1/decisions", json={"decision": "APPROVED", "decided_by": "Bo"}, headers=other)
    assert r.status_code == 201
    listed = api.get("/api/v1/policies", headers=token["viewer"]).json()[0]
    assert listed["in_force"] == 1 and listed["exceptions"][0]["state"] == "IN_FORCE"
    assert api.get("/api/v1/policies/POL-1", headers=token["viewer"]).json()["versions"][0]["state"] == "IN_FORCE"
    assert api.get("/api/v1/exceptions?control=" + control.key, headers=token["viewer"]).json()[0]["key"] == "EXC-1"
    assert api.post("/api/v1/policies/POL-1/versions", json={"reason": "x", "written_by": "Ida", "requires": "y"},
                    headers=token["editor"]).status_code == 201
    assert api.patch("/api/v1/policies/POL-1", json={"owner": "Eva"}, headers=token["editor"]).json()["owner"] == "Eva"


def test_the_command_line(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{tmp_path / 'am.db'}"
    monkeypatch.setenv("ASSURANCEMESH_DB", str(tmp_path / "am.db"))
    am = AssuranceMesh(db.open_database(url))  # noqa: F811
    am.create_policy("POL-1", "Access", "Ida", "MFA", "case 17", "Ida")
    am.decide_policy("POL-1", 1, "APPROVED", "Bo", review_by=YEAR)
    ask(am)
    assert cli.main(["policy", "list"]) == 0 and "version 1" in capsys.readouterr().out
    assert cli.main(["policy", "exceptions"]) == 0 and "REQUESTED" in capsys.readouterr().out
    assert cli.main(["policy", "status", "POL-1"]) == 0 and '"in_force": 1' in capsys.readouterr().out
