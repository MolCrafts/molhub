# TypeScript reference

The public exports are intentionally split by runtime:

| Export | Environment | Surface |
|---|---|---|
| `@molcrafts/molhub` | Browser | resolve, search, families, family, versions, compare |
| `@molcrafts/molhub/node` | Node | browser operations, fetch, filesystem cache |
| `@molcrafts/molhub/core` | Any | coordinates, registry, types, manifest validator |

The Node CLI is installed as `molhub-js` and mirrors the human-visible Python `search`, `info`, and
`fetch --into` behavior. Generated declaration files are audited in the npm tarball release gate.

The [generated TypeScript API](../../typescript-api/) lists every exported class, interface,
function, and type from the browser, Node, and runtime-neutral entry points. It is generated from
the same source files used to build the npm package.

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
```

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
