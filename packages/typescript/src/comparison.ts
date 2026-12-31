import { FamilyMismatch } from "./errors.js";
import { artifactsByRole, compareCodePoints } from "./manifest.js";
import type { ModelProfile, Profile, RegistryArtifact, RegistryEntry } from "./types.js";

type Evidence =
  | string
  | number
  | boolean
  | null
  | RegistryArtifact
  | Profile
  | ModelProfile["hyperparameters"]
  | ModelProfile["inputs"]
  | ModelProfile["evaluations"]
  | readonly string[];

export interface MetadataChange {
  readonly path: string[];
  readonly operation: "added" | "removed" | "changed";
  readonly before: Evidence;
  readonly after: Evidence;
}

/** Ordered metadata differences between two resolved pins. */
export class VersionComparison {
  readonly left: string;
  readonly right: string;
  readonly changes: MetadataChange[] = [];

  constructor(a: RegistryEntry, b: RegistryEntry) {
    this.left = a.coordinate;
    this.right = b.coordinate;
    if (a.kind !== b.kind || a.namespace !== b.namespace || a.name !== b.name) {
      throw new FamilyMismatch(`${this.left} and ${this.right} belong to different families.`);
    }
    this.record(["title"], a.title, b.title);
    for (const key of ["description", "license"] as const) {
      this.record([key], a[key] || null, b[key] || null);
    }
    this.record(["doi"], a.doi, b.doi);
    for (const scope of ["graph_level", "atom_level"] as const) {
      this.record(["targets", scope], a.targets[scope], b.targets[scope]);
    }
    const old = artifactsByRole(a);
    const current = artifactsByRole(b);
    const roles = new Set([...old.keys(), ...current.keys()]);
    for (const role of [...roles].sort(compareCodePoints)) {
      const before = old.get(role);
      const after = current.get(role);
      if (!before || !after) {
        this.record(["artifacts", role], before ?? null, after ?? null);
        continue;
      }
      for (const key of [
        "filename",
        "format",
        "media_type",
        "size",
        "locators",
        "digest",
      ] as const) {
        this.record(["artifacts", role, key], before[key], after[key]);
      }
    }
    this.record(["profile"], a.profile ?? null, b.profile ?? null);
  }

  private static equal(a: unknown, b: unknown): boolean {
    if (a === b) return true;
    if (!a || !b || typeof a !== "object" || typeof b !== "object") return false;
    if (Array.isArray(a) !== Array.isArray(b)) return false;
    return (
      Object.keys(a).length === Object.keys(b).length &&
      Object.entries(a).every(
        ([key, value]) =>
          Object.hasOwn(b, key) && VersionComparison.equal(value, Reflect.get(b, key)),
      )
    );
  }

  private record(path: string[], before: Evidence, after: Evidence): void {
    if (before === after) return;
    if (
      before &&
      after &&
      typeof before === "object" &&
      typeof after === "object" &&
      !Array.isArray(before) &&
      !Array.isArray(after)
    ) {
      const keys = new Set([...Object.keys(before), ...Object.keys(after)]);
      for (const key of [...keys].sort(compareCodePoints)) {
        this.record(
          [...path, key],
          Object.hasOwn(before, key) ? Reflect.get(before, key) : null,
          Object.hasOwn(after, key) ? Reflect.get(after, key) : null,
        );
      }
      return;
    }
    if (Array.isArray(before) && VersionComparison.equal(before, after)) return;
    this.changes.push({
      path,
      operation: before === null ? "added" : after === null ? "removed" : "changed",
      before: structuredClone(before),
      after: structuredClone(after),
    });
  }
}
