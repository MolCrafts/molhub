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
- `duplicate_role`
- `all_locators_failed`

To change shared behavior, edit or add a vector first, then update every client
until both runners pass. Human-readable exception text is deliberately not part
of this contract.

The shared cases cover coordinate normalization, digest parsing and hashing,
the complete cache-relative path, manifest validation, registry resolution and
search ordering, family navigation and pinned comparisons, and ordered source
fallback. Driver discovery and browser/Node module boundaries remain
language-specific and are covered by their own tests.

`required-cases.json` pins the minimum inventory by filename and case name.
Keep existing identities when adding cases. Both runners check inclusion of
that inventory and compare every discovered case with the registered tests.
The `authored.yaml` cases carry raw YAML strings so the client loader sees
the original scalar spellings. Successful authored cases pin all projected
artifacts, including byte counts, role names and ordered sources.

Registry lifecycle failures use the stable codes under `failures` in
`registry-snapshots.yaml`. The key names the triggering condition and the
value is the SDK error code printed on CLI stderr. Aggregate mutations in
`cases` use the same codes and reuse `duplicate_role`. The regression checks
the shared states, HTTP transcript and retained revision across both clients.

`http-locators.yaml` applies each URL to both an authored artifact and a registry
entry. Cases without an error must preserve the URL. Invalid cases must fail
manifest validation and report `invalid_registry` for the aggregate.


Project intent uses `invalid_project` for syntax and shape, then
`invalid_coordinate`, `duplicate_coordinate`, `duplicate_role` and
`entry_missing` for pin and edit errors. Registry validation reports
`unknown_artifact` or `unknown_role`. Filesystem errors use `project_exists`,
`project_missing` and `project_io_error`. Compare normalized entries and
canonical TOML bytes, including the final LF.

An invalid role collection returned by an SDK lookup is `invalid_project`.
Only the missing-pin sentinel (`None` in Python, `undefined` in Node) gives
`unknown_artifact`. Malformed registry files fail at CLI ingestion with
`project_io_error` before resolution. Keep the per-file counts in
`packages/typescript/test/conformance.test.ts` in sync with intentional changes.
