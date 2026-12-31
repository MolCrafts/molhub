# @molcrafts/molhub

TypeScript client for the MolHub registry.

```bash
npm install @molcrafts/molhub
```

Browser code can resolve and search a registry:

```ts
import { Molhub } from "@molcrafts/molhub";

const hub = new Molhub({ registry: "/registry.json" });
const entries = await hub.search({ query: "qm9" });
```

Node code additionally fetches artifacts into the cache shared with the Python
client:

```ts
import { Molhub } from "@molcrafts/molhub/node";

const hub = new Molhub({ registry: "./registry.json" });
const files = await hub.fetch("dataset:molcrafts/qm9@v2");
```

`@molcrafts/molhub/core` exports coordinates, manifests, registry types, and
the shared validator without browser or filesystem I/O.

Without an explicit registry, Node uses the environment, the shared snapshot
in `$MOLHUB_HOME/registry`, then the bundled catalog. Run
`molhub-js registry status` to inspect the selection. Set
`MOLHUB_REGISTRY_ORIGIN` to a trusted distribution base URL before
`molhub-js registry update`. Use `molhub-js registry rollback <commit>`
for a retained revision. Set `MOLHUB_OFFLINE=1` to allow only local reads.
