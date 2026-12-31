import { FamilyMismatch } from "./errors.js";
import { compareCodePoints } from "./manifest.js";
import type { RegistryArtifact, RegistryEntry } from "./types.js";

type Evidence = string | number | null | string[] | RegistryArtifact;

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
    const old = new Map(a.artifacts.map((item) => [item.role, item]));
    const current = new Map(b.artifacts.map((item) => [item.role, item]));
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
  }

  private record(path: string[], before: Evidence, after: Evidence): void {
    if (before === after) return;
    if (
      Array.isArray(before) &&
      Array.isArray(after) &&
      before.length === after.length &&
      before.every((value, i) => value === after[i])
    )
      return;
    this.changes.push({
      path,
      operation: before === null ? "added" : after === null ? "removed" : "changed",
      before,
      after,
    });
  }
}
