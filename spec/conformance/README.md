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
`unknown_artifact`. The intent editing commands `add` and `remove` map
malformed registry files to `project_io_error` before resolution. Keep the per-file counts in
`packages/typescript/test/conformance.test.ts` in sync with intentional changes.


`project-lock.yaml` pins UTF-8 bytes including the final LF. Admission cases
apply a literal replacement to every occurrence in the intent, aggregate and
lock. `error` applies to imported locks. `source_error`, when present, identifies
an earlier registry admission failure during generation. Successful cases must
preserve the replaced bytes exactly.

1. Parse intent and the complete existing lock. Invalid encoding, duplicate keys,
   schema or evidence yield `invalid_lock`. Credentials, hooks and unsafe cache
   components yield `unsafe_lock`, including in unselected files.
2. Select a single registry generation. Preserve `registry_source_missing`,
   `invalid_registry`, `invalid_profile`, `duplicate_role` and `duplicate_coordinate`.
   Registry views are detached, including nested profiles.
3. Resolve pins and validate the candidate. Missing pins and roles yield
   `unknown_artifact` and `unknown_role`. Malformed lookup results yield
   `invalid_lock`. Exceptions raised by the callback propagate. Resolve all
   pins and roles in coordinate order before checking candidate credentials,
   callback names, signed links and unsafe filenames.
4. Compare retained evidence before checking refresh. Neither `registry_drift`
   nor `refresh_required` nor any admission error changes existing bytes or mtime.
   Cache I/O errors use `project_io_error` and cannot be reported as missing.

`project-sync.yaml` selects the lock golden's roles with a known MD5 fixture.
`regressions/pin-project-sync.py` checks the plan and offline results independently.
An optional `blocked_parent` identifies a regular file obstructing a cache
directory. Only the affected roles report `project_io_error`.
Both SDKs return planned or completed rows in lock order. Offline errors are
per role. `regressions/project-sync.py` checks both CLI directions and atomic repair.

`project-cite.yaml` pins complete lock inputs and hand-written UTF-8 outputs
including the last LF, or one exact error code. Both SDK runners compare all
three formats and the default. Run `python regressions/project-cite.py` with
the Node SDK built to check both CLIs with socket access disabled.
