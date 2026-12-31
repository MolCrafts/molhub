import { Catalog } from "./catalog.js";
import { RegistryJson } from "./registry-json.js";
import { Registry } from "./registry.js";
import type { MolhubRegistry } from "./types.js";

export interface BrowserMolhubOptions {
  readonly registry: MolhubRegistry | string;
  readonly fetch?: typeof globalThis.fetch;
}

export class Molhub extends Catalog {
  constructor(options: BrowserMolhubOptions) {
    super(loadRegistry(options.registry, options.fetch ?? globalThis.fetch));
  }
}

async function loadRegistry(
  input: MolhubRegistry | string,
  fetcher: typeof globalThis.fetch,
): Promise<Registry> {
  if (typeof input !== "string") return new Registry(input);
  const response = await fetcher(input, { headers: { accept: "application/json" } });
  if (!response.ok) throw new Error(`Registry ${input} returned HTTP ${response.status}.`);
  return new Registry(await new RegistryJson().read(response));
}

export { Coordinate, type ArtifactKind } from "./coordinate.js";
export { ManifestValidator, serializeManifest } from "./manifest.js";
export { Registry, type SearchQuery } from "./registry.js";
export type * from "./types.js";
export {
  FamilyMismatch,
  InvalidCoordinate,
  UnknownArtifact,
} from "./errors.js";
export { ArtifactFamily, type FamilyVersion } from "./family.js";
export { VersionComparison, type MetadataChange } from "./comparison.js";
export { ParsedLock as ProjectLock, type LockDocument } from "./parsed-lock.js";
export { PROJECT_LOCK_SCHEMA } from "./generated-project-lock-schema.js";
export { ProjectError } from "./project/toml.js";
