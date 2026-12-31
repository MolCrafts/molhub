import { Molhub, ProjectLock } from "../src/browser.js";
import { REGISTRY } from "./fixtures.js";

const hub = new Molhub({ registry: REGISTRY });

// @ts-expect-error Browser SDK deliberately has no filesystem-backed fetch method.
void hub.fetch("dataset:molcrafts/example@v1");

const lock = ProjectLock.parse("");
// @ts-expect-error Registry resolution belongs to core and Node.
void ProjectLock.resolve;
// @ts-expect-error Browser locks have no replacement policy.
void lock.replaces;
