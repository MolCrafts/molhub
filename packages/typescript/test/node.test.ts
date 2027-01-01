import type { FileHandle } from "node:fs/promises";
import { mkdir, mkdtemp, open, readdir, readFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it, rs } from "@rstest/core";

import {
  Fetcher,
  FileStore,
  InvalidDigest,
  InvalidManifest,
  Molhub,
  Registry,
} from "../src/node.js";
import { REGISTRY } from "./fixtures.js";

const temporaryDirectories: string[] = [];

afterEach(async () => {
  rs.restoreAllMocks();
  await Promise.all(
    temporaryDirectories.splice(0).map((directory) => rm(directory, { recursive: true })),
  );
});

describe("node Molhub", () => {
  it("rejects unsafe byte counts in registry snapshots", () => {
    const entry = REGISTRY.entries[0];
    const artifact = entry?.artifacts[0];
    if (!entry || !artifact) throw new Error("Missing registry fixture");
    const snapshot = (size: number) => ({
      entries: [{ ...entry, artifacts: [{ ...artifact, size }] }],
    });
    expect(new Registry(snapshot(Number.MAX_SAFE_INTEGER)).entries).toHaveLength(1);
    expect(() => new Registry(snapshot(Number.MAX_SAFE_INTEGER + 1))).toThrow(InvalidManifest);
  });

  it("rejects malformed caller evidence before fetching or reusing a file", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "molhub-js-"));
    temporaryDirectories.push(root);
    const request = rs.fn(async () => new Response("x"));
    const fetcher = new Fetcher({ store: new FileStore(root), fetch: request });
    const urls = ["https://example.test/data"];
    for (const size of [
      true,
      "1",
      1.5,
      0,
      -1,
      Number.NaN,
      Number.POSITIVE_INFINITY,
      Number.MAX_SAFE_INTEGER + 1,
    ]) {
      await expect(fetcher.fetch(urls, "data", null, size as number)).rejects.toThrow(
        "positive integer",
      );
    }
    for (const digest of ["", "md5:bad", false]) {
      await expect(fetcher.fetch(urls, "data", digest as string)).rejects.toThrow(InvalidDigest);
    }
    expect(request).not.toHaveBeenCalled();
    expect(await readdir(root)).toEqual([]);
    await fetcher.fetch(urls, "data", null, 1);
    await expect(fetcher.fetch(urls, "data", "", 1)).rejects.toThrow(InvalidDigest);
    await expect(fetcher.fetch(urls, "data", null, 0)).rejects.toThrow("positive integer");
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("streams a file into the Python-compatible cache and reuses it", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "molhub-js-"));
    temporaryDirectories.push(root);
    let calls = 0;
    const fetcher: typeof fetch = async () => {
      calls += 1;
      return new Response("data", { status: 200 });
    };
    const hub = new Molhub({ registry: REGISTRY, store: new FileStore(root), fetch: fetcher });

    const first = await hub.fetch("example@v1");
    const second = await hub.fetch("dataset:molcrafts/example@v1");

    expect(first.main).toBe(path.join(root, "files", "dataset", "molcrafts", "example@v1", "main"));
    expect(second).toEqual(first);
    expect(await readFile(first.main ?? "", "utf8")).toBe("data");
    expect(calls).toBe(1);
  });

  it("does not treat a directory as a cached file", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "molhub-js-"));
    temporaryDirectories.push(root);
    const store = new FileStore(root);
    await mkdir(store.pathFor("dataset/lab/example@v1/main"), { recursive: true });
    expect(await store.has("dataset/lab/example@v1/main")).toBe(false);
  });

  it.each([2, 0])("handles a filesystem write of %i bytes", async (limit) => {
    const root = await mkdtemp(path.join(os.tmpdir(), "molhub-js-"));
    temporaryDirectories.push(root);
    const sample = await open(path.join(root, "probe"), "w");
    const prototype: {
      write(
        this: FileHandle,
        buffer: Uint8Array,
      ): Promise<{ bytesWritten: number; buffer: Uint8Array }>;
    } = Object.getPrototypeOf(sample);
    const original = prototype.write;
    await sample.close();
    const writes = rs.spyOn(prototype, "write").mockImplementation(function (
      this: FileHandle,
      buffer: Uint8Array,
    ) {
      return original.call(this, buffer.subarray(0, limit));
    });
    const store = new FileStore(root);
    const fetcher = new Fetcher({ store, fetch: async () => new Response("payload") });
    if (limit === 0) {
      await expect(fetcher.fetch(["https://example.test/data"], "data")).rejects.toThrow(
        "no progress",
      );
      expect(await store.has("data")).toBe(false);
    } else {
      const result = await fetcher.fetch(["https://example.test/data"], "data");
      expect(await readFile(result, "utf8")).toBe("payload");
      expect(writes.mock.calls.length).toBeGreaterThan(1);
    }
    expect(await readdir(path.join(root, "tmp"))).toEqual([]);
  });

  it.each(["abc", "abcde"])("rejects a size-only mismatch for %s", async (body) => {
    const root = await mkdtemp(path.join(os.tmpdir(), "molhub-js-"));
    temporaryDirectories.push(root);
    const hub = new Molhub({
      registry: REGISTRY,
      store: new FileStore(root),
      fetch: async () => new Response(body),
    });
    await expect(hub.fetch("example@v1")).rejects.toThrow(
      `Received ${body.length} bytes, expected 4.`,
    );
    expect(await readdir(root)).toEqual(["tmp"]);
    expect(await readdir(path.join(root, "tmp"))).toEqual([]);
  });

  it("does not leave a cache file after a bad response", async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), "molhub-js-"));
    temporaryDirectories.push(root);
    const hub = new Molhub({
      registry: REGISTRY,
      store: new FileStore(root),
      fetch: async () => new Response(null, { status: 202 }),
    });
    await expect(hub.fetch("example@v1")).rejects.toThrow("returned HTTP 202");
    expect(await new FileStore(root).has("dataset/molcrafts/example@v1/main")).toBe(false);
  });
});

it("rejects escaped duplicate snapshot keys from HTTP", async () => {
  const hub = new Molhub({
    registry: "https://example.test/registry.json",
    fetch: async () => new Response('{"entries":[],"entr\\u0069es":[]}'),
  });
  await expect(hub.search()).rejects.toThrow(/Duplicate registry JSON key/);
});
