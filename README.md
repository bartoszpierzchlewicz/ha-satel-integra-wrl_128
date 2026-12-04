# Satel Integra (WRL)

Custom Home Assistant integration for Satel Integra alarm panels with an ETHM
module (tested on Integra 128-WRL). Local push over the ETHM integration port
(default 7094), config flow, one coordinator, alarm panels per partition,
zone/output/tamper binary sensors, cover/button/sensor platforms and a
`rescan_names` action.

Domain: `satel_integra_wrl`. It deliberately differs from the core
`satel_integra` integration, so Home Assistant no longer reports
"custom integration that replaces a core component".

## Settings file
What the panel cannot tell us (which partitions each arm mode arms, which
outputs drive a shutter or a gate remote) is read from
`<config>/satel_integra_wrl.yaml`, so none of it lives in the repository. See
`satel_integra_wrl.yaml.example`. The file is optional; if it is invalid the
integration keeps monitoring the alarm and raises a repair issue.

## Install
HACS -> Custom repositories -> this repo (category *Integration*), or copy
`custom_components/satel_integra_wrl` to `<config>/custom_components/`.
Restart, then add *Satel Integra (WRL)* under Devices & services.

The ETHM port accepts a single client: do not run this together with another
integration or AppDaemon app talking to the same panel.

## Migrating an existing `satel_integra` install (keeps all entity IDs)
Entities are bound to the config entry id and unique_ids, not to the domain,
so they can be re-pointed without renaming:

1. Back up Home Assistant (at least `.storage`).
2. Stop core: `ha core stop`.
3. `python3 tools/migrate_domain.py /config` (dry run), then
   `python3 tools/migrate_domain.py /config --apply`.
4. Replace `custom_components/satel_integra` with
   `custom_components/satel_integra_wrl` and start core.

Stored panel names live under the old `satel_integra.*` storage keys on
purpose; they are read as before.
