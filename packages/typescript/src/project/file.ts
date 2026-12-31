import { randomUUID } from "node:crypto";
import fs, { open, readFile, rm } from "node:fs/promises";
import path from "node:path";
import { ProjectManifest } from "./manifest.js";
import { ProjectError } from "./toml.js";

/** Atomic publication of molhub.toml in one project directory. */
export class ProjectFile {
  readonly path: string;

  constructor(directory = ".") {
    this.path = path.join(directory, "molhub.toml");
  }

  async read(): Promise<string> {
    try {
      const bytes = await readFile(this.path);
      return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    } catch (error) {
      if (error instanceof TypeError) throw new ProjectError("invalid_project", "Expected UTF-8.");
      if ((error as NodeJS.ErrnoException).code === "ENOENT")
        throw new ProjectError("project_missing", this.path);
      throw new ProjectError("project_io_error", String(error));
    }
  }

  /** Fail if any path already exists at molhub.toml. */
  async init(): Promise<void> {
    await new AtomicFile(this.path).publish(ProjectManifest.empty().toToml(), true);
  }

  async write(manifest: ProjectManifest, original: string): Promise<void> {
    const text = manifest.toToml();
    if (text !== original) await new AtomicFile(this.path).publish(text, false);
  }
}

/** Publish a complete project document in the destination directory. */
export class AtomicFile {
  constructor(readonly path: string) {}
  async publish(text: string, create: boolean): Promise<void> {
    const temp = `${this.path}.${randomUUID()}.tmp`;
    try {
      const file = await open(temp, "wx", 0o600);
      try {
        try {
          await file.writeFile(text, "utf8");
          await file.sync();
        } finally {
          await file.close();
        }
        if (create) await fs.link(temp, this.path);
        else await fs.rename(temp, this.path);
      } finally {
        await rm(temp, { force: true });
      }
    } catch (error) {
      if (create && (error as NodeJS.ErrnoException).code === "EEXIST")
        throw new ProjectError("project_exists", this.path);
      throw new ProjectError("project_io_error", String(error));
    }
  }
}
