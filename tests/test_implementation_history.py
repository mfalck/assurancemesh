"""What is said about where a control is in place can be followed: what it was, why it changed, who and when."""

import pytest
from coremesh.errors import ValidationError
from fastapi.testclient import TestClient
from test_assurance import am, control  # noqa: F401

from assurancemesh.api import create_app


@pytest.fixture
def place(am, control):  # noqa: F811
    return am.add_implementation(control.id, "Portal", operator="IT")


def test_each_change_is_shown_with_why_who_and_when(am, control, place):  # noqa: F811
    am.act_as("ann")
    am.update_implementation(place.id, state="IMPLEMENTED", implemented_on="2026-02-01")   # the first time: no reason
    am.update_implementation(place.id, "Moved to a supplier", operator="Hosting (invented)")
    am.update_implementation(place.id, operator="Hosting (invented)")                          # nothing changed
    first, second = am.implementation_changes(place.id)
    assert first["changes"]["state"] == ["PLANNED", "IMPLEMENTED"]
    assert first["changes"]["implemented_on"] == [None, "2026-02-01"] and first["reason"] is None
    assert second["changes"] == {"operator": ["IT", "Hosting (invented)"]}
    assert (second["reason"], second["by"], len(second["on"])) == ("Moved to a supplier", "ann", 10)
    assert am.control(control.id)["implementation_changes"] == {place.id: [first, second]}


@pytest.mark.parametrize("fields", [{"state": "IN_PROGRESS"}, {"state": "RETIRED"}, {"implemented_on": "2025-01-01"}])
def test_what_is_in_place_is_not_changed_without_a_reason(am, place, fields):  # noqa: F811
    am.update_implementation(place.id, state="IMPLEMENTED", implemented_on="2026-02-01")
    with pytest.raises(ValidationError, match="Say why the state or the date is changed"):
        am.update_implementation(place.id, "  ", **fields)
    assert len(am.implementation_changes(place.id)) == 1
    am.update_implementation(place.id, "It was wrong", **fields)
    assert am.implementation_changes(place.id)[-1]["reason"] == "It was wrong"


def test_over_the_api(am, place):  # noqa: F811
    am.update_implementation(place.id, state="IMPLEMENTED")
    client = TestClient(create_app(am))
    viewer, editor = ({"Authorization": f"Bearer {am.create_token(r, r)}"} for r in ("viewer", "editor"))
    path = f"/api/v1/implementations/{place.id}"
    assert client.patch(path, json={"state": "RETIRED"}, headers=editor).status_code == 422
    r = client.patch(path, json={"state": "RETIRED"}, headers={**editor, "X-Change-Reason": "Closed"})
    assert r.status_code == 200
    last = client.get(f"{path}/changes", headers=viewer).json()[-1]
    assert (last["changes"], last["reason"], last["by"]) == (
        {"state": ["IMPLEMENTED", "RETIRED"]}, "Closed", "token:editor")
    assert client.get("/api/v1/implementations/none/changes", headers=viewer).status_code == 404
