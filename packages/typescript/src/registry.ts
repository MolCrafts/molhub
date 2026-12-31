import type { ValidateFunction } from "ajv";

import { VersionComparison } from "./comparison.js";
import { Coordinate } from "./coordinate.js";
import type { ArtifactKind } from "./coordinate.js";
import { InvalidCoordinate, InvalidLocator, InvalidManifest, UnknownArtifact } from "./errors.js";
import { ArtifactFamily } from "./family.js";
import validateRegistryDocument from "./generated-registry-validator.js";
import { Locator } from "./locator.js";
import { artifactsByRole, compareCodePoints } from "./manifest.js";
import { parameterIssue, profileIssues } from "./profiles.js";
import type { MolhubRegistry, RegistryEntry } from "./types.js";

export interface SearchQuery {
  readonly kind?: ArtifactKind;
  readonly query?: string;
}

const VALIDATE_REGISTRY = validateRegistryDocument as ValidateFunction;

export class Registry {
  readonly entries: readonly RegistryEntry[];
  readonly #byCoordinate: ReadonlyMap<string, RegistryEntry>;

  constructor(document: MolhubRegistry) {
    if (Array.isArray(document?.entries)) {
      for (const [index, entry] of document.entries.entries()) {
        const issue = parameterIssue(entry);
        if (issue)
          throw new InvalidManifest(
            `/entries/${index}${issue.path}: ${issue.message}`,
            "invalid_profile",
          );
      }
    }
    if (!VALIDATE_REGISTRY(document)) {
      const profile = VALIDATE_REGISTRY.errors?.find((error) =>
        error.instancePath.includes("/profile"),
      );
      if (profile)
        throw new InvalidManifest(`${profile.instancePath}: ${profile.message}`, "invalid_profile");
      throw new InvalidManifest("Registry does not match spec/registry.schema.yaml.");
    }
    Registry.checkCoordinates(document.entries);
    this.entries = document.entries;
    this.#byCoordinate = new Map(document.entries.map((entry) => [entry.coordinate, entry]));
  }

  private static checkCoordinates(entries: readonly RegistryEntry[]): void {
    const seen = new Set<string>();
    let previous: string | undefined;
    for (const entry of entries) {
      const parsed = Coordinate.parse(entry.coordinate);
      if (
        parsed.kind !== entry.kind ||
        parsed.namespace !== entry.namespace ||
        parsed.name !== entry.name ||
        parsed.version !== entry.version
      ) {
        throw new InvalidManifest(`Registry entry fields disagree with ${entry.coordinate}.`);
      }
      if (seen.has(entry.coordinate))
        throw new InvalidManifest(`Registry contains ${entry.coordinate} twice.`);
      if (previous !== undefined && compareCodePoints(previous, entry.coordinate) > 0) {
        throw new InvalidManifest("Registry entries are not ordered by coordinate.");
      }
      const roles = artifactsByRole(entry);
      if (entry.profile?.kind === "model") {
        const [issue] = profileIssues(entry.profile, roles);
        if (issue)
          throw new InvalidManifest(
            `${entry.coordinate}${issue.path}: ${issue.message}`,
            "invalid_profile",
          );
      }
      for (const artifact of entry.artifacts) {
        for (const text of artifact.locators) {
          try {
            Locator.parse(text.trimEnd());
          } catch (error) {
            if (!(error instanceof InvalidLocator)) throw error;
            throw new InvalidManifest(`${entry.coordinate} ${artifact.role}: ${error.message}`);
          }
        }
      }
      seen.add(entry.coordinate);
      previous = entry.coordinate;
    }
  }

  resolve(value: string | Coordinate): RegistryEntry {
    const coordinate = value instanceof Coordinate ? value : Coordinate.parse(value);
    const entry = this.#byCoordinate.get(coordinate.canonical);
    if (entry) return entry;
    const versions = this.versions(coordinate.unversioned);
    throw new UnknownArtifact(
      versions.length > 0
        ? `${coordinate.canonical} is not registered. Available versions: ${versions.join(", ")}.`
        : `${coordinate.canonical} is not registered.`,
    );
  }

  /** Derive every family without reordering the aggregate. */
  families(): ArtifactFamily[] {
    const groups = new Map<string, string[]>();
    for (const entry of this.entries) {
      const id = entry.coordinate.slice(0, entry.coordinate.lastIndexOf("@"));
      const labels = groups.get(id);
      if (labels) labels.push(entry.version);
      else groups.set(id, [entry.version]);
    }
    return [...groups]
      .sort(([a], [b]) => compareCodePoints(a, b))
      .map(([id, labels]) => new ArtifactFamily(id, labels));
  }

  /** Return null for an absent family. An explicit head must exist. */
  family(id: string, head?: string): ArtifactFamily | null {
    if (typeof id !== "string" || Coordinate.parse(`${id}@0`).unversioned !== id)
      throw new InvalidCoordinate("Expected kind:namespace/name.");
    const prefix = `${id}@`;
    const labels = this.entries
      .filter((entry) => entry.coordinate.startsWith(prefix))
      .map((entry) => entry.version);
    return labels.length || head !== undefined ? new ArtifactFamily(id, labels, head) : null;
  }

  versions(id: string): string[] {
    return this.family(id)?.versions.map((pin) => pin.label) ?? [];
  }

  compare(left: string | Coordinate, right: string | Coordinate): VersionComparison {
    return new VersionComparison(this.resolve(left), this.resolve(right));
  }

  search(filters: SearchQuery = {}): RegistryEntry[] {
    const query = filters.query?.trim().toLocaleLowerCase();
    return this.entries
      .filter((entry) => filters.kind === undefined || entry.kind === filters.kind)
      .filter((entry) => !query || searchable(entry).includes(query))
      .slice()
      .sort((left, right) => compareCodePoints(left.coordinate, right.coordinate));
  }
}

function searchable(entry: RegistryEntry): string {
  return [
    entry.coordinate,
    entry.title,
    entry.description ?? "",
    entry.license ?? "",
    ...entry.targets.graph_level,
    ...entry.targets.atom_level,
  ]
    .join("\n")
    .toLocaleLowerCase();
}
