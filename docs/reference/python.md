# Python reference

## Loading datasets

A dataset is a class. `load` / `fetch` / `search` are name verbs, not
kind-specific factories. There is no `load_dataset`.

<!-- test: fixture-home -->

```python
import molhub

ds = molhub.load("themol/mbis")
train = molhub.SubsetDataset(ds, molhub.assignment(ds)["train"])
record = train[0]                                        # FrameCollection
frame = record[0]                                        # one geometry
assert {"element", "x", "y", "z", "atomic_charge"} <= set(frame["atoms"].keys())
assert "mbis_shells" in frame
```

`len(train)` is the split table's own count, so it costs no shard bytes.
`train[i]` does cost them: a map-style view fetches the published file that owns
row *i*, plus every earlier file it has not indexed yet. Sequential access pays
once per file, random access to a late row pays for the walk — the same semantic
`datasets.load_dataset` has, charged out loud.

Opening a *declared* split downloads that split's file — `load_dataset("3bpa",
split="test_600K")` fetches the 3BPA file carrying it — and both the map-style
record path announce what they are about to pull on stderr first,
staying silent for anything already cached. One honest gap remains: constructing
the view itself for a declared or whole-content dataset (3BPA, qm9, polymer-tg)
fetches inside the dataset's own constructor and is the one path that can still
move bytes without a notice. A later spec closes it; until then, ask
`molhub info <name>` first if the number matters.

### Which datasets this door serves

`load` / `prepare` dispatch off one table, and
a dataset that is not in it is refused rather than half-served. Eight entries:

| Dataset | Splits | Where they come from |
|---|---|---|
| `themol/hessian`, `themol/mbis`, `themol/torsion-scan` | `train`, `val`, `test` | the published derivation `class1-universal-splits@1` — a table, so counting is free |
| `molcrafts/3bpa` | `train_300K`, `test_300K`, `test_600K`, `test_1200K` | one published extended-XYZ file per split |
| `espaloma/zinc-typing`, `espaloma/phalkethoh-mm-small` | `train`, `val`, `test` (names only) | the payload's own `splits.json`, reachable only once the published bytes have been converted — see the conversion refusal below |
| `molcrafts/qm9`, `molcrafts/polymer-tg` | `train` | nobody publishes a split of them, so their whole content is served as one view, under the name HuggingFace uses for "all of it". `polymer-tg` revisions are Zenodo's `v1`–`v7`; `load("polymer-tg")` without `revision` is refused |

Three more are addressable and describable but have no split to declare, and
their refusal hands over the class API that opens them: `molcrafts/revmd17`
(`RevMD17Dataset(root, molecule="aspirin").load()` — the molecule is a selector no
coordinate carries), `themol/hessian-relax` and `themol/torsion-relax`
(`THEMolHessianRelax(hub=hub).load(role="shard-000")` and its torsion sibling —
published in parts, with no table saying which record is in which split).
Anything else in the registry is bytes molhub ships no reader for: fetch it with
`molhub fetch <coordinate>` and read it yourself.

### What you get back

A record is a `FrameCollection` (`Sequence[Frame]`) with no molhub wrapper
on top of it. One geometry is a length-1 collection; a multi-frame sampling
unit that must not be broken apart — a torsion profile, a geometry
optimization — is a longer collection whose frames each carry their own
`meta`. `info.record_type` is `FrameCollection` either way.

Where a value sits on a record follows one rule:

- **Per-atom data are columns of the `atoms` block.** Positions are the three
  columns `x`, `y`, `z` — `frame["atoms"]["x"]` — and forces, where a dataset
  carries them, are `fx`, `fy`, `fz`. Read them as `frame["atoms"]["fx"]`, not
  as a `forces` array: `forces` is the *declared target name*, and the columns
  are what the record holds.
- **Scalars are `frame.meta` entries** — `frame.meta["energy"]`. On a
  multi-frame record, each frame carries its own, e.g.
  `record[0].meta["torsion_angle"]`.
- **Anything whose row count is neither one nor the atom count is a named block
  of its own**: `frame["mbis_shells"]`, `frame["hessian"]`
  (`row`/`col`/`value`), `frame["scan"]` (the four scanned atom indices).

`type(record)` prints `molrs.frame.Frame`, not `molpy.Frame`. That is the same
class: molpy re-exports its `Frame` and `Block` from molrs (`from molrs.frame
import Block, Frame` in molpy's own `__init__`). The API to program against is
molpy's, and molhub imports it as `molpy.Frame`. Graph-level scalars live in
`frame.meta`; molpy 0.14 hands each entry back as a `MetaValue` whose `.value`
is the Python scalar, and writes persist only by wholesale assignment
(`frame.meta = {...}`).

Which names a record carries is on the `Frame` itself. `molhub info` prints
the declared names, where each sits (`atom` column / `meta` / named block),
and the unit string the dataset declares.

For `themol/mbis` that resolves to fourteen per-atom columns and one block:

| Feature | Level | Units |
|---|---|---|
| `atomic_charge` | `atoms` column | `e` |
| `atomic_volume` | `atoms` column | `angstrom^3` |
| `dipole_x`, `dipole_y`, `dipole_z` | `atoms` columns | `e*angstrom` |
| `quadrupole_xx` … `quadrupole_zz` (nine ordered index pairs) | `atoms` columns | `e*angstrom^2` |
| `mbis_shells` | block | see below |

The `mbis_shells` block is one row per MBIS Slater **shell**, not per atom:
hydrogen carries one shell, most heavy atoms two, a third-period atom can carry
three, so it has more rows than the molecule has atoms and its rows do not line
up with `atoms` at all. Its three columns are `atom` (the shell's atom index),
`population` (in `e`) and `inverse_width` (in `angstrom^-1`). The two floats
disagree on their unit, which is why the block declares no single `units` string
and `molhub info` prints an empty unit for that block.

`meta["source_record_id"]` and `meta["source_id"]` are THEMol provenance — the
record's group key in the published file, and the coordinate-plus-role of the
file it came from. They are written by THEMol's reader, so they are not a
promise every dataset makes: a 3BPA record's `meta` holds `energy` and nothing
else, with its forces in the `fx`/`fy`/`fz` columns.

### How much a dataset weighs

`molhub info themol/mbis` prints every declared byte of the artifact — what a
full download costs, summed over the files the manifest declares. It is a
per-dataset number, not a number for THEMol as a whole: `themol/mbis` is
28.9 GiB; `themol/hessian-relax` is 976.5 GiB.

### One file at a time

`streaming=True` returns the same split as an iterable dataset instead of a
map-style one. It walks the published files in manifest order, keeps **at most
one of them on local disk** — `disk_budget` bounds what that is allowed to cost,
and a file too large for the budget is refused before it is fetched — and
deletes each file once it has been read. `take(n)` bounds the walk and releases
the file it stopped inside.

<!-- test: fixture-home -->

```python
import molhub

walk = molhub.load(
    "themol/mbis",
    streaming=True,
    disk_budget=8_000_000_000,   # bytes of fetched files resident at once
)
for record in walk.take(1):
    frame = record[0]
    print(frame.meta["source_record_id"], frame.meta["source_id"])
```

The file a walk deletes is the one in `$MOLHUB_HOME` — the same cache
`molhub fetch` fills and the map-style view reads, since a walk fetches through
the same hub. Two consequences worth stating plainly:

- **A walk that finishes leaves nothing behind, so walking it again re-fetches
  it.** That is the design: a bounded-disk read of a 28.9 GiB dataset cannot
  also be a warm cache of it. If you want the bytes to stay, read the split
  map-style.
- **A walk that crashes keeps what it had.** When the code reading the records
  raises, the walk closes the file handle and gives up its claim, and stops
  there: it does not record the file as consumed and does not delete it. The
  bytes are verified and still local, so a decode bug does not cost a re-download
  of a multi-gigabyte file.

Nothing about the transfer, the bookkeeping or the byte accounting reaches the
records: they are the same `molpy.Frame` objects the map-style view yields.

A dataset published as one whole file has nothing to walk a piece at a time and
says so; read it with `load_dataset(name)`.

### Materializing as blocks

`prepare` writes the dataset into sealed block directories, reading it through
the same bounded walk. The caller supplies `writer_factory=`.

<!-- test: skip prepare has no default writer; pass writer_factory= -->

```python
from molhub import prepare

prepare("themol/torsion-scan", output_dir="blocks/", writer_factory=writer)
```

`prepare` has no default writer. Omitting `writer_factory=` raises `ValueError`
before any directory exists. The writer's format string is left as recorded.
molhub checks that each sealed manifest is `sealed`, names the split the writer
was opened for, reports the same unit count the writer committed, and carries a
`block_digest`.

### When a split cannot be opened

Four refusals, each decided before anything is fetched. The three named types are
importable from `molhub` itself — `except molhub.UnknownSplit` catches exactly
what the layer underneath raised — and the fourth is a plain `ValueError`.

**`SplitTableUnavailable` — the split derivation has never been built here.**
THEMol's splits are a published derivation,
`dataset:molcrafts/class1-universal-splits@1`, filed under
`$MOLHUB_HOME/derived/molcrafts/class1-universal-splits/1/`. Nothing downloads
it: nobody publishes that assignment, it is derived on your machine by the
generator molhub ships.

```bash
python -m molhub.scripts.build_class1_splits
```

It folds together the index file of all three THEMol subsets it covers
(`hessian`, `mbis`, `torsion-scan`). It checks each cached index against
the published size and any published digest. If an index is missing or
corrupt, the generator reports the download size and stops before fetching
or writing tables. Run `python -m molhub.scripts.build_class1_splits --fetch`
to authorize those downloads, which can total several gigabytes. `--seed` fixes
the shuffle (default `20260814`) and `--molhub-home` selects the home it writes
under, defaulting to `$MOLHUB_HOME`. The assignment is molecule-level: every
conformer, scan and subset row of one molecule lands in one split.

**`UnknownSplit` — a name this dataset does not declare.** A `KeyError` that
renders as a sentence listing the names that do exist. It is decided against the
declaration before any byte is fetched, so a typo cannot cost a download.

A dataset the door does not serve at all raises the same type, and the message
hands over the door that *is* open rather than dead-ending on molhub's own
table. `molcrafts/qm9` and `molcrafts/polymer-tg` are not in that group — their
whole content is served as `split="train"` — so what it covers is the three
artifacts whose reader needs a selector a coordinate does not carry:
`load_dataset("revmd17", split="train")` refuses by naming
`RevMD17Dataset(root, molecule="aspirin").load()`, and the two THEMol relax artifacts
refuse by naming `THEMolHessianRelax(hub=hub).load(role="shard-000")` /
`THEMolTorsionRelax(hub=hub).load(role="shard-000")`. For a registry artifact
molhub ships no reader for, the refusal says so and points at
`molhub fetch <coordinate>`.

**`UnsupportedRecordError` — `RawUnit` has no column for this dataset.**
`prepare("themol/mbis", ...)` raises it, and creates nothing: MBIS's atom-level
electrostatics targets have no column on `RawUnit`, so an export would write
the geometry and topology and silently drop every target the dataset exists
for. Read them with `load_dataset("themol/mbis", split=...)` until `RawUnit`
grows those columns.

**`ValueError` — the payload needs a conversion this machine has not run.** Both
espaloma datasets publish bytes their own reader cannot open, and the refusal
comes *before* the download rather than as a `FileNotFoundError` after it. Both
readers want the same converted tree: a `splits.json` beside a `mols/`
directory.

`espaloma/phalkethoh-mm-small` is a zip of DGL heterographs, and molhub ships
the conversion inside the wheel:

```bash
python -m molhub.scripts.convert_espaloma_phalkethoh_mm --src <zip> --out <dir>
```

`--help` answers in any environment, because the arguments are parsed before dgl
is imported; *running* it needs `dgl==1.1.3`, which molhub does not depend on and
which is why the conversion is offline and once. Without dgl it says which
package is missing and that nothing was written. Then point
`PhalkethohMMDataset` at what it wrote.

`espaloma/zinc-typing` is a tarball of SDF structures and has **no** shipped
converter — the module above reads the other payload and would not help. Fetch
the archive with `molhub fetch dataset:espaloma/zinc-typing@1`, write the
`splits.json` + `mols/` tree once yourself, and point `ZincTypingDataset` at it.

<!-- test: fixture-home -->

```python
import molhub

try:
    molhub.prepare("themol/mbis", output_dir="blocks/")
except molhub.UnsupportedRecordError as error:
    print(error)          # nothing was fetched and nothing was created
else:
    raise AssertionError("expected UnsupportedRecordError was not raised")
```

::: molhub.load

::: molhub.prepare

::: molhub.loader.naming.AmbiguousRevision

::: molhub.loader.errors.SplitTableUnavailable

::: molhub.loader.errors.UnknownSplit

::: molhub.loader.mapstyle.SplitDataset

::: molhub.loader.streaming.StreamingSplitDataset

## Molhub

::: molhub.Molhub

## Coordinate

::: molhub.coordinate.Coordinate

## Manifest

::: molhub.manifest.Manifest

`Manifest.profile` is a frozen `DatasetProfile`, `ModelProfile` or `PluginProfile`,
or `None` when omitted. Use `profile.to_mapping()` for JSON-compatible values.
Manifests and model profiles support pickle round trips for spawned dataset workers.
The restored artifact and parameter mappings remain read-only.
This local example runs from the repository root.

<!-- test: exec -->
```python
from molhub import ModelProfile, Molhub

hub = Molhub("packages/registry-tools/test/fixtures/profiles")
model = hub.resolve("model:lab/demo@v1")
assert isinstance(model.profile, ModelProfile)
assert model.profile.hyperparameters["bias"] is False
assert model.artifact(model.profile.checkpoint_roles[0]).filename == "demo.bin"
```

See [kind profiles](manifest-schema.md#kind-profiles) for scalar limits and evidence fields.

`Registry.snapshot()` exports the shared aggregate as an object whose only key is
`entries`. The entries are ordered by coordinate. Pass the exported JSON directly
to the TypeScript registry. Use `molhub.snapshot()` for the built-in catalog.

<!-- test: exec -->
```python
import json
from molhub import Registry

catalog = Registry.load("packages/registry-tools/test/fixtures/profiles")
snapshot_json = json.dumps(catalog.snapshot(), allow_nan=False)
assert [e["profile"]["kind"] for e in json.loads(snapshot_json)["entries"]] == [
    "dataset", "model", "plugin"
]
```

## Sources

::: molhub.sources.Source

::: molhub.sources.Fetcher

## Registry snapshots

<!-- test: exec -->
```python
from molhub import Molhub

hub = Molhub(offline=True)
print(hub.snapshots.status())
```

`Molhub(registry=None, *, origin=None, offline=False)` selects the
[shared registry](../guides/finding-and-fetching.md#registry-snapshots).
With a configured origin, use `hub.snapshots.status(check=True)` or
`hub.snapshots.update()` on an online client. Pass a full commit to
`update(revision)` to pin it or `rollback(revision)` to restore a local copy.
An SDK origin overrides the environment. Catch `molhub.SnapshotError` and
inspect `.code` for lifecycle and offline failures. `Registry.from_document`
accepts the entries-only aggregate returned by `molhub.snapshot()` or
`Registry.snapshot()`. Pass the same document to Node or browser clients.
When a profile fails validation, `Registry.from_document` and `Molhub.resolve`
raise `SnapshotError` with `code == "invalid_profile"`. This applies to both
in-memory documents and local JSON files passed to `Molhub`.
Known platforms require pinned locators, including a versioned Figshare
article, a Hugging Face commit and a GitHub commit or versioned release asset.

Constructing a Python `Artifact` or changing it with `dataclasses.replace`
checks every locator in priority order. Supply a nonempty tuple of locators
and a published digest or positive byte size. An invalid size fails even
when a digest is present. These checks raise `molhub.manifest.InvalidManifest`.

<!-- test: exec -->
```python
from molhub import Artifact
from molhub.sources import Locator

source = Locator.parse("figshare://123/v2/demo.bin")
artifact = Artifact("main", "demo.bin", (source,), size=4096)
assert artifact.locators == (source,)
```


## Project intent

<!-- test: exec -->
```python
from molhub import ProjectManifest, Registry

catalog = Registry.builtin()
draft = ProjectManifest().add("qm9@v2", ["main"])
intent = draft.resolve(lambda pin: catalog.get(pin).artifacts.keys())
assert intent.entries == [{"coordinate": "dataset:molcrafts/qm9@v2", "roles": ["main"]}]
print(intent.to_toml())
```

`ProjectFile(directory)` accepts a `Path` and defaults to the working directory.
Use `init()` once, then `original = file.read()` and `ProjectManifest.parse(original)`.
`add` and `remove` return new drafts. Resolve against role names before calling
`file.write(intent, original)`. A lookup returning `None` signals an unknown
artifact. For stable `ProjectError.code` values, translate `UnknownArtifact` to
`None` in the lookup. See [project intent](../guides/finding-and-fetching.md#project-intent).

A role lookup must return a nonempty iterable of distinct, nonempty Unicode
strings, such as `dict_keys`. A bare string or malformed collection raises
`invalid_project`. Only `None` means `unknown_artifact`.

## Family navigation and version comparisons

Use the registry on a `Molhub` instance for metadata-only operations.

<!-- test: exec -->
```python
import molhub

registry = molhub.Molhub().registry
family_id = "dataset:molcrafts/polymer-tg"
assert family_id in [group.family for group in registry.families()]
assert "v1" in registry.versions(family_id)
group = registry.family(family_id, head="v1")
assert group.head_coordinate == family_id + "@v1"
hits = molhub.search(query="polymer", namespace="molcrafts", versions="head", registry=registry)
assert any(hit.coordinate.canonical == "dataset:molcrafts/polymer-tg@v7" for hit in hits)
diff = registry.compare("polymer-tg@v1", "polymer-tg@v7")
assert any(change.path == ["doi"] for change in diff.changes)
```

`molhub.search`, `Registry.search` and `Molhub.search` accept the [catalog filters](../guides/finding-and-fetching.md#filtering-pinned-versions)
as keyword arguments without leading dashes, plus `query` for text.
The package verb accepts an optional `registry` and defaults to `versions="all"`.
`Registry.compare` includes detached profile changes after artifact metadata.

`family` returns an `ArtifactFamily` or `None`, and `versions` returns a tuple
of labels, empty for an absent family. A head override changes navigation only.
An unknown override or pin raises `UnknownArtifact`. Malformed IDs or pins raise
`InvalidCoordinate`. Comparing different families raises `FamilyMismatch`.
See [ordering and change records](../guides/finding-and-fetching.md#browse-a-family-before-fetching).

## Project locks

<!-- test: exec -->
```python
from pathlib import Path
from tempfile import TemporaryDirectory
from molhub import (
    Molhub,
    ProjectCitation,
    ProjectLock,
    ProjectLocker,
    ProjectManifest,
    SyncPlan,
)
from molhub.sources import BlobStore

with TemporaryDirectory() as folder:
    locker = ProjectLocker(Path(folder))
    locker.intent.init()
    snapshots = Molhub(offline=True).snapshots
    draft = ProjectManifest().add("qm9@v2", ["main"])
    intent = draft.resolve(lambda pin: snapshots.registry.get(pin).artifacts.keys())
    locker.intent.write(intent, locker.intent.read())
    lock = locker.lock(snapshots)
    assert ProjectLock.parse(lock.to_json()).document == lock.document
    print(ProjectCitation(locker.read()).render("bibtex"), end="")
    print(locker.status(snapshots, BlobStore()))
    plan = SyncPlan(lock, BlobStore(folder))
    print(plan.plan())
    assert plan.verify()[0]["state"] == "missing"
    print(plan.sync(offline=True, into=Path(folder) / "inputs", progress=print))
```

`ProjectLock.parse` accepts UTF-8 bytes or text. Its `document` is a detached
view. For in-memory resolution use `ProjectLock.resolve(draft, registry.evidence, revision)`
with a selected registry and its commit or `None`. `locker.read()` returns
`None` if absent. Pass `refresh=True` to `locker.lock` to accept a revision
change. See [update and status rules](../guides/finding-and-fetching.md#lock-a-project-and-inspect-differences).

`snapshots.selected` captures one registry and its revision together, even if
another operation switches generations. `snapshots.local` returns `None` for
an unloaded remote source. `Registry.evidence(pin)` and `Registry.snapshot()`
return detached dictionaries. A lock lookup must return a complete aggregate
entry or `None` for an absent pin. A malformed result raises `ProjectError`
with code `invalid_lock`. Exceptions raised by the lookup propagate.

The locker validates the old lock before selecting a source. Selection preserves
`registry_source_missing`, `invalid_registry` and `invalid_profile`. Lock
admission distinguishes malformed evidence (`invalid_lock`) from prohibited
paths, credentials and hooks (`unsafe_lock`). Both parsing and resolution reject
`db_secret` and `pre_train_script` while preserving `additional_special_token`
and boolean `on_the_fly` settings. Embedded local paths, `local:///` locators,
script-path fields and credentials supplied as command arguments or shell
defaults also raise `unsafe_lock`. This includes serialized argument lists
and shell fallbacks with or without a colon. A label such as
`Training file: train.xyz` is preserved. A `file:` URI is rejected.
Checks also apply inside Markdown code spans and quoted text, including
bearer credentials. Safe descriptions retain their original delimiters.
Admission precedes drift and
refresh checks. Rejection leaves the previous lock and its mtime intact.

Use `plan.sync()` to fill the shared cache online. Pass a `Fetcher` using
the same store via `fetcher=` for custom drivers. The progress callback
runs on worker threads. See [results and limits](../guides/finding-and-fetching.md#reproduce-selected-files-offline).

`ProjectCitation(locker.read())` snapshots the admitted lock alone. Call
`.render()` for plain text or pass `"plain"`, `"bibtex"` or `"csl-json"`.
The returned string includes a final LF. See [offline citation rules and errors](../guides/finding-and-fetching.md#cite-locked-artifacts-offline).
