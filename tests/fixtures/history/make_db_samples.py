"""Build the plans.db samples, into a directory other than this one.

The two .db files beside this script are permanent fixtures: synthetic
plans in the database schema of a past build, which every later build
must still open. This script is how they were made, kept so a reviewer
can see exactly what is in each binary: the DDL is the text SQLAlchemy
emitted for that schema, copied from sqlite_master, and the rows are
the JSON the repository of that era stored. Only the standard library
is used, so the script doesn't depend on the code it pins.

It builds into the directory it is given, never this one, and refuses
to overwrite a file. A sample is never rebuilt or edited: a schema
change gets a new sample, with its DDL and rows added here, built into
an empty directory and copied in on its own (see README.md). The
committed .db files are the record; this script is the explanation,
and tests/test_format_history.py checks the two still agree.

    python tests/fixtures/history/make_db_samples.py <empty-directory>
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# 99e6573 (2026-08-19) to the parent of 519a8fc (2026-12-05): no
# plans.saved_at. Byte for byte what create_all() wrote then.
DDL_BEFORE_SAVED_AT = (
    "CREATE TABLE plans (\n"
    "\tid VARCHAR(32) NOT NULL, \n"
    "\tname VARCHAR(255) NOT NULL, \n"
    "\tmeta JSON NOT NULL, \n"
    "\tPRIMARY KEY (id)\n"
    ")",
    "CREATE TABLE devices (\n"
    "\tid VARCHAR(32) NOT NULL, \n"
    "\tplan_id VARCHAR(32) NOT NULL, \n"
    "\tpayload JSON NOT NULL, \n"
    "\tPRIMARY KEY (id), \n"
    "\tFOREIGN KEY(plan_id) REFERENCES plans (id)\n"
    ")",
    "CREATE TABLE links (\n"
    "\tid VARCHAR(32) NOT NULL, \n"
    "\tplan_id VARCHAR(32) NOT NULL, \n"
    "\tpayload JSON NOT NULL, \n"
    "\tPRIMARY KEY (id), \n"
    "\tFOREIGN KEY(plan_id) REFERENCES plans (id)\n"
    ")",
)

# 519a8fc (2026-12-05) on: plans.saved_at, as a new database gets it.
DDL_SAVED_AT = (
    "CREATE TABLE plans (\n"
    "\tid VARCHAR(32) NOT NULL, \n"
    "\tname VARCHAR(255) NOT NULL, \n"
    "\tmeta JSON NOT NULL, \n"
    "\tsaved_at VARCHAR(32), \n"
    "\tPRIMARY KEY (id)\n"
    ")",
    DDL_BEFORE_SAVED_AT[1],
    DDL_BEFORE_SAVED_AT[2],
)

# The underlay pictures: a 1x1 PNG each.
PNG_GREY = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGM4ceIEAAS0Al"
            "kWLoFAAAAAAElFTkSuQmCC")
PNG_SLATE = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGPQsAkAAAFEAL"
             "WiahrSAAAAAElFTkSuQmCC")


# Before saved_at. Two plans, each stored by the repository of its day:
# - Head office, saved by 99e6573: payloads in the scaffold's shape (no
#   status, VLAN fields, MAC or rate on a port, no bandwidth_auto on a
#   link) and meta holding only subnets, VLANs and sites.
# - Warehouse, saved by 38a41d1: ports with a stated rate, config
#   attachments, text boxes and underlays in meta, and no
#   device_order or link_order, which arrived with e5917ad.
PLANS_BEFORE_SAVED_AT = [{'id': '11000000000000000000000000000001',
  'name': 'Head office (stored 2026-08-19)',
  'meta': {'subnets': [{'cidr': '192.0.2.0/24',
                        'name': 'branch-lan',
                        'vlan_id': '11010000000000000000000000000001',
                        'id': '11020000000000000000000000000001'},
                       {'cidr': '198.51.100.0/30',
                        'name': 'wan',
                        'vlan_id': None,
                        'id': '11020000000000000000000000000002'}],
           'vlans': [{'vlan_id': 10,
                      'name': 'Users',
                      'id': '11010000000000000000000000000001'}],
           'sites': [{'name': 'Branch office',
                      'id': '11030000000000000000000000000001',
                      'notes': 'Ground floor comms room'}]},
  'devices': [{'name': 'branch-rtr',
               'device_type': 'router',
               'site_id': '11030000000000000000000000000001',
               'interfaces': [{'name': 'ge-0/0/0',
                               'ip_address': '192.0.2.1/24',
                               'subnet_id': '11020000000000000000000000000001',
                               'id': '11050000000000000000000000000001'},
                              {'name': 'ge-0/0/1',
                               'ip_address': '198.51.100.2/30',
                               'subnet_id': '11020000000000000000000000000002',
                               'id': '11050000000000000000000000000002'}],
               'x': 0.0,
               'y': 0.0,
               'notes': 'Edge router',
               'id': '11040000000000000000000000000001'},
              {'name': 'branch-sw',
               'device_type': 'switch',
               'site_id': '11030000000000000000000000000001',
               'interfaces': [{'name': 'gi1',
                               'ip_address': None,
                               'subnet_id': None,
                               'id': '11050000000000000000000000000003'},
                              {'name': 'gi2',
                               'ip_address': None,
                               'subnet_id': None,
                               'id': '11050000000000000000000000000004'}],
               'x': 250.0,
               'y': 0.0,
               'notes': '',
               'id': '11040000000000000000000000000002'},
              {'name': 'desk-01',
               'device_type': 'workstation',
               'site_id': None,
               'interfaces': [{'name': 'eth0',
                               'ip_address': '192.0.2.20/24',
                               'subnet_id': '11020000000000000000000000000001',
                               'id': '11050000000000000000000000000005'}],
               'x': 500.0,
               'y': 0.0,
               'notes': '',
               'id': '11040000000000000000000000000003'}],
  'links': [{'a_device_id': '11040000000000000000000000000001',
             'b_device_id': '11040000000000000000000000000002',
             'a_interface_id': '11050000000000000000000000000001',
             'b_interface_id': '11050000000000000000000000000003',
             'link_type': 'ethernet',
             'bandwidth_mbps': 1000,
             'label': 'lan uplink',
             'id': '11060000000000000000000000000001'},
            {'a_device_id': '11040000000000000000000000000002',
             'b_device_id': '11040000000000000000000000000003',
             'a_interface_id': '11050000000000000000000000000004',
             'b_interface_id': '11050000000000000000000000000005',
             'link_type': 'ethernet',
             'bandwidth_mbps': None,
             'label': '',
             'id': '11060000000000000000000000000002'}]},
 {'id': '14000000000000000000000000000001',
  'name': 'Warehouse (stored 2026-10-28)',
  'meta': {'subnets': [{'cidr': '198.51.100.0/25',
                        'name': 'staff',
                        'vlan_id': '14010000000000000000000000000001',
                        'id': '14020000000000000000000000000001'},
                       {'cidr': '198.51.100.128/25',
                        'name': 'guest',
                        'vlan_id': '14010000000000000000000000000002',
                        'id': '14020000000000000000000000000002'}],
           'vlans': [{'vlan_id': 30,
                      'name': 'Staff',
                      'id': '14010000000000000000000000000001'},
                     {'vlan_id': 40,
                      'name': 'Guest',
                      'id': '14010000000000000000000000000002'}],
           'sites': [{'name': 'Warehouse',
                      'x': -60.0,
                      'y': -60.0,
                      'width': 820.0,
                      'height': 420.0,
                      'color': '#6a1b9a',
                      'id': '14030000000000000000000000000001',
                      'notes': 'Loading dock side'}],
           'textboxes': [{'text': 'AP height 4 m',
                          'x': 520.0,
                          'y': 200.0,
                          'width': 140.0,
                          'font_size': 10,
                          'bold': False,
                          'color': '#37474f',
                          'id': '14070000000000000000000000000001'}],
           'underlays': [{'image_png_b64': PNG_GREY,
                          'name': 'warehouse-floor.png',
                          'x': -80.0,
                          'y': -80.0,
                          'width': 900.0,
                          'height': 500.0,
                          'opacity': 0.35,
                          'locked': True,
                          'id': '14090000000000000000000000000001'}]},
  'devices': [{'name': 'wh-gw',
               'device_type': 'router',
               'site_id': '14030000000000000000000000000001',
               'interfaces': [{'name': 'ether1',
                               'ip_address': '198.51.100.1/25',
                               'mac_address': '02:00:00:00:04:01',
                               'subnet_id': '14020000000000000000000000000001',
                               'vlan_mode': 'trunk',
                               'access_vlan': 1,
                               'trunk_vlans': [30, 40],
                               'max_speed_mbps': 1000,
                               'id': '14050000000000000000000000000001'},
                              {'name': 'sfp1',
                               'ip_address': None,
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': None,
                               'vlan_mode': 'access',
                               'access_vlan': 1,
                               'trunk_vlans': [],
                               'max_speed_mbps': 10000,
                               'id': '14050000000000000000000000000002'}],
               'x': 0.0,
               'y': 0.0,
               'notes': '',
               'device_model': 'Example hEX',
               'loopback_ip': '198.51.100.254/32',
               'native_vlan': 1,
               'status': 'active',
               'configs': [{'filename': 'wh-gw.rsc',
                            'content': '/system identity set name=wh-gw\n',
                            'config_format': 'mikrotik',
                            'source_path': 'configs/wh-gw.rsc',
                            'id': '14080000000000000000000000000001'}],
               'id': '14040000000000000000000000000001'},
              {'name': 'wh-ap-1',
               'device_type': 'access_point',
               'site_id': '14030000000000000000000000000001',
               'interfaces': [{'name': 'eth0',
                               'ip_address': None,
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': None,
                               'vlan_mode': 'trunk',
                               'access_vlan': 1,
                               'trunk_vlans': [30, 40],
                               'max_speed_mbps': 2500,
                               'id': '14050000000000000000000000000003'},
                              {'name': 'radio0',
                               'ip_address': None,
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': None,
                               'vlan_mode': 'access',
                               'access_vlan': 1,
                               'trunk_vlans': [],
                               'max_speed_mbps': None,
                               'id': '14050000000000000000000000000004'}],
               'x': 300.0,
               'y': 0.0,
               'notes': '',
               'device_model': '',
               'loopback_ip': None,
               'native_vlan': 30,
               'status': 'planned',
               'configs': [],
               'id': '14040000000000000000000000000002'}],
  'links': [{'a_device_id': '14040000000000000000000000000001',
             'b_device_id': '14040000000000000000000000000002',
             'a_interface_id': '14050000000000000000000000000001',
             'b_interface_id': '14050000000000000000000000000003',
             'link_type': 'ethernet',
             'bandwidth_mbps': 1000,
             'bandwidth_auto': True,
             'label': 'poe',
             'id': '14060000000000000000000000000001'}]}]

# With saved_at. Two plans in the current shape, saved by ab30dd4:
# - Data room: every kind of object, a fitted module, server parts, an
#   enclosure, and fractional (kilobit) rates on a port and a link.
# - Rack row: restacked and saved again, so its device rows stay in the
#   order first inserted while device_order holds the new stacking
#   (#123): the repository must follow device_order.
PLANS_CURRENT = [{'id': '15000000000000000000000000000001',
  'name': 'Data room (stored 2026-12-05)',
  'meta': {'subnets': [{'cidr': '203.0.113.0/25',
                        'name': 'servers',
                        'vlan_id': '15010000000000000000000000000001',
                        'id': '15020000000000000000000000000001'}],
           'vlans': [{'vlan_id': 100,
                      'name': 'Servers',
                      'id': '15010000000000000000000000000001'},
                     {'vlan_id': 200,
                      'name': 'Security',
                      'id': '15010000000000000000000000000002'}],
           'sites': [{'name': 'Data room',
                      'x': -50.0,
                      'y': -50.0,
                      'width': 900.0,
                      'height': 500.0,
                      'color': '#00838f',
                      'id': '15030000000000000000000000000001',
                      'notes': 'Row B'}],
           'textboxes': [{'text': 'Rack B4',
                          'x': 10.0,
                          'y': -30.0,
                          'width': 150.0,
                          'font_size': 14,
                          'bold': True,
                          'color': '#c62828',
                          'id': '15070000000000000000000000000001'}],
           'underlays': [{'image_png_b64': PNG_SLATE,
                          'name': 'row-b.png',
                          'x': -100.0,
                          'y': -100.0,
                          'width': 1000.0,
                          'height': 600.0,
                          'opacity': 0.4,
                          'locked': False,
                          'id': '15090000000000000000000000000001'}],
           'device_order': ['15040000000000000000000000000001',
                            '15040000000000000000000000000002',
                            '15040000000000000000000000000003',
                            '15040000000000000000000000000004'],
           'link_order': ['15060000000000000000000000000001',
                          '15060000000000000000000000000002']},
  'saved_at': '2026-12-05T16:20:00+00:00',
  'devices': [{'name': 'dc-core',
               'device_type': 'switch',
               'site_id': '15030000000000000000000000000001',
               'interfaces': [{'name': 'Ethernet1/1',
                               'ip_address': '203.0.113.1/25',
                               'mac_address': '02:00:00:00:05:01',
                               'subnet_id': '15020000000000000000000000000001',
                               'vlan_mode': 'trunk',
                               'access_vlan': 1,
                               'trunk_vlans': [100, 200],
                               'max_speed_mbps': 10000,
                               'terminal': False,
                               'cage': 'SFP+',
                               'transceiver': {'model': '10GBASE-SR',
                                               'standard': '10GBASE-SR',
                                               'form': 'SFP+',
                                               'rate_mbps': 10000,
                                               'media': 'mmf',
                                               'manufacturer': '',
                                               'connector': 'LC duplex',
                                               'wavelength_nm': 850,
                                               'reach_m': {'om3': 300.0, 'om4': 400.0}},
                               'id': '15050000000000000000000000000001'},
                              {'name': 'Serial0/0',
                               'ip_address': None,
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': None,
                               'vlan_mode': 'access',
                               'access_vlan': 1,
                               'trunk_vlans': [],
                               'max_speed_mbps': 1.544,
                               'terminal': False,
                               'cage': None,
                               'transceiver': None,
                               'id': '15050000000000000000000000000002'},
                              {'name': 'Console',
                               'ip_address': None,
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': None,
                               'vlan_mode': 'access',
                               'access_vlan': 1,
                               'trunk_vlans': [],
                               'max_speed_mbps': None,
                               'terminal': True,
                               'cage': None,
                               'transceiver': None,
                               'id': '15050000000000000000000000000003'}],
               'x': 0.0,
               'y': 0.0,
               'notes': '',
               'device_model': 'Example S32',
               'manufacturer': 'Example',
               'loopback_ip': '203.0.113.126/32',
               'native_vlan': 100,
               'status': 'active',
               'configs': [{'filename': 'dc-core.cfg',
                            'content': 'set system host-name dc-core\n',
                            'config_format': 'ubiquiti',
                            'source_path': 'configs/dc-core.cfg',
                            'id': '15080000000000000000000000000001'}],
               'components': [],
               'enclosure_id': None,
               'enclosure_bay': '',
               'id': '15040000000000000000000000000001'},
              {'name': 'chassis-1',
               'device_type': 'enclosure',
               'site_id': '15030000000000000000000000000001',
               'interfaces': [],
               'x': 300.0,
               'y': 0.0,
               'notes': '',
               'device_model': '',
               'manufacturer': '',
               'loopback_ip': None,
               'native_vlan': 1,
               'status': 'active',
               'configs': [],
               'components': [],
               'enclosure_id': None,
               'enclosure_bay': '',
               'id': '15040000000000000000000000000002'},
              {'name': 'blade-1',
               'device_type': 'server',
               'site_id': '15030000000000000000000000000001',
               'interfaces': [{'name': 'eth0',
                               'ip_address': '203.0.113.10/25',
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': '15020000000000000000000000000001',
                               'vlan_mode': 'access',
                               'access_vlan': 1,
                               'trunk_vlans': [],
                               'max_speed_mbps': 10000,
                               'terminal': False,
                               'cage': 'SFP+',
                               'transceiver': None,
                               'id': '15050000000000000000000000000004'}],
               'x': 300.0,
               'y': 200.0,
               'notes': '',
               'device_model': '',
               'manufacturer': '',
               'loopback_ip': None,
               'native_vlan': 1,
               'status': 'planned',
               'configs': [],
               'components': [{'kind': 'cpu',
                               'model': 'Example CPU 32c',
                               'quantity': 2,
                               'slot': '',
                               'detail': '32 cores',
                               'capacity_gb': None,
                               'cores': 32,
                               'form': '',
                               'interface_ids': [],
                               'id': '150a0000000000000000000000000001'},
                              {'kind': 'drive',
                               'model': 'Example SSD 3.84TB',
                               'quantity': 1,
                               'slot': 'Bay 0',
                               'detail': '',
                               'capacity_gb': 3840.0,
                               'cores': None,
                               'form': '2.5in',
                               'interface_ids': [],
                               'id': '150a0000000000000000000000000002'},
                              {'kind': 'nic',
                               'model': 'Example NIC 2x10G',
                               'quantity': 1,
                               'slot': '',
                               'detail': '',
                               'capacity_gb': None,
                               'cores': None,
                               'form': '',
                               'interface_ids': ['15050000000000000000000000000004'],
                               'id': '150a0000000000000000000000000003'}],
               'enclosure_id': '15040000000000000000000000000002',
               'enclosure_bay': 'Bay 1',
               'id': '15040000000000000000000000000003'},
              {'name': 'cam-dock-1',
               'device_type': 'security_camera',
               'site_id': None,
               'interfaces': [{'name': 'eth0',
                               'ip_address': None,
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': None,
                               'vlan_mode': 'access',
                               'access_vlan': 200,
                               'trunk_vlans': [],
                               'max_speed_mbps': 100,
                               'terminal': False,
                               'cage': None,
                               'transceiver': None,
                               'id': '15050000000000000000000000000005'}],
               'x': 600.0,
               'y': 0.0,
               'notes': '',
               'device_model': '',
               'manufacturer': '',
               'loopback_ip': None,
               'native_vlan': 1,
               'status': 'broken',
               'configs': [],
               'components': [],
               'enclosure_id': None,
               'enclosure_bay': '',
               'id': '15040000000000000000000000000004'}],
  'links': [{'a_device_id': '15040000000000000000000000000001',
             'b_device_id': '15040000000000000000000000000003',
             'a_interface_id': '15050000000000000000000000000001',
             'b_interface_id': '15050000000000000000000000000004',
             'link_type': 'fiber',
             'bandwidth_mbps': 10000,
             'bandwidth_auto': False,
             'label': 'uplink',
             'cable': 'om4',
             'length_m': 30.0,
             'id': '15060000000000000000000000000001'},
            {'a_device_id': '15040000000000000000000000000001',
             'b_device_id': '15040000000000000000000000000004',
             'a_interface_id': '15050000000000000000000000000002',
             'b_interface_id': '15050000000000000000000000000005',
             'link_type': 'serial',
             'bandwidth_mbps': 1.544,
             'bandwidth_auto': False,
             'label': 't1 handoff',
             'cable': None,
             'length_m': None,
             'id': '15060000000000000000000000000002'}]},
 {'id': '16000000000000000000000000000001',
  'name': 'Rack row (stored 2026-12-05)',
  'meta': {'subnets': [],
           'vlans': [],
           'sites': [],
           'textboxes': [],
           'underlays': [],
           'device_order': ['16040000000000000000000000000003',
                            '16040000000000000000000000000001',
                            '16040000000000000000000000000002'],
           'link_order': ['16060000000000000000000000000001']},
  'saved_at': '2026-12-05T16:45:00+00:00',
  'devices': [{'name': 'rack-sw-1',
               'device_type': 'switch',
               'site_id': None,
               'interfaces': [{'name': 'ge0',
                               'ip_address': None,
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': None,
                               'vlan_mode': 'access',
                               'access_vlan': 1,
                               'trunk_vlans': [],
                               'max_speed_mbps': 1000,
                               'terminal': False,
                               'cage': None,
                               'transceiver': None,
                               'id': '16050000000000000000000000000001'}],
               'x': 200.0,
               'y': 0.0,
               'notes': '',
               'device_model': '',
               'manufacturer': '',
               'loopback_ip': None,
               'native_vlan': 1,
               'status': 'active',
               'configs': [],
               'components': [],
               'enclosure_id': None,
               'enclosure_bay': '',
               'id': '16040000000000000000000000000001'},
              {'name': 'rack-sw-2',
               'device_type': 'switch',
               'site_id': None,
               'interfaces': [{'name': 'ge0',
                               'ip_address': None,
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': None,
                               'vlan_mode': 'access',
                               'access_vlan': 1,
                               'trunk_vlans': [],
                               'max_speed_mbps': 1000,
                               'terminal': False,
                               'cage': None,
                               'transceiver': None,
                               'id': '16050000000000000000000000000002'}],
               'x': 400.0,
               'y': 0.0,
               'notes': '',
               'device_model': '',
               'manufacturer': '',
               'loopback_ip': None,
               'native_vlan': 1,
               'status': 'active',
               'configs': [],
               'components': [],
               'enclosure_id': None,
               'enclosure_bay': '',
               'id': '16040000000000000000000000000002'},
              {'name': 'rack-sw-3',
               'device_type': 'switch',
               'site_id': None,
               'interfaces': [{'name': 'ge0',
                               'ip_address': None,
                               'mac_address': '00:00:00:00:00:00',
                               'subnet_id': None,
                               'vlan_mode': 'access',
                               'access_vlan': 1,
                               'trunk_vlans': [],
                               'max_speed_mbps': 1000,
                               'terminal': False,
                               'cage': None,
                               'transceiver': None,
                               'id': '16050000000000000000000000000003'}],
               'x': 600.0,
               'y': 0.0,
               'notes': '',
               'device_model': '',
               'manufacturer': '',
               'loopback_ip': None,
               'native_vlan': 1,
               'status': 'active',
               'configs': [],
               'components': [],
               'enclosure_id': None,
               'enclosure_bay': '',
               'id': '16040000000000000000000000000003'}],
  'links': [{'a_device_id': '16040000000000000000000000000001',
             'b_device_id': '16040000000000000000000000000002',
             'a_interface_id': '16050000000000000000000000000001',
             'b_interface_id': '16050000000000000000000000000002',
             'link_type': 'ethernet',
             'bandwidth_mbps': None,
             'bandwidth_auto': True,
             'label': '',
             'cable': None,
             'length_m': None,
             'id': '16060000000000000000000000000001'}]}]

# Each sample: its file name, its DDL, and its plans. A plan's devices
# and links are inserted in the order listed, which is the order the
# repository reads them back in when a plan has no device_order.
SAMPLES = (
    ("plans-2026-08-19-before-saved-at.db", DDL_BEFORE_SAVED_AT, PLANS_BEFORE_SAVED_AT),
    ("plans-2026-12-05-saved-at.db", DDL_SAVED_AT, PLANS_CURRENT),
)

_INSERT_PLAN = "INSERT INTO plans (id, name, meta) VALUES (?, ?, ?)"
_INSERT_PLAN_SAVED_AT = "INSERT INTO plans (id, name, meta, saved_at) VALUES (?, ?, ?, ?)"
_INSERT_DEVICE = "INSERT INTO devices (id, plan_id, payload) VALUES (?, ?, ?)"
_INSERT_LINK = "INSERT INTO links (id, plan_id, payload) VALUES (?, ?, ?)"


def _json(value: object) -> str:
    """JSON text as SQLAlchemy's JSON column type writes it."""
    return json.dumps(value)


def build(path: Path, ddl: tuple[str, ...], plans: list[dict]) -> None:
    """Write one sample to `path`, which must not exist yet."""
    if path.exists():
        raise FileExistsError(
            f"{path.name} exists. A sample is never rebuilt: add a new one instead "
            f"(see README.md)")
    con = sqlite3.connect(path)
    try:
        _fill(con, ddl, plans)
        con.execute("VACUUM")
    except BaseException:
        con.close()
        path.unlink(missing_ok=True)  # no half-built sample left behind
        raise
    con.close()


def _fill(con: sqlite3.Connection, ddl: tuple[str, ...], plans: list[dict]) -> None:
    """Create the tables and insert the plans, in one transaction."""
    with con:
        for statement in ddl:
            con.execute(statement)
        for plan in plans:
            if "saved_at" in plan:
                con.execute(_INSERT_PLAN_SAVED_AT, (plan["id"], plan["name"],
                                                    _json(plan["meta"]), plan["saved_at"]))
            else:
                con.execute(_INSERT_PLAN, (plan["id"], plan["name"], _json(plan["meta"])))
            for device in plan["devices"]:
                con.execute(_INSERT_DEVICE, (device["id"], plan["id"], _json(device)))
            for link in plan["links"]:
                con.execute(_INSERT_LINK, (link["id"], plan["id"], _json(link)))


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(f"usage: {Path(argv[0]).name} <empty-directory>", file=sys.stderr)
        return 2
    folder = Path(argv[1])
    if folder.resolve() == HERE:
        print("Refusing to build into the fixture directory: the samples there are "
              "never rebuilt. Build into an empty directory and copy a new sample in "
              "(see README.md).", file=sys.stderr)
        return 2
    for name, ddl, plans in SAMPLES:
        build(folder / name, ddl, plans)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
