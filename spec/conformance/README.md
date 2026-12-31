# MolHub conformance vectors

The YAML files in `vectors/` are the language-neutral behavioral contract for
MolHub clients. They contain data only. Python and TypeScript test runners read
the same files; neither runner owns or rewrites them.

Stable error codes used by the vectors:

- `invalid_coordinate` (including malformed family IDs)
- `unknown_artifact` (missing pin or head override)
- `family_mismatch` (resolved pins in different families)
- `invalid_digest`
- `invalid_manifest`
- `invalid_profile`
- `duplicate_role`
- `all_locators_failed`

To change shared behavior, edit or add a vector first, then update every client
until both runners pass. Human-readable exception text is deliberately not part
of this contract.

The shared cases cover coordinate normalization, digest parsing and hashing,
the complete cache-relative path, manifest validation, typed profiles and projection, registry resolution and
search ordering, family navigation and pinned comparisons, and ordered source
fallback. Driver discovery and browser/Node module boundaries remain
language-specific and are covered by their own tests.

`required-cases.json` pins the exact inventory by filename and case name. Add each new
identity there alongside its vector. Both runners compare discovered case identities
with this inventory and the tests registered for them. `profile-yaml.json` separately
pins raw parameter spellings for Python's manifest loader and registry-tools, before
any mapping key can be converted to a JavaScript property name.

The `authored.yaml` cases carry raw YAML strings so the client loader sees
the original scalar spellings. Successful authored cases pin all projected
artifacts, including byte counts, role names and ordered sources.
