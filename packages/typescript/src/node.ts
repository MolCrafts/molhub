import { join } from "node:path";
import { Catalog } from "./catalog.js";
import type { VersionComparison } from "./comparison.js";
import { type ArtifactKind, Coordinate } from "./coordinate.js";
import { UnknownArtifact } from "./errors.js";
import { Fetcher, type FetcherOptions } from "./fetcher.js";
import { SnapshotHTTP } from "./snapshot-http.js";
import { SnapshotStore } from "./snapshot-store.js";
import { Snapshots } from "./snapshots.js";

import type { MolhubRegistry, RegistryEntry } from "./types.js";

export interface NodeMolhubOptions extends FetcherOptions {
  readonly origin?: string;
  readonly registry?: MolhubRegistry | string;
}

export class Molhub extends Catalog {
  readonly snapshots: Snapshots;
  readonly #fetcher: Fetcher;

  constructor(options: NodeMolhubOptions = {}) {
    super(async () => (await this.snapshots.selected).registry);
    this.#fetcher = new Fetcher(options);
    this.snapshots = new Snapshots(
      new SnapshotStore(join(this.#fetcher.store.root, "registry")),
      new SnapshotHTTP(options.fetch, this.#fetcher.offline),
      options.registry,
      options.origin,
    );
  }

  override async resolve(coordinate: string): Promise<RegistryEntry> {
    return this.#withSnapshotContext(super.resolve(coordinate));
  }

  override async compare(left: string, right: string): Promise<VersionComparison> {
    return this.#withSnapshotContext(super.compare(left, right));
  }

  async #withSnapshotContext<T>(lookup: Promise<T>): Promise<T> {
    try {
      return await lookup;
    } catch (error) {
      if (!(error instanceof UnknownArtifact)) throw error;
      const status = await this.snapshots.status();
      throw new UnknownArtifact(
        `unknown_artifact: ${error.message} source=${status.source} revision=${status.revision}`,
      );
    }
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

export { type MetadataChange, VersionComparison } from "./comparison.js";
export { type ArtifactKind, Coordinate } from "./coordinate.js";
export { Digest, digestBytes } from "./digest.js";
export * from "./errors.js";
export { ArtifactFamily, type FamilyVersion } from "./family.js";
export { Fetcher, type FetcherOptions } from "./fetcher.js";
export { FileStore } from "./file-store.js";
export { PROJECT_LOCK_SCHEMA } from "./generated-project-lock-schema.js";
export { ManifestValidator, serializeManifest } from "./manifest.js";
export { ProjectCitation } from "./project/citation.js";
export { ProjectFile } from "./project/file.js";
export { ProjectLocker } from "./project/locker.js";
export { ProjectManifest } from "./project/manifest.js";
export { type RoleResult, SyncPlan } from "./project/sync.js";
export { ProjectError } from "./project/toml.js";
export { type LockDocument, ProjectLock } from "./project-lock.js";
export { Registry, type SearchQuery } from "./registry.js";
export {
  DirectSource,
  FigshareSource,
  HuggingFaceSource,
  MolhubSource,
  type RemoteFile,
  type Source,
  Sources,
  ZenodoSource,
} from "./source.js";
export type * from "./types.js";
