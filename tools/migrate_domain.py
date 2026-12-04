#!/usr/bin/env python3
"""One-off migration: move an existing install from the core/custom domain
`satel_integra` to `satel_integra_wrl` WITHOUT changing entity IDs.

It rewrites three registry files in <config>/.storage:
  core.config_entries  - entry domain
  core.entity_registry - entity platform (entity_id and unique_id untouched)
  core.device_registry - device identifiers
The config entry id stays the same, and unique_ids are derived from it, so
entities, history, areas, labels, automations and dashboards keep working.

Run with Home Assistant CORE STOPPED (e.g. `ha core stop`), then start it.
Back up .storage first. Idempotent. Usage:
  migrate_domain.py /config            # dry run, prints what would change
  migrate_domain.py /config --apply    # writes files (keeps *.bak-satel)
"""
import json, shutil, sys
from pathlib import Path

OLD, NEW = "satel_integra", "satel_integra_wrl"


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def save(p, data):
    shutil.copy2(p, p.with_name(p.name + ".bak-satel"))
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main():
    cfg = Path(sys.argv[1]) / ".storage"
    apply = "--apply" in sys.argv
    out = {}

    p = cfg / "core.config_entries"
    d = load(p)
    n = 0
    for e in d["data"]["entries"]:
        if e["domain"] == OLD:
            e["domain"] = NEW
            n += 1
    out["config entries"] = n
    files = {p: d}

    p = cfg / "core.entity_registry"
    d = load(p)
    n = 0
    for key in ("entities", "deleted_entities"):
        for e in d["data"].get(key, []):
            if e.get("platform") == OLD:
                e["platform"] = NEW
                n += 1
    out["entity registry rows"] = n
    files[p] = d

    p = cfg / "core.device_registry"
    d = load(p)
    n = 0
    for key in ("devices", "deleted_devices"):
        for dev in d["data"].get(key, []):
            ids = dev.get("identifiers", [])
            new_ids = [[NEW, i[1]] if i[0] == OLD else i for i in ids]
            if new_ids != ids:
                dev["identifiers"] = new_ids
                n += 1
    out["devices"] = n
    files[p] = d

    for k, v in out.items():
        print(f"{k}: {v}")
    if apply:
        for p, d in files.items():
            save(p, d)
        print("written (backups: *.bak-satel)")
    else:
        print("dry run - nothing written")


main()
