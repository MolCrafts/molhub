import { readFile } from "node:fs/promises";
import path from "node:path";
import type { FileStore } from "../file-store.js";
import { ProjectLock } from "../project-lock.js";
import type { Snapshots } from "../snapshots.js";
import { AtomicFile, ProjectFile } from "./file.js";
import { ProjectManifest } from "./manifest.js";
import { ProjectStatus } from "./status.js";
import { ProjectError } from "./toml.js";

/** Own the project files. Snapshot selection belongs to the supplied client. */
export class ProjectLocker {
  readonly path: string;
  readonly intent: ProjectFile;
  constructor(directory = ".") {
    this.path = path.join(directory, "molhub.lock");
    this.intent = new ProjectFile(directory);
  }
  async read() {
    try {
      return ProjectLock.parse(await readFile(this.path));
    } catch (error) {
      if (error instanceof ProjectError) throw error;
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return null;
      throw new ProjectError("project_io_error", String(error));
    }
  }
  async lock(snapshots: Pick<Snapshots, "selected">, { refresh = false } = {}) {
    const intent = ProjectManifest.parse(await this.intent.read());
    const old = await this.read();
    const { registry, metadata } = await snapshots.selected;
    const candidate = await ProjectLock.resolve(
      intent,
      (pin) => registry.evidence(pin),
      metadata?.revision ?? null,
    );
    if (old && !candidate.replaces(old, refresh)) return old;
    await new AtomicFile(this.path).publish(candidate.toJson(), !old);
    return candidate;
  }
  async status(snapshots: Pick<Snapshots, "selected" | "status">, store: FileStore) {
    let intent: ProjectManifest | null = null;
    try {
      intent = ProjectManifest.parse(await this.intent.read());
    } catch (error) {
      if (!(error instanceof ProjectError && error.code === "project_missing")) throw error;
    }
    const lock = await this.read();
    const meta = await snapshots.status();
    const selected = meta.schema ? await snapshots.selected : null;
    return new ProjectStatus(store).compare(
      intent,
      lock,
      selected ? (pin) => selected.registry.evidence(pin) : null,
      selected?.metadata?.revision ?? null,
    );
  }
}
