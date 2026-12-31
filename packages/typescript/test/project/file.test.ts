import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { expect, it, rstest } from "@rstest/core";
import { ProjectFile } from "../../src/project/file.js";
import { ProjectManifest } from "../../src/project/manifest.js";

for (const after of [false, true]) {
  for (const operation of ["link", "rename"] as const) {
    it(`interrupts ${after ? "after " : "before "}${operation}`, async () => {
      const dir = await fs.mkdtemp(path.join(os.tmpdir(), "intent-"));
      const project = new ProjectFile(dir);
      const create = operation === "link";
      if (!create) await fs.writeFile(project.path, "old");
      const publish = fs[operation];
      const spy = rstest.spyOn(fs, operation).mockImplementation(async (source, destination) => {
        if (after) await publish(source, destination);
        throw new Error("interrupted");
      });
      try {
        await expect(
          create ? project.init() : project.write(ProjectManifest.empty(), "old"),
        ).rejects.toThrow("project_io_error");
        expect(spy).toHaveBeenCalledTimes(1);
        if (create && !after) expect(await fs.readdir(dir)).toEqual([]);
        else {
          expect(await fs.readdir(dir)).toEqual(["molhub.toml"]);
          expect(await project.read()).toBe(after ? "schema_version = 1\n" : "old");
        }
      } finally {
        spy.mockRestore();
        await fs.rm(dir, { recursive: true });
      }
    });
  }
}
