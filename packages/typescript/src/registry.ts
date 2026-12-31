import type { ValidateFunction } from "ajv";

import { VersionComparison } from "./comparison.js";
import { Coordinate } from "./coordinate.js";
import type { ArtifactKind } from "./coordinate.js";
import { Digest } from "./digest.js";
import { InvalidCoordinate, InvalidManifest, SnapshotError, UnknownArtifact } from "./errors.js";
import { ArtifactFamily } from "./family.js";
import validateRegistryDocument from "./generated-registry-validator.js";
import { Locator } from "./locator.js";
import { ManifestValidator, artifactsByRole, compareCodePoints } from "./manifest.js";
import { parameterIssue, profileIssues } from "./profiles.js";
import type { MolhubRegistry, RegistryArtifact, RegistryEntry } from "./types.js";

export interface SearchQuery {
  readonly kind?: ArtifactKind;
  readonly query?: string;
  readonly namespace?: string;
  readonly license?: string;
  readonly source?: string;
  readonly format?: string;
  readonly inspectable?: "direct" | "derived" | "unsupported";
  readonly target?: string;
  readonly scope?: "graph" | "atom";
  readonly versions?: "all" | "head";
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

  /** Search canonical pins. Select family heads before applying exact filters. */
  search(filters: SearchQuery = {}): RegistryEntry[] {
    const {
      kind,
      namespace,
      license,
      source,
      format,
      inspectable,
      target,
      scope,
      versions = "all",
    } = filters;
    if (versions !== "all" && versions !== "head") throw new Error("versions must be all or head");
    if (scope !== undefined && (target === undefined || !["graph", "atom"].includes(scope)))
      throw new Error("scope requires a target and must be graph or atom");
    if (inspectable !== undefined && !["direct", "derived", "unsupported"].includes(inspectable))
      throw new Error("inspectable must be direct, derived or unsupported");
    const heads =
      versions === "head"
        ? new Set(this.families().map((group) => group.head_coordinate))
        : undefined;
    const query = filters.query?.trim().toLowerCase();
    return this.entries.filter((entry) => {
      if (heads && !heads.has(entry.coordinate)) return false;
      if (kind !== undefined && entry.kind !== kind) return false;
      if (namespace !== undefined && entry.namespace !== namespace) return false;
      if (license !== undefined && entry.license !== license) return false;
      if (query && !searchable(entry).some((field) => field.toLowerCase().includes(query)))
        return false;
      if (
        target !== undefined &&
        !(
          (scope !== "atom" && entry.targets.graph_level.includes(target)) ||
          (scope !== "graph" && entry.targets.atom_level.includes(target))
        )
      )
        return false;
      if (source === undefined && format === undefined && inspectable === undefined) return true;
      return entry.artifacts.some(
        (role) =>
          (format === undefined || role.format === format) &&
          (source === undefined ||
            role.locators.some((text) => Locator.parse(text).scheme === source)) &&
          (inspectable === undefined || inspectability(role) === inspectable),
      );
    });
  }
}

const directFormats = new Set([
  "chgcar",
  "cif",
  "cube",
  "dcd",
  "extxyz",
  "gro",
  "lammps",
  "lammps-dump",
  "mol2",
  "pdb",
  "poscar",
  "sdf",
  "trr",
  "xtc",
  "xyz",
]);
const directMedia = new Set([
  "chemical/x-cif",
  "chemical/x-mdl-sdfile",
  "chemical/x-pdb",
  "chemical/x-xyz",
]);

// Same declared-byte decisions as apps/web/app/src/lib/inspectability.ts.
function inspectability(role: RegistryArtifact): NonNullable<SearchQuery["inspectable"]> {
  const media = role.media_type?.toLowerCase() ?? "";
  const format = role.format?.toLowerCase() ?? "";
  if (directFormats.has(format) || directMedia.has(media)) {
    if (!role.locators.some((text) => ["http", "https"].includes(Locator.parse(text).scheme)))
      return "unsupported";
    return role.size !== null && role.size > 16 * 1024 * 1024 ? "derived" : "direct";
  }
  if (
    format === "mrec" ||
    format === "psmiles-csv" ||
    ["application/gzip", "application/x-tar", "application/zip"].includes(media)
  )
    return "derived";
  return "unsupported";
}

function tags(value: unknown): string[] {
  if (typeof value === "string") return [value];
  return value && typeof value === "object" ? Object.values(value).flatMap(tags) : [];
}

function searchable(entry: RegistryEntry): string[] {
  return [
    entry.coordinate,
    entry.title,
    entry.description ?? "",
    entry.license ?? "",
    entry.doi ?? "",
    ...entry.targets.graph_level,
    ...entry.targets.atom_level,
    ...entry.artifacts.flatMap((artifact) => [artifact.role, artifact.filename]),
    ...tags(entry.profile),
  ];
}
