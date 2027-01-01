import { describe, expect, it } from "@rstest/core";

import { Molhub, ProjectLock } from "../src/browser.js";
import { REGISTRY } from "./fixtures.js";

describe("browser Molhub", () => {
  it("resolves and searches without exposing a byte fetcher", async () => {
    const hub = new Molhub({ registry: REGISTRY });
    expect((await hub.resolve("example@v1")).title).toBe("Example molecular dataset");
    expect(await hub.search({ query: "forces" })).toHaveLength(1);
    expect("fetch" in hub).toBe(false);
  });

  it("rejects a malformed registry snapshot", async () => {
    const hub = new Molhub({ registry: { entries: [{}] } as never });
    await expect(hub.search()).rejects.toThrow("registry.schema.yaml");
  });
});

it("rejects duplicate snapshot keys from HTTP", async () => {
  const hub = new Molhub({
    registry: "https://example.test/registry.json",
    fetch: async () => new Response('{"entries":[],"entries":[]}'),
  });
  await expect(hub.search()).rejects.toThrow(/Duplicate registry JSON key/);
});

it("exposes only lock parsing and inspection", () => {
  const lock = ProjectLock.parse(
    '{"artifacts":[],"registry":{"schema":"https://molcrafts.org/schema/molhub/registry/1","source_revision":null},"schema_version":1}',
  );
  expect(lock.document.artifacts).toEqual([]);
  expect("resolve" in ProjectLock).toBe(false);
  expect("project" in ProjectLock).toBe(false);
  expect("replaces" in lock).toBe(false);
});
