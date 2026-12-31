import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { expect, it, rstest } from "@rstest/core";
import { Destination } from "../../src/project/materialize.js";

it("preserves previous bytes on mismatches and interrupted promotion", async () => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "copy-"));
  const source = path.join(dir, "input");
  const target = path.join(dir, "old");
  const spy = rstest.spyOn(fs, "rename").mockRejectedValue(new Error("interrupted"));
  try {
    await fs.writeFile(source, "new");
    await fs.writeFile(target, "old");
    expect(await new Destination(target).copy(source, undefined, 4)).toBe("size_mismatch");
    expect(spy).not.toHaveBeenCalled();
    await expect(new Destination(target).copy(source, undefined, 3)).rejects.toThrow("interrupted");
    expect(await fs.readFile(target, "utf8")).toBe("old");
    expect((await fs.readdir(dir)).sort()).toEqual(["input", "old"]);
  } finally {
    spy.mockRestore();
    await fs.rm(dir, { recursive: true });
  }
});
