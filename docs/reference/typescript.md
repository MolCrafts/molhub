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
