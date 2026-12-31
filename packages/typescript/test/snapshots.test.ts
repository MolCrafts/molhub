import { mkdtemp, rename, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { FileStore, Molhub } from "../src/node.js";
import { SnapshotHTTP } from "../src/snapshot-http.js";
import { SnapshotStore } from "../src/snapshot-store.js";
import { REGISTRY } from "./fixtures.js";

let home: string;
beforeEach(async () => {
  home = await mkdtemp(join(tmpdir(), "snapshot-"));
});
afterEach(async () => {
  await rm(home, { recursive: true, force: true });
  rs.unstubAllEnvs();
});

const raw = Buffer.from(JSON.stringify(REGISTRY));
const a = {
  schema: "https://molcrafts.org/schema/molhub/registry/1",
  revision: "a".repeat(40),
  url: "https://fixture.test/a",
  etag: null,
  fetched_at: "2026-01-01",
  alias: null,
  alias_etag: null,
  alias_modified: null,
};
const b = { ...a, revision: "b".repeat(40) };

it.each([true, false])("tests interruption after rename=%s", async (after) => {
  const store = new SnapshotStore(home);
  await store.publish(raw, a);
  const interrupted = new SnapshotStore(home, async (src, dst) => {
    if (after) await rename(src, dst);
    throw new Error("crash");
  });
  await expect(interrupted.publish(raw, b)).rejects.toThrow("registry_store_error");
  expect((await store.current())?.metadata).toEqual(after ? b : a);
  if (!after) await expect(store.rollback(b.revision)).rejects.toThrow("revision_not_found");
  else {
    await store.rollback(a.revision);
    expect((await store.rollback(b.revision)).metadata).toEqual(b);
  }
});

it("retains concurrent first publications and rejects conflicts", async () => {
  const store = new SnapshotStore(home);
  await Promise.all([a, b, a].map((meta) => store.publish(raw, meta)));
  expect([a, b]).toContainEqual((await store.current())?.metadata);
  await store.rollback(b.revision);
  await expect(store.publish(Buffer.concat([raw, Buffer.from(" ")]), a)).rejects.toThrow(
    "revision_mismatch",
  );
  expect((await store.current())?.metadata).toEqual(b);
  await writeFile(join(home, "current.json"), "broken");
  expect((await store.rollback(a.revision)).metadata).toEqual(a);
});

it("selects explicit and environment inputs before lazy URLs", async () => {
  const path = join(home, "local.json");
  await writeFile(path, raw);
  rs.stubEnv("MOLHUB_REGISTRY", path);
  rs.stubEnv("MOLHUB_REGISTRY_JSON", join(home, "missing.json"));
  rs.stubEnv("MOLHUB_REGISTRY_URL", "https://fixture.test/registry");
  expect(await new Molhub().search()).toHaveLength(1);
  expect(await new Molhub({ registry: { entries: [] } }).search()).toEqual([]);
  rs.stubEnv("MOLHUB_REGISTRY", "");
  await expect(new Molhub().search()).rejects.toThrow("registry_source_missing");
  rs.stubEnv("MOLHUB_REGISTRY_JSON", "");
  const fetch = rs.fn(async () => new Response(raw));
  const hub = new Molhub({ fetch });
  expect((await hub.snapshots.status()).entry_count).toBeNull();
  expect(fetch).not.toHaveBeenCalled();
  expect(await hub.search()).toHaveLength(1);
  expect(fetch).toHaveBeenCalledTimes(1);
  rs.stubEnv("MOLHUB_OFFLINE", "1");
  await expect(new Molhub({ fetch }).search()).rejects.toThrow("offline_registry");
  await expect(
    new Molhub({ registry: REGISTRY, store: new FileStore(home), fetch }).fetch("example@v1"),
  ).rejects.toThrow("offline_artifact");
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("bounds declared and streamed responses, rejects redirects and timeouts", async () => {
  const read = (response: Response) =>
    new SnapshotHTTP(async () => response).read("https://fixture.test", 128);
  await expect(read(new Response("x", { headers: { "content-length": "129" } }))).rejects.toThrow(
    "registry_too_large",
  );
  await expect(read(new Response("x".repeat(129)))).rejects.toThrow("registry_too_large");
  await expect(read(new Response("x", { headers: { "content-length": "2" } }))).rejects.toThrow(
    "registry_truncated",
  );
  await expect(read(Response.redirect("https://elsewhere.test"))).rejects.toThrow(
    "Unsafe redirect",
  );
  await expect(
    new SnapshotHTTP(async () => {
      throw new DOMException("", "TimeoutError");
    }).read("https://fixture.test"),
  ).rejects.toThrow("registry_timeout");
});

it("pins directly at the SDK origin without forwarding alias validators", async () => {
  rs.stubEnv("MOLHUB_REGISTRY_ORIGIN", "https://other.test");
  const calls: string[] = [];
  const hub = new Molhub({
    store: new FileStore(home),
    origin: "https://fixture.test",
    fetch: async (url, init) => {
      expect(new Headers(init?.headers).get("If-None-Match")).toBeNull();
      calls.push(String(url));
      return new Response(b.revision);
    },
  });
  await expect(hub.snapshots.update("../bad")).rejects.toThrow("invalid_revision");
  await expect(hub.snapshots.update(a.revision)).rejects.toThrow("revision_mismatch");
  expect(calls).toEqual([`https://fixture.test/snapshots/${a.revision}/SOURCE_REVISION`]);
});

it("drops validators on redirect and refuses a subsequent 304", async () => {
  const validators: (string | null)[] = [];
  const transport = new SnapshotHTTP(async (_, init) => {
    validators.push(new Headers(init?.headers).get("If-None-Match"));
    return validators.length === 1
      ? Response.redirect("https://fixture.test/second")
      : new Response(null, { status: 304 });
  });
  await expect(transport.read("https://fixture.test/", 128, '"old"')).rejects.toThrow(
    "registry_http_error",
  );
  expect(validators).toEqual(['"old"', null]);
});

it("does not keep failed URL lookups as selected snapshots", async () => {
  let calls = 0;
  const hub = new Molhub({
    registry: "https://fixture.test/catalog",
    fetch: async () => (++calls === 1 ? new Response(null, { status: 503 }) : new Response(raw)),
  });
  await expect(hub.search()).rejects.toThrow("registry_http_error");
  expect((await hub.snapshots.status()).entry_count).toBeNull();
  expect(calls).toBe(1);
  expect(await hub.search()).toHaveLength(1);
  expect(calls).toBe(2);
});
