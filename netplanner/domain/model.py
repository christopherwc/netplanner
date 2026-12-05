"""The NetworkPlan aggregate: devices, links, subnets, VLANs, sites, underlays.

Backed by a networkx graph for topology queries; entity objects are
stored as node/edge attributes so the rest of the app works with rich
objects rather than raw graph primitives.
"""

from __future__ import annotations

from dataclasses import replace
from itertools import islice

import networkx as nx

from .entities import (
    Device,
    Interface,
    Link,
    Site,
    Subnet,
    TextBox,
    Underlay,
    Vlan,
    negotiated_speed_mbps,
    new_id,
)


class NetworkPlan:
    def __init__(self, name: str = "Untitled plan", plan_id: str | None = None):
        self.id = plan_id or new_id()
        self.name = name
        self.graph = nx.MultiGraph()  # MultiGraph: parallel links allowed
        self.subnets: dict[str, Subnet] = {}
        self.vlans: dict[str, Vlan] = {}
        self.sites: dict[str, Site] = {}
        # Annotations are not topology, so they sit beside the graph
        # rather than inside it (see TextBox).
        self.textboxes: dict[str, TextBox] = {}
        # Background drawings (floor plans, site maps); see Underlay.
        self.underlays: dict[str, Underlay] = {}

    # -------------------------------------------------------------- underlays
    def add_underlay(self, underlay: Underlay) -> Underlay:
        """Add a background drawing; returns it for chaining."""
        self.underlays[underlay.id] = underlay
        return underlay

    def remove_underlay(self, underlay_id: str) -> None:
        """Remove a background drawing; no-op if it does not exist."""
        self.underlays.pop(underlay_id, None)

    def get_underlay(self, underlay_id: str) -> Underlay | None:
        """Look up a background drawing by id; None if absent."""
        return self.underlays.get(underlay_id)

    # -------------------------------------------------------------- textboxes
    def add_textbox(self, textbox: TextBox) -> TextBox:
        """Add a text annotation; returns it for chaining."""
        self.textboxes[textbox.id] = textbox
        return textbox

    def remove_textbox(self, textbox_id: str) -> None:
        """Remove a text annotation; no-op if it does not exist."""
        self.textboxes.pop(textbox_id, None)

    def get_textbox(self, textbox_id: str) -> TextBox | None:
        """Look up a text annotation by id; None if absent."""
        return self.textboxes.get(textbox_id)

    # ------------------------------------------------------------------ devices
    def devices_carrying_configs(self) -> list[str]:
        """Names of devices holding a config with content in it.

        Exported project files carry attached configs verbatim, by
        design — a plan that lost them when mailed would be broken. That
        makes the export a disclosure, because a running-config holds
        enable secrets, community strings and PSKs. The GUI asks before
        writing one, and this is what it asks about.

        A config attached but left empty is not a disclosure, so the
        check is on content rather than on the config existing.
        """
        return [
            device.name
            for device in self.devices
            if any(config.content.strip() for config in device.configs)
        ]

    def add_device(self, device: Device) -> Device:
        """Add a device as a graph node; returns it for chaining."""
        self.graph.add_node(device.id, device=device)
        return device

    # ------------------------------------------------- removals undo exactly
    # A device or link re-added with add_device/add_link goes to the end of
    # the node and edge order, which is the stacking and drawing order. The
    # recording removals below note where each removed piece sat instead,
    # in memory proportional to the device's cables rather than the plan,
    # and restore() puts it back there: node order, edge order and every
    # device's neighbor order come back exactly (#135). They read networkx's
    # MultiGraph storage (_node, _adj; one key dict shared by both ends of
    # a pair), kept to these few methods.
    def remove_device_recorded(self, device_id: str) -> tuple:
        """Remove a device and its links; return what restore() needs."""
        g = self.graph
        index = list(g._node).index(device_id)
        attrs = g._node[device_id]
        own = [(nbr, list(keys.items())) for nbr, keys in g._adj[device_id].items()]
        positions = {nbr: list(g._adj[nbr]).index(device_id)
                     for nbr, _ in own if nbr != device_id}
        g.remove_node(device_id)
        return ("device", device_id, index, attrs, own, positions)

    def remove_link_recorded(self, link: Link) -> tuple | None:
        """Remove a link; return what restore() needs, or None if absent."""
        g, u, v = self.graph, link.a_device_id, link.b_device_id
        if not g.has_edge(u, v, key=link.id):
            return None
        keys = g._adj[u][v]
        key_pos = list(keys).index(link.id)
        data = keys[link.id]
        pair_pos = (list(g._adj[u]).index(v), list(g._adj[v]).index(u))
        g.remove_edge(u, v, key=link.id)
        return ("link", u, v, link.id, data, key_pos, pair_pos)

    def restore(self, removal: tuple | None) -> None:
        """Put back what a recorded removal took, where it was."""
        if removal is None:
            return
        g = self.graph
        if removal[0] == "device":
            _, device_id, index, attrs, own, positions = removal
            insert_at(g._node, index, device_id, attrs)
            insert_at(g._adj, index, device_id, g.adjlist_inner_dict_factory())
            for nbr, items in own:
                # Every change goes through the command stack, so the far
                # end is there; if it ever isn't, that cable is skipped
                # rather than restored to a device that doesn't exist.
                if nbr != device_id and nbr not in g._adj:
                    continue
                keys = g.edge_key_dict_factory(items)
                g._adj[device_id][nbr] = keys
                if nbr != device_id:
                    insert_at(g._adj[nbr], positions[nbr], device_id, keys)
        else:
            _, u, v, key, data, key_pos, (pos_u, pos_v) = removal
            if v not in g._adj[u]:
                keys = g.edge_key_dict_factory()
                insert_at(g._adj[u], pos_u, v, keys)
                if u != v:
                    insert_at(g._adj[v], pos_v, u, keys)
            insert_at(g._adj[u][v], key_pos, key, data)
        # What networkx's own mutating methods do after writing storage.
        nx._clear_cache(g)

    def remove_device(self, device_id: str) -> None:
        """Remove a device; networkx also drops its incident links."""
        if self.graph.has_node(device_id):
            self.graph.remove_node(device_id)

    def with_fresh_ids(self, new_plan_id: bool = False) -> NetworkPlan:
        """A copy whose devices and links have new ids, references kept,
        and with `new_plan_id` a new plan id too.

        Used when an imported plan's ids are already taken by a stored
        plan, so it can be saved beside that plan rather than over it.
        Every other part (ports, sites, VLANs, subnets, annotations) is
        shared, not copied: ids that only mean something inside one plan
        need no change. The devices are shallow copies that share their
        port, config and component lists with this plan's: the caller
        keeps the copy and discards this plan.
        """
        fresh = NetworkPlan(name=self.name, plan_id=None if new_plan_id else self.id)
        fresh.subnets, fresh.vlans = self.subnets, self.vlans
        fresh.sites, fresh.textboxes, fresh.underlays = self.sites, self.textboxes, self.underlays
        renamed = {d.id: new_id() for d in self.devices}
        for device in self.devices:
            fresh.add_device(replace(
                device, id=renamed[device.id],
                enclosure_id=renamed.get(device.enclosure_id, device.enclosure_id)
                if device.enclosure_id else None,
            ))
        for link in self.links:
            fresh.add_link(replace(
                link, id=new_id(),
                a_device_id=renamed[link.a_device_id], b_device_id=renamed[link.b_device_id],
            ))
        return fresh

    def get_device(self, device_id: str) -> Device | None:
        """Look up a device by id; None if it does not exist."""
        data = self.graph.nodes.get(device_id)
        return data["device"] if data else None

    @property
    def devices(self) -> list[Device]:
        """All devices in insertion order."""
        return [d["device"] for _, d in self.graph.nodes(data=True)]

    def nodes_in(self, enclosure_id: str) -> list[Device]:
        """Compute nodes seated in an enclosure's bays."""
        return [d for d in self.devices if d.enclosure_id == enclosure_id]

    def seated_counts(self) -> dict[str, int]:
        """How many nodes each enclosure holds, by enclosure id, in one
        pass over the plan: len(nodes_in(id)) for every id at once, for
        callers that need it for many enclosures (#228)."""
        counts: dict[str, int] = {}
        for device in self.devices:
            if device.enclosure_id is not None:
                counts[device.enclosure_id] = counts.get(device.enclosure_id, 0) + 1
        return counts

    # -------------------------------------------------------------------- links
    def add_link(self, link: Link) -> Link:
        """Connect two existing devices.

        The link id doubles as the MultiGraph edge key so parallel links
        between the same pair stay individually addressable.

        Raises:
            ValueError: if either endpoint device is not in the plan.
        """
        missing = [d for d in (link.a_device_id, link.b_device_id) if not self.graph.has_node(d)]
        if missing:
            raise ValueError(
                f"Both devices must exist before linking them: link {link.id!r} "
                f"names {', '.join(repr(d) for d in missing)}, not in the plan"
            )
        self.graph.add_edge(link.a_device_id, link.b_device_id, key=link.id, link=link)
        return link

    def interface_for(self, device_id: str, interface_id: str | None) -> Interface | None:
        """Resolve a (device, interface) id pair to the Interface object."""
        if not interface_id:
            return None
        device = self.get_device(device_id)
        if device is None:
            return None
        return next((i for i in device.interfaces if i.id == interface_id), None)

    def derived_link_speed(self, link: Link) -> float | None:
        """Speed a link would run at, given its interfaces' line rates."""
        return negotiated_speed_mbps(
            self.interface_for(link.a_device_id, link.a_interface_id),
            self.interface_for(link.b_device_id, link.b_interface_id),
        )

    def recompute_auto_link_speeds(self) -> list[str]:
        """Refresh every auto-tracking link's speed from its interfaces.

        Called after an interface edit so that changing a port's type
        updates the links attached to it. Links whose bandwidth was
        entered by hand (bandwidth_auto False) are left untouched.

        Returns the ids of links whose speed actually changed, so
        callers can report or log what moved.
        """
        changed = []
        for link in self.links:
            if not link.bandwidth_auto:
                continue
            derived = self.derived_link_speed(link)
            if derived != link.bandwidth_mbps:
                link.bandwidth_mbps = derived
                changed.append(link.id)
        return changed

    def peer_speeds_for(self, device: Device) -> dict[str, float | None]:
        """For each of a device's ports, the rate of the port it faces.

        The interfaces table shows what a port will negotiate while it
        is being edited, and that needs the far end's rate. None means
        nothing is patched into that port, or the far end has no rate of
        its own. The far port is resolved as derived_link_speed resolves
        it, on the link's own far device (interface_for), so a port on
        some other device never counts (#184).
        """
        ports = {iface.id for iface in device.interfaces}
        peers: dict[str, float | None] = {iface.id: None for iface in device.interfaces}
        for link in self.links:
            for near_device, near, far_device, far in (
                (link.a_device_id, link.a_interface_id, link.b_device_id, link.b_interface_id),
                (link.b_device_id, link.b_interface_id, link.a_device_id, link.a_interface_id),
            ):
                if near_device == device.id and near in ports and far is not None:
                    far_iface = self.interface_for(far_device, far)
                    peers[near] = far_iface.speed_mbps if far_iface else None
        return peers

    def linked_interface_ids(self, device: Device) -> set[str]:
        """Ids of a device's ports that have a cable plugged in."""
        ports = {iface.id for iface in device.interfaces}
        return {
            end
            for link in self.links
            for end in (link.a_interface_id, link.b_interface_id)
            if end in ports
        }

    def get_link(self, link_id: str) -> Link | None:
        """Look up a link by id; None if absent.

        Links live as keyed edge attributes, so this scans rather than
        indexing — plans are small enough that a dict mirror would be
        state to keep in sync for no measurable gain.
        """
        return next((link for link in self.links if link.id == link_id), None)

    def remove_link(self, link: Link) -> None:
        if self.graph.has_edge(link.a_device_id, link.b_device_id, key=link.id):
            self.graph.remove_edge(link.a_device_id, link.b_device_id, key=link.id)

    @property
    def links(self) -> list[Link]:
        """All links across all device pairs."""
        return [d["link"] for _, _, d in self.graph.edges(data=True)]

    # ---------------------------------------------------- subnets/vlans/sites
    def add_subnet(self, subnet: Subnet) -> Subnet:
        self.subnets[subnet.id] = subnet
        return subnet

    def add_vlan(self, vlan: Vlan) -> Vlan:
        self.vlans[vlan.id] = vlan
        return vlan

    def get_site(self, site_id: str) -> Site | None:
        """Look up a site by id; None if absent."""
        return self.sites.get(site_id)

    def remove_site(self, site_id: str) -> None:
        """Remove a site; no-op if it does not exist. Devices are untouched."""
        self.sites.pop(site_id, None)

    def devices_in_site(self, site_id: str) -> list[Device]:
        """Devices whose position falls inside the site's box.

        Membership is computed from geometry rather than stored, so
        dragging a device into or out of a site changes what the site
        contains without any extra bookkeeping.
        """
        site = self.sites.get(site_id)
        if site is None:
            return []
        return [d for d in self.devices if site.contains_point(d.x, d.y)]

    def add_site(self, site: Site) -> Site:
        self.sites[site.id] = site
        return site

    # ------------------------------------------------------------------ queries
    def neighbors(self, device_id: str) -> list[Device]:
        """Devices directly linked to the given device."""
        return [self.graph.nodes[n]["device"] for n in self.graph.neighbors(device_id)]

    def isolated_devices(self) -> list[Device]:
        """Devices with no links at all (flagged by the validator)."""
        return [self.graph.nodes[n]["device"] for n in nx.isolates(self.graph)]


def insert_at(mapping: dict, position: int, key, value) -> None:
    """Put key: value at `position` in a dict's order (dicts keep it).

    Only the entries after `position` move, so restoring near the end of
    the order (the usual case) stays cheap on a large plan.
    """
    tail = [(k, mapping.pop(k)) for k in list(islice(mapping, position, None))]
    mapping[key] = value
    mapping.update(tail)
