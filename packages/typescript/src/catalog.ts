import type { VersionComparison } from "./comparison.js";
import type { ArtifactFamily } from "./family.js";
import type { Registry, SearchQuery } from "./registry.js";
import type { RegistryEntry } from "./types.js";

/** Shared read-only registry operations while a browser or Node snapshot loads. */
export class Catalog {
  constructor(
    protected readonly registry: Promise<
      Pick<Registry, "resolve" | "search" | "family" | "families" | "versions" | "compare">
    >,
  ) {}

  async resolve(coordinate: string): Promise<RegistryEntry> {
    return (await this.registry).resolve(coordinate);
  }

  async search(filters: SearchQuery = {}): Promise<RegistryEntry[]> {
    return (await this.registry).search(filters);
  }

  async families(): Promise<ArtifactFamily[]> {
    return (await this.registry).families();
  }

  async family(id: string, head?: string): Promise<ArtifactFamily | null> {
    return (await this.registry).family(id, head);
  }

  async versions(id: string): Promise<string[]> {
    return (await this.registry).versions(id);
  }

  async compare(left: string, right: string): Promise<VersionComparison> {
    return (await this.registry).compare(left, right);
  }
}
