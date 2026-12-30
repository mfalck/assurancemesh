"""
RiskMesh's data moved to ContractMesh and AssuranceMesh, and read back by RiskMesh's sync through their APIs,
leaves RiskMesh as it was, except for what AssuranceMesh concludes about each control, which is new to it. Runs only
where all three are installed.
"""

import pytest

pytest.importorskip("riskmesh")
pytest.importorskip("contractmesh")

from fastapi.testclient import TestClient

from assurancemesh import db as adb
from assurancemesh import import_riskmesh as aimp
from assurancemesh.api import create_app as assurance_app
from assurancemesh.service import AssuranceMesh


class Client:
    base_url = "testserver"

    def __init__(self, app, token):
        self.c, self.h = TestClient(app), {"Authorization": f"Bearer {token}"}

    def get(self, path):
        return self.c.get(path, headers=self.h)


NOTHING = {"created": 0, "updated": 0}


def but_conclusions(state):
    """The state without AssuranceMesh's conclusions on the controls and what they mean for the figures."""
    return {key: {f: v for f, v in fields.items() if f not in ("conclusions", "assurance")}
            for key, fields in state.items()}


def test_moving_and_syncing_back_changes_only_the_conclusions_in_riskmesh(tmp_path):
    from contractmesh import db as cdb
    from contractmesh import import_riskmesh as cimp
    from contractmesh.api import create_app as contract_app
    from contractmesh.service import ContractMesh
    from riskmesh.domain import models as rm
    from riskmesh.services import RiskService
    from riskmesh.services.demo import seed_demo
    from riskmesh.services.integration import owned_elsewhere, sync
    from riskmesh.storage import MemoryRepository

    svc = RiskService(MemoryRepository())
    seed_demo(svc)
    first = svc.repo.list(rm.Control)[0]
    svc.update_control(first.id, iso_refs=[*first.iso_refs, "A.12.6.1", "CIS 11.2", "GDPR Art. 32", "NIS2 21.2.a",
                                           "PR.AA-01", "Access policy 4.2"])
    data = svc.export_data()
    cm = ContractMesh(cdb.open_database(f"sqlite:///{tmp_path / 'cm.db'}"), actor="migration")
    am = AssuranceMesh(adb.open_database(f"sqlite:///{tmp_path / 'am.db'}"), actor="migration")
    cimp.apply(cm, data)
    aimp.apply(am, data)
    clients = {"ContractMesh": Client(contract_app(cm), cm.create_token("riskmesh", "viewer")),
               "AssuranceMesh": Client(assurance_app(am), am.create_token("riskmesh", "viewer"))}
    kinds = (rm.Supplier, rm.Service, rm.Customer, rm.Control, rm.ControlEvent, rm.Finding, rm.AssuranceReport)

    def state():
        return {k.__name__: {e.id: {f: v for f, v in e.to_dict().items() if f != "updated_at"}
                             for e in svc.repo.list(k)} for k in kinds}

    before = state()
    svc.owned = owned_elsewhere("https://contractmesh.test", "https://assurancemesh.test")
    report = sync(svc, "https://contractmesh.test", "https://assurancemesh.test", clients=clients)
    assert report["ContractMesh"] == NOTHING and report["AssuranceMesh"]["created"] == 0
    after = state()
    assert {k: but_conclusions(v) for k, v in after.items()} == {k: but_conclusions(v) for k, v in before.items()}
    report = sync(svc, "https://contractmesh.test", "https://assurancemesh.test", clients=clients)
    assert report == {"ContractMesh": NOTHING, "AssuranceMesh": NOTHING} and state() == after

    control = am.controls()[0]
    am.record_test(control.key, "REPERFORMANCE", "FAILED", "Security lead", sample_size=4, exceptions=1)
    sync(svc, "https://contractmesh.test", "https://assurancemesh.test", clients=clients)
    assert "FAILED" in [e.status for e in svc.repo.list(rm.ControlEvent) if e.control_id == control.id]
    assert svc.verify_audit()["ok"] and cm.verify_audit()["ok"] and am.verify_audit()["ok"]


def test_how_a_test_was_done_comes_back_as_it_was(tmp_path):
    from itertools import product

    from riskmesh.domain import models as rm
    from riskmesh.services import RiskService
    from riskmesh.services.integration import owned_elsewhere, sync
    from riskmesh.storage import MemoryRepository

    svc = RiskService(MemoryRepository())
    unit = svc.create_business_unit("IT operations")
    control = svc.create_control(unit.id, "Backup")
    full = {"tester": "Test Person", "method": "reperformance", "dimension": "DESIGN", "sample_size": 25,
            "exceptions": 0}
    variants = [{}, {"tester": "Test Person"}, full, *({**full, **other} for other in (
        {"tester": None}, {"method": None}, {"method": "inspection"}, {"method": "Re-performance"},
        {"method": "walkthrough"}, {"dimension": None}, {"exceptions": 2}, {"exceptions": None}, {"sample_size": None},
        {"evidence": "Binder 4"}))]
    for kind, status, how in product(("TEST", "REVIEW", "AUDIT"), ("PASSED", "FAILED", "PARTIAL"), variants):
        svc.create_control_event(control.id, "2026-03-31", event_type=kind, status=status, **how)

    def state():
        return {e.id: e.to_dict() for e in svc.repo.list(rm.ControlEvent)}

    before = state()
    am = AssuranceMesh(adb.open_database(f"sqlite:///{tmp_path / 'am.db'}"), actor="migration")
    aimp.apply(am, svc.export_data())
    with am.read() as s:
        moved = [t.performed_by for t in s.query(aimp.models.ControlTest)]
    assert len(moved) == len(before) and {"Test Person", aimp.RECORDED_THERE} == set(moved)
    svc.owned = owned_elsewhere(None, "https://assurancemesh.test")
    clients = {"AssuranceMesh": Client(assurance_app(am), am.create_token("riskmesh", "viewer"))}
    sync(svc, None, "https://assurancemesh.test", clients=clients)
    assert state() == before
    assert sync(svc, None, "https://assurancemesh.test", clients=clients) == {"AssuranceMesh": NOTHING}
