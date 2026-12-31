# TypeScript reference

The public exports are intentionally split by runtime:

| Export | Environment | Surface |
|---|---|---|
| `@molcrafts/molhub` | Browser | `Molhub.resolve`, `Molhub.search` |
| `@molcrafts/molhub/node` | Node | resolve, search, fetch, filesystem cache, project intent |
| `@molcrafts/molhub/core` | Any | coordinates, registry, types, manifest validator |

The Node CLI is installed as `molhub-js` and mirrors the human-visible Python `search`, `info`, and
`fetch --into` behavior. Generated declaration files are audited in the npm tarball release gate.

The [generated TypeScript API](../../typescript-api/) lists every exported class, interface,
function, and type from the browser, Node, and runtime-neutral entry points. It is generated from
the same source files used to build the npm package.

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
