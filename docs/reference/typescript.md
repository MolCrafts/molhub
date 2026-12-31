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
