"""Stored plans keep their own devices and links.

Device and link rows are keyed by the entity's own id, so a plan that
reused another stored plan's ids would take that plan's rows over on
save. The repository refuses such a save, and an import that would cause
one gives the imported devices and links fresh ids instead.
"""

from __future__ import annotations

import pytest

from netplanner.app.controller import AppController
from netplanner.domain.entities import Device, DeviceType, Link
from netplanner.domain.model import NetworkPlan
from netplanner.errors import IdConflictError
from netplanner.persistence.project_file import save_project
from netplanner.persistence.repository import PlanRepository


def _plan_a() -> NetworkPlan:
    plan = NetworkPlan(name="A")
    enclosure = plan.add_device(Device(name="frame", device_type=DeviceType.ENCLOSURE))
    node = plan.add_device(Device(name="node", device_type=DeviceType.SERVER,
                                  enclosure_id=enclosure.id, enclosure_bay="Bay 1"))
    switch = plan.add_device(Device(name="sw", device_type=DeviceType.SWITCH))
    plan.add_link(Link(a_device_id=node.id, b_device_id=switch.id))
    return plan


def _summary(plan: NetworkPlan) -> list:
    names = {d.id: d.name for d in plan.devices}
    return [
        sorted((d.name, names.get(d.enclosure_id)) for d in plan.devices),
        sorted(tuple(sorted((names[ln.a_device_id], names[ln.b_device_id])))
               for ln in plan.links),
    ]


def test_saving_a_plan_that_reuses_another_plans_ids_is_refused(tmp_path):
    a = _plan_a()
    b = NetworkPlan(name="B")
    b.add_device(Device(name="copy", device_type=DeviceType.SWITCH, id=a.devices[0].id))
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        with pytest.raises(IdConflictError, match="another stored plan owns"):
            repo.save(b)
        assert _summary(repo.load(a.id)) == _summary(a)  # A keeps all its rows
        repo.save(a)  # saving a plan over itself is still fine


def test_an_import_reusing_another_plans_ids_gets_fresh_ones(tmp_path):
    """A file whose devices and links carry another stored plan's ids
    (a copy saved under a new plan id, or a crafted file) imports with new
    ids; the stored plan is untouched and the import keeps its shape."""
    a = _plan_a()
    copy = NetworkPlan(name="Copy of A")
    for device in a.devices:
        copy.add_device(device)
    for link in a.links:
        copy.add_link(link)
    path = tmp_path / "copy.netplan"
    save_project(copy, path)

    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        controller.import_project(path)
        imported = controller.plan
        assert imported.id == copy.id
        assert not {d.id for d in imported.devices} & {d.id for d in a.devices}
        assert not {ln.id for ln in imported.links} & {ln.id for ln in a.links}
        assert _summary(imported) == _summary(a)  # seats and cables remapped
        assert _summary(repo.load(a.id)) == _summary(a)
        assert _summary(repo.load(copy.id)) == _summary(a)


def test_reimporting_a_plans_own_export_keeps_its_ids(tmp_path):
    a = _plan_a()
    path = tmp_path / "a.netplan"
    save_project(a, path)
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        controller.import_project(path)
        assert [d.id for d in controller.plan.devices] == [d.id for d in a.devices]


def test_with_fresh_ids_keeps_everything_but_device_and_link_ids():
    a = _plan_a()
    fresh = a.with_fresh_ids()
    assert fresh.id == a.id and fresh.name == a.name
    assert _summary(fresh) == _summary(a)
    assert not {d.id for d in fresh.devices} & {d.id for d in a.devices}
    assert [d.interfaces for d in fresh.devices] == [d.interfaces for d in a.devices]
    assert fresh.sites is a.sites and fresh.subnets is a.subnets

