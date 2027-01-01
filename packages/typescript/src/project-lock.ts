import { REGISTRY_SCHEMA } from "./generated-registry-schema.js";
import {
  canonicalJson,
  checkLockValue,
  decodeLock,
  type LockDocument,
  ParsedLock,
} from "./parsed-lock.js";
import type { ProjectManifest } from "./project/manifest.js";
import { ProjectError } from "./project/toml.js";
import { Registry } from "./registry.js";
import type { RegistryEntry } from "./types.js";

export type { LockDocument } from "./parsed-lock.js";

type Evidence = LockDocument["artifacts"][number]["manifest"];

/** Generation and update policy are available from core and Node only. */
export class ProjectLock extends ParsedLock {
  static override parse(raw: string | Uint8Array): ProjectLock {
    return new ProjectLock(decodeLock(raw));
  }

  // biome-ignore lint/complexity/noUselessConstructor: Core permits document construction. The browser constructor is protected.
  constructor(document: unknown) {
    super(document);
  }

  static project(entry: RegistryEntry, pin?: string, safety = true): Evidence {
    try {
      checkLockValue(entry, safety);
      const admitted = new Registry({ entries: [entry] });
      const detached = admitted.evidence(pin ?? entry.coordinate);
      if (!detached) throw new ProjectError("invalid_lock");
      return {
        ...detached,
        artifacts: detached.artifacts.map(({ digest, ...file }) =>
          digest === null ? file : { ...file, digest },
        ),
      };
    } catch (error) {
      if (error instanceof ProjectError) throw error;
      throw new ProjectError("invalid_lock");
    }
  }

  /** Resolve against one selected registry without fetching artifacts. */
  static async resolve(
    intent: ProjectManifest,
    lookup: (pin: string) => RegistryEntry | undefined,
    revision: string | null,
  ) {
    const evidence = new Map<string, Evidence>();
    const resolved = await intent.resolve((pin) => {
      const entry = lookup(pin);
      if (entry === undefined) return;
      const manifest = ProjectLock.project(entry, pin, false);
      evidence.set(pin, manifest);
      return manifest.artifacts.map((a) => a.role);
    });
    return new ProjectLock({
      schema_version: 1,
      registry: { schema: REGISTRY_SCHEMA.$id, source_revision: revision },
      artifacts: resolved.entries.map(({ coordinate, roles }) => {
        const entry = evidence.get(coordinate);
        if (!entry) throw new ProjectError("unknown_artifact", coordinate);
        return { coordinate, selected_roles: roles, manifest: entry };
      }),
    });
  }

  /** Compare every retained manifest before considering a refresh. */
  replaces(old: ProjectLock, refresh = false) {
    const before = old.document;
    const after = this.document;
    const prior = new Map(before.artifacts.map((row) => [row.coordinate, row]));
    for (const row of after.artifacts) {
      const previous = prior.get(row.coordinate);
      if (previous && canonicalJson(previous.manifest) !== canonicalJson(row.manifest))
        throw new ProjectError("registry_drift", row.coordinate);
    }
    if (!refresh && before.registry.source_revision !== after.registry.source_revision) {
      const selection = (doc: LockDocument) =>
        JSON.stringify(doc.artifacts.map((row) => [row.coordinate, row.selected_roles]));
      if (selection(before) !== selection(after)) throw new ProjectError("refresh_required");
      return false;
    }
    return this.toJson() !== old.toJson();
  }
}
