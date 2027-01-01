// Exercise public Node selection and publication using only a local catalog and injected fetch.
import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { FileStore, Molhub, ProjectLocker } from "@molcrafts/molhub/node";

const root = await mkdtemp(join(tmpdir(), "lock-selection-"));
try {
  const store = new FileStore(root);
  const locker = new ProjectLocker(root);
  const pin = "dataset:molcrafts/qm9@v2";
  await writeFile(locker.intent.path, `schema_version=1\n[[artifacts]]\ncoordinate="${pin}"\n`);
  const bundled = new Molhub({ store, offline: true }).snapshots;
  const entry = (await bundled.selected).registry.resolve(pin);
  const registry = { entries: [entry] };
  const raw = JSON.stringify(registry);
  const origin = "https://fixture.test";
  const a = "a".repeat(40);
  const b = "b".repeat(40);

  async function checkSelection(snapshots, revision) {
    for (const view of [await snapshots.local, await snapshots.selected]) {
      assert.equal(Reflect.set(view, "metadata", { revision: b }), false);
      assert.equal(Reflect.set(view, "registry", {}), false);
      if (view.metadata) assert.equal(Reflect.set(view.metadata, "revision", b), false);
      const copy = view.registry.evidence(pin);
      copy.title = "mutated";
      assert.deepEqual(view.registry.evidence(pin), entry);
    }
    const lock = await locker.lock(snapshots, { refresh: true });
    assert.equal(lock.document.registry.source_revision, revision);
    assert.equal(lock.document.artifacts[0].manifest.title, entry.title);
  }

  await checkSelection(bundled, null);
  await checkSelection(new Molhub({ store, registry }).snapshots, null);
  const local = join(root, "catalog.json");
  await writeFile(local, raw);
  await checkSelection(new Molhub({ store, registry: local }).snapshots, null);

  let reject;
  let calls = 0;
  const pending = new Promise((_, fail) => {
    reject = fail;
  });
  const remote = new Molhub({
    store,
    registry: origin,
    fetch: async () => (++calls === 1 ? pending : new Response(raw)),
  }).snapshots;
  assert.equal(remote.local, undefined);
  assert.equal(calls, 0);
  const loading = remote.selected;
  assert.equal(calls, 1);
  assert.equal(remote.local, undefined);
  const report = await locker.status(remote, store);
  assert.equal(report.registry_available, false);
  assert.equal(report.revision_changed, null);
  assert.deepEqual(report.missing, []);
  assert.deepEqual(report.unresolved, [pin]);
  assert.equal(calls, 1);
  reject(new Error("no connectivity"));
  await assert.rejects(loading, /registry_http_error/);
  assert.equal((await locker.status(remote, store)).registry_available, false);
  await remote.selected;
  assert.equal((await locker.status(remote, store)).registry_available, true);
  await checkSelection(remote, null);
  assert.equal(calls, 2);

  let resume;
  const delayed = new Promise((resolve) => {
    resume = resolve;
  });
  const cached = new Molhub({
    store,
    origin,
    fetch: async (url) => {
      const revision = String(url).split("/").at(-2);
      if (revision === b) await delayed;
      return new Response(String(url).endsWith("json") ? raw : revision);
    },
  }).snapshots;
  await cached.update(a);
  await checkSelection(cached, a);
  await checkSelection(new Molhub({ store, offline: true }).snapshots, a);
  const older = cached.update(b);
  await cached.rollback(a);
  resume();
  await older;
  await checkSelection(cached, a);
  await checkSelection(new Molhub({ store, offline: true }).snapshots, a);
  console.log("Node snapshot isolation, offline status, retry and rollback passed");
} finally {
  await rm(root, { recursive: true, force: true });
}
