import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { expect, it, rstest } from "@rstest/core";
import { Fetcher } from "../src/fetcher.js";
import type { FileStore } from "../src/file-store.js";

it("refuses same-size corrupt and short warm hits without resolving offline", async () => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "warm-"));
  const file = path.join(root, "role");
  const store = { root, pathFor: (_key: string) => file } as FileStore;
  const fetch = rstest.fn();
  const fetcher = new Fetcher({ store, fetch, offline: true });
  try {
    for (const body of ["bad", "x"]) {
      await fs.writeFile(file, body);
      await expect(
        fetcher.fetch(["http://localhost/x"], "role", "md5:900150983cd24fb0d6963f7d28e17f72", 3),
      ).rejects.toMatchObject({ code: "offline_artifact" });
      expect(await fs.readFile(file, "utf8")).toBe(body);
    }
    expect(fetch).not.toHaveBeenCalled();
  } finally {
    await fs.rm(root, { recursive: true });
  }
});
