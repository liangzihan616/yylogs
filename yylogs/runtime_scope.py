# SPDX-License-Identifier: GPL-3.0-or-later
"""Identity and optional catalog checks for saved records."""
import json
from functools import lru_cache
from pathlib import Path

def entity_id(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 128:
        raise ValueError("invalid_runtime_entity_id")
    return value

def same_entity(observed, expected=None):
    value = entity_id(observed)
    if expected is not None and value != entity_id(expected):
        raise ValueError("runtime_entity_changed")
    return value

@lru_cache(maxsize=1)
def dungeon_catalog():
    file = Path(__file__).parent / "resources" / "pve_dungeons.json"
    if not file.is_file():
        return {}
    raw = json.loads(file.read_text(encoding="utf-8"))
    if raw.get("schema") != "yylogs.pve-dungeon-catalog/1" or raw.get("count") != len(raw["entries"]):
        raise ValueError("invalid_dungeon_catalog")
    entries = raw["entries"]
    for key, row in entries.items():
        if str(row.get("dungeon_sid")) != key or type(row.get("dungeon_sid")) is not int or row["dungeon_sid"] <= 0:
            raise ValueError("invalid_dungeon_catalog_row")
    return entries

def is_supported_pve_sid(value):
    return type(value) is int and str(value) in dungeon_catalog()

def is_saved_dungeon_sid(value):
    """Accept a numeric SID in a saved record; catalog membership is optional."""
    if type(value) is not int or not 0 < value <= 2**31 - 1:
        return False
    catalog = dungeon_catalog()
    return not catalog or str(value) in catalog
