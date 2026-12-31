import { join } from "node:path";
import { UnknownArtifact } from "./errors.js";
import { SnapshotHTTP } from "./snapshot-http.js";
import { SnapshotStore } from "./snapshot-store.js";
import { Snapshots } from "./snapshots.js";

import { type ArtifactKind, Coordinate } from "./coordinate.js";
import { Fetcher, type FetcherOptions } from "./fetcher.js";

import type { SearchQuery } from "./registry.js";
import type { MolhubRegistry, RegistryEntry } from "./types.js";

export interface NodeMolhubOptions extends FetcherOptions {
  readonly origin?: string;
  readonly registry?: MolhubRegistry | string;
}

export class Molhub {
  readonly snapshots: Snapshots;
  readonly #fetcher: Fetcher;

  constructor(options: NodeMolhubOptions = {}) {
    this.#fetcher = new Fetcher(options);
    this.snapshots = new Snapshots(
      new SnapshotStore(join(this.#fetcher.store.root, "registry")),
      new SnapshotHTTP(options.fetch, this.#fetcher.offline),
      options.registry,
      options.origin,
    );
  }

  async resolve(coordinate: string): Promise<RegistryEntry> {
    const selected = await this.snapshots.selected;
    try {
      return selected.registry.resolve(coordinate);
    } catch (error) {
      if (!(error instanceof UnknownArtifact)) throw error;
      const status = await this.snapshots.status();
      throw new UnknownArtifact(
        `unknown_artifact: ${error.message} source=${status.source} revision=${status.revision}`,
      );
    }
  }

  async search(filters: SearchQuery = {}): Promise<RegistryEntry[]> {
    return (await this.snapshots.selected).registry.search(filters);
  }

  async fetch(
    coordinateText: string,
    options: { readonly roles?: readonly string[] } = {},
  ): Promise<Record<string, string>> {
    const coordinate = Coordinate.parse(coordinateText);
    const entry = await this.resolve(coordinate.canonical);
    const roles = options.roles ?? entry.artifacts.map((artifact) => artifact.role);
    const files: Record<string, string> = {};
    for (const role of roles) {
      const artifact = entry.artifacts.find((candidate) => candidate.role === role);
      if (!artifact)
        throw new Error(`${entry.coordinate} does not declare role ${JSON.stringify(role)}.`);
      files[role] = await this.#fetcher.fetch(
        artifact.locators,
        `${coordinate.cachePath}/${role}`,
        artifact.digest,
        artifact.size,
      );
    }
    return files;
  }
}

export { Coordinate, type ArtifactKind } from "./coordinate.js";
export { Digest, digestBytes } from "./digest.js";
export * from "./errors.js";
export { Fetcher, type FetcherOptions } from "./fetcher.js";
export { FileStore } from "./file-store.js";
export { ManifestValidator, serializeManifest } from "./manifest.js";
export { Registry, type SearchQuery } from "./registry.js";
export {
  DirectSource,
  FigshareSource,
  HuggingFaceSource,
  MolhubSource,
  Sources,
  ZenodoSource,
  type RemoteFile,
  type Source,
} from "./source.js";
export type * from "./types.js";
