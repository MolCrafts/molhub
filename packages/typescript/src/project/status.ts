import { stat } from "node:fs/promises";
import path from "node:path";
import { Coordinate } from "../coordinate.js";
import type { FileStore } from "../file-store.js";
import { compareCodePoints } from "../manifest.js";
import { canonicalJson } from "../parsed-lock.js";
import { ProjectLock } from "../project-lock.js";
import type { RegistryArtifact, RegistryEntry } from "../types.js";
import type { ProjectManifest } from "./manifest.js";
import { ProjectError } from "./toml.js";

/** Inspect only selected local files, without digest verification. */
export class ProjectStatus {
  constructor(private readonly store: Pick<FileStore, "pathFor" | "root">) {}
  async compare(
    intent: ProjectManifest | null,
    lock: ProjectLock | null,
    lookup: ((pin: string) => RegistryEntry | undefined) | null,
    revision: string | null,
  ) {
    const doc = lock?.document;
    const locked = new Map(doc?.artifacts.map((row) => [row.coordinate, row]));
    const wanted = intent?.selections ?? new Map<string, string[] | null>();
    const roles_changed: string[] = [];
    const unresolved: string[] = [];
    const missing: string[] = [];
    const missing_roles: string[] = [];
    const drift: string[] = [];
    const cache = [];
    const added: string[] = [];
    const removed: string[] = [];
    for (const pin of [...new Set([...locked.keys(), ...wanted.keys()])].sort(compareCodePoints)) {
      const row = locked.get(pin);
      const raw = lookup?.(pin);
      const entry = raw === undefined ? undefined : ProjectLock.project(raw, pin);
      if (lookup && !entry) missing.push(pin);
      if (row && entry && canonicalJson(entry) !== canonicalJson(row.manifest)) drift.push(pin);
      if (wanted.has(pin)) {
        if (!row) added.push(pin);
        const declared = entry?.artifacts.map((a) => a.role);
        const roles = wanted.get(pin) ?? declared;
        if (!roles) unresolved.push(pin);
        else {
          if (row && JSON.stringify(roles) !== JSON.stringify(row.selected_roles))
            roles_changed.push(pin);
          const available = new Set(declared);
          if (entry && roles.some((role) => !available.has(role))) missing_roles.push(pin);
        }
      } else if (intent) removed.push(pin);
      if (row) {
        const selected = new Set(row.selected_roles);
        for (const file of row.manifest.artifacts) {
          if (selected.has(file.role)) cache.push(await this.inspect(pin, file));
        }
      }
    }
    return {
      intent_present: !!intent,
      lock_present: !!lock,
      registry_available: !!lookup,
      locked_revision: doc?.registry.source_revision ?? null,
      available_revision: revision,
      revision_changed: doc && lookup ? doc.registry.source_revision !== revision : null,
      added,
      removed,
      roles_changed,
      unresolved,
      missing,
      missing_roles,
      drift,
      cache,
    };
  }
  private async inspect(pin: string, file: Pick<RegistryArtifact, "role" | "size">) {
    const key = `${Coordinate.parse(pin).cachePath}/${file.role}`;
    const target = this.store.pathFor(key);
    let state = "missing";
    try {
      const info = await stat(target);
      if (!info.isFile()) throw new Error("Expected a regular cache file.");
      state =
        !info.size || (file.size !== null && file.size !== info.size) ? "size_mismatch" : "present";
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT")
        throw new ProjectError("project_io_error", String(error));
    }
    return { path: path.relative(this.store.root, target).split(path.sep).join("/"), state };
  }
}
