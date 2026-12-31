import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { expect, it, rstest } from "@rstest/core";
import { ProjectLocker } from "../../src/project/locker.js";
import type { Snapshots } from "../../src/snapshots.js";

it("never publishes after a failed initial link", async () => {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), "lock-"));
  const locker = new ProjectLocker(directory);
  await locker.intent.init();
  const spy = rstest.spyOn(fs, "link").mockRejectedValue(new Error("interrupted"));
  try {
    const snapshots = { selected: Promise.resolve({ registry: {}, metadata: null }) } as Pick<
      Snapshots,
      "selected"
    >;
    await expect(locker.lock(snapshots)).rejects.toThrow("project_io_error");
    expect(spy).toHaveBeenCalledTimes(1);
    expect(await fs.readdir(directory)).toEqual(["molhub.toml"]);
  } finally {
    spy.mockRestore();
    await fs.rm(directory, { recursive: true });
  }
});

it("removes a partially written temporary lock without changing the previous lock", async () => {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), "partial-"));
  const locker = new ProjectLocker(directory);
  await locker.intent.init();
  const snapshots = { selected: Promise.resolve({ registry: {}, metadata: null }) } as Pick<
    Snapshots,
    "selected"
  >;
  const original = (await locker.lock(snapshots)).toJson();
  const open = fs.open;
  const spy = rstest.spyOn(fs, "open").mockImplementation(async (file, flags, mode) => {
    const handle = await open(file, flags, mode);
    rstest.spyOn(handle, "writeFile").mockImplementation(async () => {
      await handle.write("partial");
      throw new Error("disk full");
    });
    return handle;
  });
  try {
    const revised = {
      selected: Promise.resolve({ registry: {}, metadata: { revision: "b".repeat(40) } }),
    } as Pick<Snapshots, "selected">;
    await expect(locker.lock(revised, { refresh: true })).rejects.toThrow("project_io_error");
    expect(spy).toHaveBeenCalledTimes(1);
    expect(await fs.readFile(locker.path, "utf8")).toBe(original);
    expect((await fs.readdir(directory)).sort()).toEqual(["molhub.lock", "molhub.toml"]);
  } finally {
    spy.mockRestore();
    await fs.rm(directory, { recursive: true });
  }
});
