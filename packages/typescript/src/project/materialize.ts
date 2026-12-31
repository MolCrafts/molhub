import { randomUUID } from "node:crypto";
import { constants, copyFile, lstat, mkdir, rename, rm } from "node:fs/promises";
import path from "node:path";
import type { Digest } from "../digest.js";
import { Fetcher } from "../fetcher.js";
import { ProjectError } from "./toml.js";

/** Never follow even a dangling symlink in a project or shared-cache path. */
export class Destination {
  static async check(target: string, directory = false) {
    const absolute = path.resolve(target);
    let current = path.parse(absolute).root;
    try {
      for (const component of absolute.slice(current.length).split(path.sep)) {
        current = path.join(current, component);
        const info = await lstat(current);
        if (info.isSymbolicLink()) throw new ProjectError("unsafe_destination");
        if (directory || current !== absolute ? !info.isDirectory() : !info.isFile())
          throw new ProjectError("project_io_error");
      }
    } catch (error) {
      if (error instanceof ProjectError) throw error;
      if ((error as NodeJS.ErrnoException).code !== "ENOENT")
        throw new ProjectError("project_io_error");
    }
  }

  /** Recheck staged bytes before replacing a previous copy. */
  constructor(private readonly target: string) {}
  async copy(source: string, digest: Digest | undefined, size: number | null) {
    const target = this.target;
    await Destination.check(target);
    const parent = path.dirname(target);
    await mkdir(parent, { recursive: true });
    const staged = path.join(parent, randomUUID());
    try {
      await copyFile(source, staged, constants.COPYFILE_EXCL);
      const state = await Fetcher.verify(staged, digest, size);
      if (state === "verified") await rename(staged, target);
      return state;
    } finally {
      await rm(staged, { force: true });
    }
  }
}
