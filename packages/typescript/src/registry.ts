import type { ValidateFunction } from "ajv";

import { VersionComparison } from "./comparison.js";
import { Coordinate } from "./coordinate.js";
import type { ArtifactKind } from "./coordinate.js";
import { Digest } from "./digest.js";
import { InvalidCoordinate, InvalidManifest, SnapshotError, UnknownArtifact } from "./errors.js";
import { ArtifactFamily } from "./family.js";
import validateRegistryDocument from "./generated-registry-validator.js";
import { ManifestValidator, artifactsByRole, compareCodePoints } from "./manifest.js";
import { parameterIssue, profileIssues } from "./profiles.js";
import type { MolhubRegistry, RegistryEntry } from "./types.js";

export interface SearchQuery {
  readonly kind?: ArtifactKind;
  readonly query?: string;
}

const VALIDATE_REGISTRY = validateRegistryDocument as ValidateFunction;

class InvalidRegistry extends InvalidManifest {
  readonly code = "invalid_registry";
}

export class Registry {
  readonly #entries: readonly RegistryEntry[];

  get entries(): readonly RegistryEntry[] {
    return structuredClone(this.#entries);
  }

  get size(): number {
    return this.#entries.length;
  }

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
      throw new InvalidRegistry(
        "invalid_registry: Registry does not match spec/registry.schema.yaml.",
      );
    }
    Registry.checkCoordinates(document.entries);
    this.#entries = structuredClone(document.entries);
    this.#byCoordinate = new Map(this.#entries.map((entry) => [entry.coordinate, entry]));
  }

  private static checkUnicode(value: unknown, profile: boolean): void {
    if (typeof value === "string" && /\p{Cs}/u.test(value)) {
      if (profile) throw new InvalidManifest("Expected Unicode scalar values.", "invalid_profile");
      throw new InvalidRegistry("invalid_registry: Expected Unicode scalar values.");
    }
    if (value && typeof value === "object") {
      for (const [key, item] of Object.entries(value)) {
        Registry.checkUnicode(key, profile);
        Registry.checkUnicode(item, profile);
      }
    }
  }

  private static checkCoordinates(entries: readonly RegistryEntry[]): void {
    const seen = new Set<string>();
    let previous: string | undefined;
    for (const entry of entries) {
      for (const [field, value] of Object.entries(entry))
        Registry.checkUnicode(value, field === "profile");
      const parsed = Coordinate.parse(entry.coordinate);
      if (
        parsed.kind !== entry.kind ||
        parsed.namespace !== entry.namespace ||
        parsed.name !== entry.name ||
        parsed.version !== entry.version
      ) {
        throw new SnapshotError(
          "invalid_registry",
          `Registry entry fields disagree with ${entry.coordinate}.`,
        );
      }
      if (seen.has(entry.coordinate))
        throw new SnapshotError(
          "duplicate_coordinate",
          `Registry contains ${entry.coordinate} twice.`,
        );
      if (previous !== undefined && compareCodePoints(previous, entry.coordinate) > 0) {
        throw new SnapshotError(
          "invalid_registry",
          "Registry entries are not ordered by coordinate.",
        );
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
      let last = "";
      for (const artifact of roles.values()) {
        const role = artifact.role;

        if (
          compareCodePoints(role, last) < 0 ||
          !/^[A-Za-z0-9._@\u00a0-\ud7ff\ue000-\u{10ffff}-]+$/u.test(role) ||
          [".", "..", "__proto__"].includes(role)
        )
          throw new SnapshotError("invalid_registry", "Unsafe or unordered role");
        try {
          for (const text of artifact.locators) {
            if (ManifestValidator.locatorIssues(text, "", true).length)
              throw new SnapshotError("invalid_registry");
          }
          if (artifact.digest) Digest.parse(artifact.digest);
        } catch {
          throw new InvalidRegistry("invalid_registry: Invalid artifact");
        }

        last = role;
      }

      seen.add(entry.coordinate);
      previous = entry.coordinate;
    }
  }

  /** Snapshot evidence stays independent of caller-owned and public views. */
  evidence(pin: string): RegistryEntry | undefined {
    return structuredClone(this.#byCoordinate.get(pin));
  }

  resolve(value: string | Coordinate): RegistryEntry {
    const coordinate = value instanceof Coordinate ? value : Coordinate.parse(value);
    const entry = this.#byCoordinate.get(coordinate.canonical);
    if (entry) return structuredClone(entry);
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
    for (const entry of this.#entries) {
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
    const labels = this.#entries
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
    const query = filters.query?.trim().toLowerCase();
    return structuredClone(
      this.#entries
        .filter((entry) => filters.kind === undefined || entry.kind === filters.kind)
        .filter((entry) => !query || searchable(entry).includes(query)),
    );
  }
}

function searchable(entry: RegistryEntry): string {
  return [
    entry.coordinate,
    entry.title,
    entry.description ?? "",
    entry.license ?? "",
    entry.doi ?? "",
    ...entry.targets.graph_level,
    ...entry.targets.atom_level,
    ...entry.artifacts.flatMap((artifact) => [artifact.role, artifact.filename]),
  ]
    .join("\n")
    .toLowerCase();
}
