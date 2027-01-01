# TypeScript reference

The public exports are intentionally split by runtime:

| Export | Environment | Surface |
|---|---|---|
| `@molcrafts/molhub` | Browser | resolve, search, families, family, versions, compare |
| `@molcrafts/molhub/node` | Node | browser operations, fetch, filesystem cache, project intent |
| `@molcrafts/molhub/core` | Any | coordinates, registry, types, manifest validator |

The Node CLI is installed as `molhub-js` and mirrors the human-visible Python `search`, `info`, and
`fetch --into` behavior. Generated declaration files are audited in the npm tarball release gate.

The [generated TypeScript API](../../typescript-api/) lists every exported class, interface,
function, and type from the browser, Node, and runtime-neutral entry points. It is generated from
the same source files used to build the npm package.

`Registry.search` and asynchronous Browser and Node `Molhub.search` take a
`SearchQuery`. Use the [search filters](../guides/finding-and-fetching.md#filtering-pinned-versions)
as object keys without leading dashes. The optional text field is `query`.
`compare` returns detached evidence including typed profile changes.

## Inspecting profiles

All three entry points export the readonly `Profile` union. Narrow `entry.profile`
by its own `kind` to access model, dataset or plugin fields. An omitted profile
reads as `undefined`. See [kind profiles](manifest-schema.md#kind-profiles) for
scalar limits, pinned references and checkpoint rules. This Node example runs
from the built repository root without fetching artifacts.

Use a plain object with enumerable string data properties for `hyperparameters`.
A `Map`, `Set`, date, accessor or hidden field cannot preserve that contract.
Both admission paths reject getters on `hyperparameters` or its fields without calling them.
The core `Registry` constructor accepts the parsed `{ entries }` document from
Python's `Registry.snapshot()` directly.
If a profile has invalid fields, an unsupported parameter record or an unknown
checkpoint role, the constructor throws `InvalidManifest` with
`error.code === "invalid_profile"`. The message includes the affected path.
Node `Molhub.resolve` preserves that code for both a registry object and a local
JSON file. File admission reports it on `SnapshotError`.

<!-- test: exec=node -->
```ts
import { ManifestValidator, toRegistryEntry } from "@molcrafts/molhub/core";
import { Molhub } from "@molcrafts/molhub/node";

const result = new ManifestValidator().validate({
  kind: "plugin", namespace: "lab", name: "demo", version: "v1",
  title: "Demo", doi: "10.0000/demo",
  artifacts: [{ role: "main", filename: "demo.bin", size: 4, locators: ["zenodo://1/demo.bin"] }],
  profile: {
    kind: "plugin", host: "molhub", host_version: ">=1", entry_points: ["missing:run"],
    package: "missing", capabilities: [], permissions: [],
  },
});
if (!result.ok) throw new Error("Invalid manifest");
const hub = new Molhub({ registry: { entries: [toRegistryEntry(result.value)] } });
const { profile } = await hub.resolve("plugin:lab/demo@v1");
if (profile?.kind !== "plugin") throw new Error("Missing plugin profile");
console.log(profile.entry_points);
const hits = await hub.search({ query: "missing:run", versions: "head", source: "zenodo" });
if (hits[0]?.coordinate !== "plugin:lab/demo@v1") throw new Error("Missing search result");
```

## Node registry snapshots

<!-- test: exec=node -->
```ts
import { Molhub } from "@molcrafts/molhub/node";

const hub = new Molhub({ offline: true });
console.log(await hub.snapshots.status());
```

An online client accepts `{origin}` to override `MOLHUB_REGISTRY_ORIGIN`.
Use `await hub.snapshots.status({check: true})`, `await hub.snapshots.update()`,
`await hub.snapshots.update(revision)` or `await hub.snapshots.rollback(revision)`.
Lifecycle and offline failures expose `SnapshotError.code`. See
[registry snapshots](../guides/finding-and-fetching.md#registry-snapshots)
for precedence, limits and recovery. Browser callers still supply a document or URL.
The entries-only document from Python’s `molhub.snapshot()` works directly
in both runtimes. Node registry servers must return identity encoding.
## Project intent on Node

<!-- test: exec=node -->
```ts
import { ProjectManifest } from "@molcrafts/molhub/node";

const draft = ProjectManifest.empty().add("qm9@v2", ["main"]);
const intent = await draft.resolve(pin =>
  pin === "dataset:molcrafts/qm9@v2" ? ["main", "exclude"] : undefined
);
console.log(intent.entries, intent.toToml());
```

Use `new ProjectFile(directory)` (default working directory) and `await file.init()`
once. Read `const original = await file.read()` and `ProjectManifest.parse(original)`.
`add` and `remove` return new drafts. Resolve before `await file.write(intent, original)`.
A lookup can return a promise. Map `(await hub.resolve(pin)).artifacts` to role
names and return `undefined` for `UnknownArtifact` to get a stable `ProjectError.code`.
See [project intent](../guides/finding-and-fetching.md#project-intent).

Return a nonempty array of distinct, nonempty Unicode strings from the role
lookup. Malformed results raise `invalid_project`. Only `undefined` means
`unknown_artifact`.

## Family navigation and version comparisons

From a checkout with PyYAML available, the SDK built and `molhub-js` on your
PATH, export the local example registry and run the Node CLI. These examples never download an artifact.

```bash
python -c 'import json,yaml; print(json.dumps(yaml.safe_load(open("spec/conformance/vectors/family_versions.yaml"))["registry"]))' > registry.json
molhub-js versions dataset:molcrafts/a --registry registry.json
molhub-js compare a@2 a@10 --registry registry.json --json
```

In a Node ES module with that file in the working directory:

```js
import { Molhub } from "@molcrafts/molhub/node";

const hub = new Molhub({ registry: "registry.json" });
const id = "dataset:molcrafts/a";
console.log(await hub.families(), await hub.versions(id));
console.log(await hub.family(id, "beta"));
console.log((await hub.compare("a@2", "a@10")).changes);
```

Browser `Molhub` takes an aggregate object or URL and exposes the same async
operations. Core `Registry` provides them synchronously. An absent family gives
`null` and an empty label list. An explicit head affects navigation only and
must exist. Invalid IDs, missing pins or overrides, and mismatched families
throw errors with a stable `code`. See [ordering and change records](../guides/finding-and-fetching.md#browse-a-family-before-fetching).

## Project locks

The browser and core exports include `ProjectLock.parse` (UTF-8 bytes or
text), `PROJECT_LOCK_SCHEMA` and the `LockDocument` type. Reading `document`
returns a detached view. Only Node exposes the filesystem locker.

<!-- test: exec=node -->
```ts
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { ProjectLock } from "@molcrafts/molhub";
import {
  FileStore, Molhub, ProjectCitation, ProjectLocker, ProjectManifest, SyncPlan,
} from "@molcrafts/molhub/node";

const dir = await mkdtemp(join(tmpdir(), "molhub-"));
try {
  const store = new FileStore();
  const hub = new Molhub({ store, offline: true });
  const locker = new ProjectLocker(dir);
  await locker.intent.init();
  const draft = ProjectManifest.empty().add("qm9@v2", ["main"]);
  const intent = await draft.resolve(async pin =>
    (await hub.resolve(pin)).artifacts.map(file => file.role));
  await locker.intent.write(intent, await locker.intent.read());
  const lock = await locker.lock(hub.snapshots);
  console.log(ProjectLock.parse(lock.toJson()).document);
  process.stdout.write(new ProjectCitation(await locker.read()).render("bibtex"));
  console.log(await locker.status(hub.snapshots, store));
  const plan = new SyncPlan(lock, new FileStore(dir));
  console.log(plan.plan(), await plan.verify());
  console.log(await plan.sync({offline: true, into: join(dir, "inputs"), progress: console.log}));
} finally {
  await rm(dir, { recursive: true });
}
```

`await locker.read()` returns `null` if absent. Use
`await locker.lock(hub.snapshots, { refresh: true })` for revision changes.
`hub.snapshots.local` captures the registry and its metadata together, even
during rollback. Both `selected` and `local` expose frozen selections and
metadata. Registry lookups return detached evidence. Explicit and bundled
registries always have null metadata. For a remote source, `local` returns
`undefined` until a load succeeds. Offline status never waits for that
load. A failed load can be retried by reading `selected` again.
See [update and status rules](../guides/finding-and-fetching.md#lock-a-project-and-inspect-differences).

`Registry` detaches its input at admission. `entries`, `search()`, `resolve()`,
`evidence()` and family results are independent views, including nested
model parameters and checkpoint roles. Core and Node expose `ProjectLock.resolve`
and `replaces`. The browser root exposes only parsing, inspection, schema
and types. A lock lookup returns complete registry evidence or `undefined`
for a missing pin. Malformed results raise `invalid_lock`. Exceptions thrown
by the lookup propagate.

The locker checks the existing lock before selecting the registry. A missing
source, malformed aggregate or malformed profile keeps its registry code
(`registry_source_missing`, `invalid_registry` or `invalid_profile`).
Imported and candidate locks distinguish `invalid_lock` for malformed
evidence from `unsafe_lock` for prohibited paths, credentials or hooks.
Both parsing and resolution reject
`db_secret` and `pre_train_script` while preserving `additional_special_token`
and boolean `on_the_fly` settings. Embedded local paths, `local:///` locators,
script-path fields and credentials supplied as command arguments or shell
defaults also raise `unsafe_lock`. This includes serialized argument lists
and shell fallbacks with or without a colon. A label such as
`Training file: train.xyz` is preserved. A `file:` URI is rejected.
Checks also apply inside Markdown code spans and quoted text, including
bearer credentials. Safe descriptions retain their original delimiters.
Admission precedes drift and refresh checks. Rejection preserves the old
lock bytes and modification time.

Node exposes `SyncPlan`. Use `await plan.sync()` to fill the cache online.
Supply a `fetcher` using the same store for custom sources.
See [results and limits](../guides/finding-and-fetching.md#reproduce-selected-files-offline).

`new ProjectCitation(await locker.read())` snapshots the admitted lock alone. Call
`.render()` for plain text or pass `"plain"`, `"bibtex"` or `"csl-json"`.
The returned string includes a final LF. See [offline citation rules and errors](../guides/finding-and-fetching.md#cite-locked-artifacts-offline).
