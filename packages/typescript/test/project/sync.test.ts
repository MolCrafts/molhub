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

it("reuses verified roles without calling the fetcher when staging is blocked", async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "blocked-"));
  const store = { root, pathFor: (key: string) => path.join(root, "files", key) } as FileStore;
  const selected_roles = ["a", "b", "c"];
  const row = {
    coordinate: "dataset:org/demo@1",
    selected_roles,
    manifest: {
      artifacts: selected_roles.map((role) => ({ role, size: 4, locators: ["dummy://file"] })),
    },
  };
  const plan = new SyncPlan({ document: { artifacts: [row] } } as unknown as ParsedLock, store);
  const fetch = rstest.fn();
  const fetcher = { store, fetch } as unknown as Fetcher;
  const staging = path.join(root, "tmp");
  const into = path.join(root, "out");
  try {
    await fs.writeFile(staging, "stale");
    const folder = store.pathFor("dataset/org/demo@1");
    await fs.mkdir(folder, { recursive: true });
    await fs.writeFile(path.join(folder, "a"), "warm");
    await fs.writeFile(path.join(folder, "b"), "short");
    const done: RoleResult[] = [];
    const rows = await plan.sync({ fetcher, into, progress: (result) => done.push(result) });
    expect(rows.map((r) => r.state)).toEqual(["verified", "project_io_error", "project_io_error"]);
    expect(done.sort((a, b) => a.role.localeCompare(b.role))).toEqual(rows);
    expect(fetch).not.toHaveBeenCalled();
    const copies = path.join(into, "dataset/org/demo@1");
    expect(await fs.readdir(copies)).toEqual(["a"]);
    expect(await fs.readFile(path.join(copies, "a"), "utf8")).toBe("warm");
    expect(await fs.readFile(staging, "utf8")).toBe("stale");
    const offline = await plan.verify();
    expect(offline.map((r) => r.state)).toEqual(["verified", "size_mismatch", "missing"]);
    expect(await plan.sync({ offline: true })).toEqual(offline);
  } finally {
    await fs.rm(root, { recursive: true });
  }
});
