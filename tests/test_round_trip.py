"""
RiskMesh's data moved to ContractMesh and AssuranceMesh, and read back by RiskMesh's sync through their APIs,
leaves RiskMesh as it was. Runs only where all three are installed.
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


def test_moving_and_syncing_back_changes_nothing_in_riskmesh(tmp_path):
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
    assert report == {"ContractMesh": {"created": 0, "updated": 0}, "AssuranceMesh": {"created": 0, "updated": 0}}
    assert state() == before

    control = am.controls()[0]
    am.record_test(control.key, "REPERFORMANCE", "FAILED", "Security lead", sample_size=4, exceptions=1)
    sync(svc, "https://contractmesh.test", "https://assurancemesh.test", clients=clients)
    assert "FAILED" in [e.status for e in svc.repo.list(rm.ControlEvent) if e.control_id == control.id]
    assert svc.verify_audit()["ok"] and cm.verify_audit()["ok"] and am.verify_audit()["ok"]
