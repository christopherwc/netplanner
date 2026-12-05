"""Published JSON Schemas for NetPlanner's file formats.

netplan-v1.schema.json describes the .netplan project file, format
version 1, for other tools that read or write plans. The equipment
catalog's files have three: catalog-v1.schema.json for a vendor's
template file (netplanner/domain/catalog/<vendor>.json),
catalog-parts-v1.schema.json for the shared server part pools
(parts.json) and catalog-optics-v1.schema.json for the optics tables
(optics.json). They ship as package data, so an installed NetPlanner
carries them; read them with importlib.resources.files("netplanner.schemas").
"""
