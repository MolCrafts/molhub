# Finding and fetching

Resolution and search are offline with a local catalog. Search includes roles
and filenames as well as coordinates, titles, descriptions, license, DOI and
targets. It also matches string values anywhere in a profile, including task names,
frameworks and plugin capabilities. For example, `molhub search uncharacterized.txt` finds the bundled QM9
dataset by filename.

<!-- test: exec -->
```python
from molhub import Molhub

hub = Molhub()
entry = hub.resolve("polymer-tg@v1")
assert entry.coordinate.canonical == "dataset:molcrafts/polymer-tg@v1"
assert hub.resolve("polymer-tg@v7").doi == "10.5281/zenodo.15789599"
assert hub.search(query="polymer")[0].coordinate.name == "polymer-tg"
```

## Filtering pinned versions

Both CLIs print a JSON array of full pins with `--json`, including `[]` for no
matches. Without it, an empty search exits with status 1. Try the bundled catalog
with an empty cache.

```bash
molhub search polymer --namespace molcrafts --versions head --offline --json
molhub-js search polymer --namespace molcrafts --versions head --offline --json
```

Search returns all matching pins in coordinate order by default. Use
`--versions head` to select each family's default head **before** filtering.
An older match cannot replace a filtered-out head. Text uses case-insensitive
substring matching within a single string. A multiline query can match a
multiline value but cannot cross fields or array elements. Exact, case-sensitive
filters combine with AND. Use
`--kind`, `--namespace`, `--license` and `--target energy`. Add `--scope graph`
or `--scope atom` to restrict the target level. Passing `--license ''` or
`--target ''` matches only an explicitly empty string. Omit the option to
include entries without that metadata. Keep each option next to its value,
as in `molhub search --target energy --offline --json`. Both CLIs reject a flag such
as `--offline` between `--target` and `energy`.

One file role must satisfy all supplied file filters. For example,
`--source https --format extxyz --inspectable direct` requires an HTTPS
locator on that ExtXYZ role. The format is the file declaration. Direct
inspection requires a supported format or media type and HTTP(S), with a
declared size of at most 16 MiB or unknown size. Larger supported files,
packaged media and MRec or PSMILES CSV can require a `derived` record.
A direct format without HTTP(S) and unrecognized declarations are
`unsupported`. Search never guesses from filenames or fetches files.

## Fetching files

Fetching contacts the ordered locators only on a cold cache:

```bash
molhub search polymer
molhub info dataset:molcrafts/polymer-tg@v7
molhub fetch polymer-tg@v7 --into ./data
```

In Python, call `hub.fetch(coordinate, roles=["main"])`. In Node, call
`await hub.fetch(coordinate, {roles: ["main"]})`.

## Registry snapshots

Python and Node share `$MOLHUB_HOME/registry` on a POSIX filesystem with hard
links, symbolic links and atomic rename. The default home is `~/.cache/molhub`.
Both CLIs print registry status as JSON. These commands need no server.

```bash
molhub registry status
molhub-js registry status --offline
molhub info qm9@v2 --files --offline
```

The clients select the first configured input in this order.

1. SDK registry argument or `--registry` (aggregate JSON path or URL, SDK
   document, or a Python YAML directory).
2. `MOLHUB_REGISTRY`, then `MOLHUB_REGISTRY_JSON`, then `MOLHUB_REGISTRY_URL`.
3. The active official snapshot, then the bundled catalog if none is active.

An explicit URL loads on first lookup. Ordinary status never requests it.
A missing JSON file or broken snapshot fails explicitly. Python treats an
absent YAML directory as empty. Set `MOLHUB_OFFLINE=1` or pass `--offline` to
forbid requests. Cached files still work. A miss gives `offline_artifact`,
a remote registry gives `offline_registry`, and an absent coordinate gives
`unknown_artifact`. Human-readable errors include the selected source and
revision. After a rollback, `add` or `remove` can report a missing pin that
would remain in the project. The failed edit leaves `molhub.toml` unchanged.
`compare --json` reports only the error code on stderr.

Use a pinned coordinate with `info --files` for a manifest
report without downloading the dataset.

Configure `MOLHUB_REGISTRY_ORIGIN` with the base URL of your trusted
distribution. There is no production default. With that variable set, either
CLI can check or update. Save the known good revision before changing it.

```bash
molhub registry update
good=$(molhub registry status | python -c 'import json,sys; print(json.load(sys.stdin)["revision"])')
molhub-js registry status --check
molhub-js registry update --revision "$good"
molhub registry rollback "$good" --offline
```

`--check` reads only `/v1/SOURCE_REVISION`. A pin skips that alias. Updates
match the full lowercase 40-hex commit against `/snapshots/<commit>/SOURCE_REVISION`
and validate the neighboring `registry.json`. This trusts the origin's declaration.
Only HTTPS with same-origin redirects is accepted, except loopback HTTP for tests.
Each GET has one 30-second deadline covering redirects, body reads and one
retry for transient connection or HTTP failures. Serve identity encoding.
Compressed responses fail with `registry_http_error`, even if the decoded JSON
looks complete. Revision text is limited to 128 bytes and JSON to 32 MiB.
After a pin, ordinary update saves the alias ETag or Last-Modified for the
next conditional check even when the revision stays the same.
Entries and roles must be ordered and unique. Roles are cache segments using
ASCII letters, digits, `._@-` and Unicode characters from U+00A0 onward, excluding `.`, `..` and `__proto__`.

Status reports source, revision, entry count, schema identifier, fetch time,
JSON ETag and, on check, current revision and whether it differs. Unknowns are
null. Updates and rollbacks return the selected status. Explicit inputs still
win. A client keeps its first selection until it updates or rolls back.
Construct another client to see another process's changes.

If the alias is wrong, roll back locally to a retained revision or pin a known
good commit. Restore the server alias only after checking both immutable files.
All committed revisions are retained. An identical pin can reuse its stored
generation. A failed publication leaves the active revision unchanged.
Interrupted staging files are ignored.
For a damaged cache, roll back before updating or use a fresh home to start
from the bundle. Artifact files remain separate under `files/`. Both clients use
`MOLHUB_SOURCE_BASE` for the default `molhub://` artifact mirror. An unset or empty value selects
`https://hub.molcrafts.org`. An explicit
source driver overrides that choice. A failed transfer cannot become an
offline hit. A duplicate coordinate in a Python YAML directory reports
`duplicate_coordinate` and both file paths.

## What is in there, before you read it

Both CLIs print a declared [profile](../reference/manifest-schema.md#kind-profiles)
as one JSON field without downloading artifact files. Models and plugins require
an explicit version. Use `--files` for file details. From a built repository checkout
with the Python CLI installed, compare the same local example offline.

```bash
source_dir=packages/registry-tools/test/fixtures/profiles
output_dir=$(mktemp -d)
node --import tsx packages/registry-tools/src/build-registry.ts "$source_dir" "$output_dir"
molhub info model:lab/demo@v1 --registry "$source_dir"
node packages/typescript/dist/cli.js info model:lab/demo@v1 --registry "$output_dir/registry.json"
```

For datasets without profiles, `molhub info` answers the content question first — description, what one record
carries, and which splits exist with their counts. The files that carry the
dataset are transport, so they live behind `--files`:

```bash
molhub info themol/mbis            # description, features, splits and counts
molhub info themol/mbis --files    # …and the roles, sizes, digests and locators
molhub info themol/mbis --home /scratch/molhub   # read a second cache root
```

`--home` is there because the answer partly comes off disk: THEMol's split counts
are read from the split derivation under the cache root, so without it there
would be no way to describe a dataset against a second molhub home except by
exporting `$MOLHUB_HOME` around the command.

**Whether describing costs a download depends on where the splits come from.**
For a dataset whose splits a published derivation states — the three THEMol
subsets — the counts come from one gzipped table already on disk, and `info`
fetches no dataset bytes at all. (It does need that derivation to have been
built; if it has not, the command says so and names
`python -m molhub.scripts.build_class1_splits`, which writes it.) Everywhere
else the count is the dataset's own `len`, and having it means reading the
files. That is true of `molhub info molcrafts/3bpa`, which downloads all four
benchmark files — about 18.5 MiB — before it can print one count per split, and
it is equally true of `molhub info qm9`: qm9 publishes no split, so its whole
content is served as `train`, and counting that one split means loading the
dataset. Neither command is free.

What says so is a notice printed to stderr before the first byte moves:

```text
Counting the splits of dataset:molcrafts/3bpa@v1 will download 18.5 MiB (19400078 B) first. The files stay in the molhub cache, so reading them again costs nothing.
```

The notice belongs to the **library**, not to the CLI, so the same sentence
appears when a notebook or a training script calls `load`. It also
fires on the map-style record path, where it opens with `Reading a record of`
instead: `train[0]` on a THEMol split pulls the multi-GiB published file
holding row 0, and that cost is now said out loud. It stays silent for a file
already in this home's cache — a warning printed on every cache hit is one
nobody reads by the third call — and stderr keeps a piped report unchanged.

Describe an artifact from the shell. There is no second Python type for this:

```console
$ molhub info themol/mbis
```

<!-- test: fixture-home -->

```python
import molhub

ds = molhub.load("themol/mbis")
assert len(ds) > 0
```

## Reading a dataset, whole or a piece at a time

Two spellings of the same split, differing only in what they keep on disk:

<!-- test: fixture-home -->

```python
import molhub

ds = molhub.load("themol/mbis")                  # map-style, whole artifact
walk = molhub.load("themol/mbis", streaming=True)   # one file at a time

record = ds[0]                                   # FrameCollection = Sequence[Frame]
frame = record[0]                                # one geometry
assert frame.meta["source_record_id"]            # which published record this is
assert walk.take(1).limit == 1                   # take(n) bounds the walk
```

An MBIS record is a length-1 `FrameCollection`. A `themol/torsion-scan`
record is a longer collection whose frames each carry their own
`meta["torsion_angle"]`. There is no `Trajectory` on this surface.

`streaming=True` takes `disk_budget=` — the bytes of fetched files it may keep —
and deletes each file once it has been read, out of the same `$MOLHUB_HOME`
cache `molhub fetch` fills. A completed walk therefore leaves nothing to re-read;
a walk interrupted by an exception keeps the verified file it was inside. See
[the Python reference](../reference/python.md) for the whole rule.

The third spelling is `prepare`, which materializes one split as sealed
blocks through that same bounded walk:

<!-- test: skip prepare has no default writer; pass writer_factory= -->

```python
from molhub import prepare

prepare("themol/torsion-scan", output_dir="blocks/")
```

`prepare` has no default writer. Pass `writer_factory=` a writer of your own;
omitting it raises `ValueError` before anything is written. It also refuses a
dataset whose targets have no column on `RawUnit` — `themol/mbis`, whose
atom-level electrostatics an export could only drop — so those are read with
`load` rather than materialized. The writer's format string is left as
recorded: molhub checks that the sealed manifest names the split, the unit
count and a block digest.

## Project intent

In a fresh directory with the Python catalog, run

```sh
molhub init
molhub add qm9@v2 --role main
molhub add qm9@v2 --role exclude
molhub remove qm9@v2
```

For Node, use a local registry snapshot containing QM9 in another fresh directory.

```sh
molhub-js init
molhub-js add qm9@v2 --role main --role exclude --registry ../registry.json
molhub-js remove qm9@v2 --registry ../registry.json
```

Python accepts a YAML registry directory via `--registry` or `MOLHUB_REGISTRY`.
Node also reads `MOLHUB_REGISTRY_JSON` (path) or `MOLHUB_REGISTRY_URL` (metadata URL).
Initialization refuses to overwrite `molhub.toml`. Edits validate retained entries
against metadata, then atomically replace changed intent. They leave `molhub.lock`
and the artifact cache alone. Remove can drop a stale pin. Serialize concurrent edits
yourself to avoid losing an update.

Both workflows produce this document before removal.

```toml
schema_version = 1

[[artifacts]]
coordinate = "dataset:molcrafts/qm9@v2"
roles = ["exclude", "main"]
```

Use full pinned coordinates in the file. Editing commands also accept pinned
shorthand. Ranges, wildcards and `latest` are invalid. Omit roles to select
all currently declared roles once. An empty list, duplicate tables, duplicate
roles in one list or invocation, and unknown fields or roles are errors.
Separate additions merge selections. Different versions remain distinct.

Use UTF-8, bare keys as shown, single-line literal or basic strings and arrays
of strings. Arrays may span lines and have a trailing comma. Basic strings support
`\b`, `\t`, `\n`, `\f`, `\r`, `\"`, `\\`, `\uHHHH` and `\UHHHHHHHH`.
Edits rewrite the file with explicit roles sorted by Unicode scalar value,
sorted coordinates and LF endings. Comments and custom formatting are lost.

When an edit needs registry metadata, both CLIs report `project_io_error`
for malformed declarations, such as a repeated coordinate, duplicate role,
non-string role or invalid size. Sizes must be positive integers below 2⁵³.
Leave unavailable size or digest fields
out of authored YAML and use `null` for them in registry snapshots. The
original project file stays unchanged if validation fails.

## Browse a family before fetching

Run `molhub versions` to see the pinned head of each family. Supply the full family
ID to see every pin. Only a pinned coordinate can be passed to resolve or fetch.

```bash
molhub versions dataset:molcrafts/polymer-tg
molhub compare polymer-tg@v1 polymer-tg@v7 --json
```

The same commands work with `molhub-js` and `--registry registry.json` for a local
aggregate. Python's `--registry` also takes a YAML directory. Neither command reads
artifact bytes. A registry URL still requires network access.

Opaque labels come first in Unicode code-point order. Decimal labels with an
optional lowercase `v` and dot-separated components follow in numeric order.
Shorter equal prefixes come first, then original spelling breaks numeric ties.
For example, `beta`, `1.2`, `1.10`, `2`, `10`, `v10` have head `v10`. Only
strictly smaller numeric versions are superseded. An opaque-only family uses
its last label as a display fallback. A head never changes a pin or loader policy.

Comparison lists profile changes after core fields and files. Adding or removing
a profile reports the whole object. Otherwise, each object key adds a path
segment in Unicode code point order, e.g. `["profile","hyperparameters","lr"]`.
Arrays compare as ordered units. Boolean, string and numeric values stay distinct.

Both commands accept `--json`. A comparison contains canonical `left` and
`right` pins and ordered `changes`. Each change has a string-array `path`,
an `operation` (added, removed or changed), and `before` and `after` values.
Missing evidence is null, including empty descriptions and licenses. Whitespace
counts. Targets and source priorities retain their order. Added or removed
roles include the entire declaration. Published digests and locator whitespace
are compared as written. Fetch trims outer locator whitespace for resolution
and retains the original spelling in errors. Editing a comparison result leaves registry evidence
and fetch priority unchanged. Duplicate roles make a comparison invalid.
On failure the commands exit 1 and write a JSON `error` to stderr for malformed
inputs (`invalid_coordinate`), absent pins (`unknown_artifact`) or pins from
different families (`family_mismatch`).

## Lock a project and inspect differences

In a fresh directory using the bundled catalog, run the following with
either CLI. Substitute `molhub-js` for `molhub` on Node.

```sh
molhub init
molhub add qm9@v2 --role main
molhub lock
molhub status
molhub lock --refresh
```

Commit both `molhub.toml` and `molhub.lock`. Locking reads registry metadata
only. Pass `--registry registry.json` consistently to add, lock and status
to use an explicit aggregate. `--offline` prevents remote metadata reads.
`lock --json` prints the effective lock. Both commands accept `--json`
for structured errors on stderr.

Each lock entry lists `selected_roles` separately from the complete published
manifest, including unselected files, ordered sources, DOI and optional profile.
Only published digests appear. The registry revision is `null` for explicit
inputs and the bundled catalog. An official cached snapshot supplies its commit.
Changing just that revision leaves the file untouched until `--refresh`.
Changing intent at the same time requires `--refresh` or fails with `refresh_required`.
A missing pin or role (`unknown_artifact` or `unknown_role`) or changed evidence
for a retained pin (`registry_drift`) always stops publication. Investigate
the source or select a different version. Remove obsolete pins explicitly.
The command reads intent and validates the entire existing lock before opening
a registry. A missing explicit path gives `registry_source_missing`. Bad core
evidence (including a floating Zenodo record ID) gives `invalid_registry`.
Malformed profiles give `invalid_profile`. These registry errors are distinct
from `invalid_lock` for malformed imported locks, including invalid UTF-8,
a BOM, duplicate keys or broken references.

After resolution, the same lock checks apply to selected and unselected files.
`unsafe_lock` identifies unsafe cache segments or filenames, credentials,
signed URLs and execution hooks. For example, `aws_session_token` and
`on_train_start` are forbidden. Checks cover provider credentials ending
in `token`, `secret`, `auth_key`, `secret_key` or `account_key`, plaintext assignments
such as `db_secret=demo` and `password: demo`, and execution fields such as
`pre_train_script`, `on_log` and `onEvaluate`.
Checks also cover quoted arguments, shell defaults and script paths. For
example, `checkpoint=/home/alice/best.pt`, `--output=../results`,
`--token demo`, `${DB_SECRET:=demo}` and `pre_train_script_path` are unsafe.
Serialized argument lists such as `["train", "--token", "demo"]` and
shell fallbacks such as `${DB_SECRET-demo}` are checked too. Tokenizer
arguments such as `["--mask-token","[MASK]"]` are allowed.
Markdown backticks and quotation marks count as boundaries. For example,
`` checkpoint=`../weights.pt` `` and `` `--token demo` `` are rejected, as are
quoted bearer credentials. Safe inline code such as `` `train.xyz` `` retains
its original formatting.
Scientific titles such as `Energy (eV)/atom` and `CCSD(T)/6-31G(d)` retain
their slashes. Compound units such as `Forces (kcal/mol)/Å` and basis sets
such as `CCSD(T)/cc-pV[D,T]Z` and `CCSD(T)/cc-pV{T,Q}Z` also work.
Remote paths such as `https://data.example.org/training%20set(v2)/weights.pt`
and `https://repo.example.org/models_v2_/best.pt` are preserved. Python and
Node also preserve proxy locators such as
`https://lab.example.org/download?url=https://data.example.org/set(v2)/weights.pt`.
Both reject decoded traversal, signed URLs and local query values such as
`&dest=/tmp/results` before writing any files.
Unicode whitespace, Chinese quotation
marks and fullwidth commas can separate a credential option from its value.
Tokenizer options such as `--mask-token「demo」` remain valid.
Sentence punctuation is preserved too, as in `CCSD(T)/CBS.`. A path such as
`/home/alice/train.xyz` elsewhere in the same title still fails admission.
Credential checks treat Unicode whitespace,
including next line (U+0085), as a separator. The lock preserves benign
line breaks and citations display each break as a space. Bold labels such as
`Training **file:** train.xyz` are allowed. Closing quotation marks and
fullwidth colons cannot hide credential arguments or assignments.

Lock admission also rejects cache paths that collide after Unicode NFC
normalization and case conversion, even for unselected roles.

A descriptive label such as `Training file: train.xyz` or
`Training file: https://example.org/config.json` is preserved. A `file:`
URI, absolute path or traversal after the label still fails admission.
A machine-local locator such as `local:///mnt/data/qm9` cannot be shared.
Use a portable, pinned remote locator instead. The checks inspect URL escapes
even when a link immediately follows non-English
text. Tokenizer settings such as `mask_token`, `additional_special_token`
and `use_cls_token` are preserved alongside `token_count`, `activation` and
boolean preprocessing flags such as `on_the_fly`. Pin and role errors
take precedence over candidate safety checks. Scientific prose such as `50%Fe` and
`key=energy` is preserved. Plugin declarations stay inert. Drift and
refresh checks follow admission. A failed check preserves the previous
lock's bytes and modification time. The TypeScript registry and Python
aggregate evidence accessors return detached views, so editing a result
cannot change the selected evidence.

`status` reports JSON without network requests. While a Node client is
loading a remote catalog, status returns `registry_available: false` and
`revision_changed: null` immediately. It reports no missing pins until
the catalog is available. A failed load leaves status usable offline.
Check `intent_present`,
`lock_present`, `registry_available`, `locked_revision` and `available_revision`
first. `revision_changed` compares the two revision values, including transitions
to or from `null`. It is `null` if the lock or registry is unavailable.
Arrays list `added`, `removed`, `roles_changed`, `unresolved` (roles
awaiting expansion), `missing` pins, pins with `missing_roles` and `drift`.
An unloaded remote registry gives unavailable metadata and no inferred missing
pins. `cache` lists paths relative to the cache root (`--home` overrides it)
for locked selections. `present` checks only nonempty regular files and any
declared size. `missing` and `size_mismatch` require attention. This command
does no digest verification, downloading or repair. A broken cache directory
or inaccessible file gives `project_io_error`. Only absent files are `missing`.

## Reproduce selected files offline

After locking the example above, run the first command while connected.
Carry the lock and the same cache to the offline machine. Point
`MOLHUB_HOME` or `--home` at that cache. Either CLI can use the other's files.

```sh
molhub sync
molhub-js verify --json
molhub-js sync --offline --into inputs
```

Supply a nonempty directory after `--into`. An empty value, even from a shell
variable, gives `unsafe_destination` before any copies or downloads. Both
clients collapse dot segments in the cache root before checking for symlinks.
An ordinary file blocking a cache directory produces `project_io_error`
for the affected roles. If a file blocks `$MOLHUB_HOME/tmp`, online sync
still verifies and copies good cache entries. Roles needing a download report
`project_io_error` without contacting mirrors. Offline sync and verify do not
use the staging directory.
HTTP requests encode Unicode paths and queries as UTF-8 percent escapes,
preserving existing escapes and the published mirror order.

The copy at `inputs/dataset/molcrafts/qm9@v2/main` is independent of the
cache. Sync uses the selected roles in the lock alone, with up to four
workers. It checks nonempty bytes, size and any published digest before
reuse or replacement. A size alone cannot detect same-length damage.
Verify and offline sync never contact a source or registry. Online sync
tries mirrors in lock order for missing or invalid files. Independent
successes survive failures. Copies replace existing files atomically.

Stdout lists coordinate, role, cache-relative path and state in lock order.
Sync prints completions to stderr unless given `--json`. Any failure exits 1.
Look for `missing`, `size_mismatch`, `digest_mismatch`, `all_locators_failed`
or `project_io_error` among the `verified` results. With `--json`, failures
before processing give an error object on stderr. These include `lock_missing`,
`unsafe_lock` for case or Unicode normalization collisions and
`unsafe_destination` for symlinks, parent segments in the output path or
an output root inside cache files or staging. Use directories you control
and keep their structure stable during sync. Lock admission also checks
paths and credentials inside emphasis, parentheses and non-English punctuation.

## Cite locked artifacts offline

In a directory with `molhub.lock`, run either CLI. The lock alone is enough.
Neither CLI reads intent, looks up a registry or opens artifact files.

```sh
molhub cite
molhub cite --format bibtex > references.bib
molhub-js cite --format csl-json > references.json
```

Both commands accept `plain` (default), `bibtex` and `csl-json`. Pins appear
in coordinate order. A shared DOI gets one record using the first title,
version and DOI spelling. Matching ignores ASCII case. The note lists every
pin and the registry revision (`unavailable` if unknown). Each pin without
a DOI gets its own record with the first declared locator of the first
selected role in Unicode order. This may be a source URI such as
`zenodo://…`. No access date or author is inferred. Local keys such as
`molhub1` can change when pins change. An empty lock yields a blank line or
an empty JSON array.

A missing lock reports `missing_lock`. Other failures include `invalid_lock`,
`unsafe_lock`, `project_io_error` and `invalid_format`.
