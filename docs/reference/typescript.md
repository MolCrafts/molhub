# TypeScript reference

The public exports are intentionally split by runtime:

| Export | Environment | Surface |
|---|---|---|
| `@molcrafts/molhub` | Browser | `Molhub.resolve`, `Molhub.search` |
| `@molcrafts/molhub/node` | Node | resolve, search, fetch, filesystem cache |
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
