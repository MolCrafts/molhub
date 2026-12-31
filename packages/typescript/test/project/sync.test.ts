import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { expect, it, rstest } from "@rstest/core";
import { AllLocatorsFailed } from "../../src/errors.js";
import type { Fetcher } from "../../src/fetcher.js";
import type { FileStore } from "../../src/file-store.js";
import type { ParsedLock } from "../../src/parsed-lock.js";
import { type RoleResult, SyncPlan } from "../../src/project/sync.js";

it("checks the last target before transfer and reports independent completions", async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "plan-"));
  const store = { root, pathFor: (key: string) => path.join(root, "files", key) } as FileStore;
  const files = ["a", "b", "unused"].map((role) => ({
    role,
    size: 4,
    locators: [`dummy://${role}`],
  }));
  const row = {
    coordinate: "dataset:org/demo@1",
    selected_roles: ["a", "b"],
    manifest: { artifacts: files },
  };
  const plan = new SyncPlan({ document: { artifacts: [row] } } as unknown as ParsedLock, store);
  const fetch = rstest.fn(async (_locators: string[], key: string) => {
    if (key.endsWith("/a")) throw new AllLocatorsFailed([]);
    return store.pathFor(key);
  });
  const fetcher = { store, fetch } as unknown as Fetcher;
  const into = path.join(root, "out");
  const target = path.join(into, "dataset/org/demo@1/b");
  try {
    await fs.mkdir(path.dirname(target), { recursive: true });
    await fs.mkdir(path.join(path.dirname(target), "a"));
    await fs.symlink(path.join(root, "absent"), target);
    await expect(plan.sync({ into, fetcher })).rejects.toThrow("unsafe_destination");
    expect(fetch).not.toHaveBeenCalled();
    const done: RoleResult[] = [];
    const rows = await plan.sync({ fetcher, progress: (r) => done.push(r) });
    expect(rows.map((r) => r.state)).toEqual(["all_locators_failed", "verified"]);
    expect(done.sort((a, b) => a.role.localeCompare(b.role))).toEqual(rows);
    expect(fetch).toHaveBeenCalledTimes(2);
  } finally {
    await fs.rm(root, { recursive: true });
  }
});
