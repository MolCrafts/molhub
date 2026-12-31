import {
  link,
  lstat,
  mkdir,
  open,
  readFile,
  readlink,
  rename,
  symlink,
  unlink,
  writeFile,
} from "node:fs/promises";
import { join } from "node:path";
import { SnapshotError } from "./errors.js";
import { Registry } from "./registry.js";
import { JSON_LIMIT, SnapshotHTTP } from "./snapshot-http.js";

export interface Metadata {
  schema: string;
  revision: string;
  url: string;
  fetched_at: string;
  etag: string | null;
  alias: string | null;
  alias_etag: string | null;
  alias_modified: string | null;
}

export interface Snapshot {
  registry: Registry;
  metadata: Metadata;
}

/** Only active and committed links confer eligibility. Never scan staging directories. */
export class SnapshotStore {
  constructor(
    private readonly root: string,
    private readonly replace = rename,
  ) {}

  static parse(bytes: Uint8Array, official = false) {
    if (bytes.byteLength > JSON_LIMIT) throw new SnapshotError("registry_too_large");
    try {
      const document = JSON.parse(
        new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes),
      );
      const registry = new Registry(document);
      if (official && !registry.entries.length) throw new SnapshotError("empty_registry");
      return registry;
    } catch (error) {
      if (error instanceof SnapshotError) throw error;
      throw new SnapshotError("invalid_registry");
    }
  }

  static async bytes(path: string) {
    const handle = await open(path, "r");
    try {
      const stat = await handle.stat();
      if (stat.size > JSON_LIMIT) throw new SnapshotError("registry_too_large");
      const result = Buffer.alloc(stat.size + 1);
      let offset = 0;
      while (offset < result.length) {
        const { bytesRead } = await handle.read(result, offset, result.length - offset);
        if (!bytesRead) break;
        offset += bytesRead;
      }
      if (offset !== stat.size) throw new SnapshotError("registry_truncated");
      return result.subarray(0, offset);
    } finally {
      await handle.close();
    }
  }

  private async pointer(name: string) {
    try {
      const target = await readlink(join(this.root, name));
      if (!/^g-[0-9a-f]{40}-[0-9a-f]{32}$/.test(target))
        throw new SnapshotError("registry_store_error", "Invalid generation pointer");
      return target;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return null;
      throw error;
    }
  }

  private async read(generation: string): Promise<Snapshot> {
    const directory = join(this.root, generation);
    const revision = generation.slice(2, 42);
    const retained = join(this.root, "snapshots", `${revision}.json`);
    const file = join(directory, "current.json");
    const original = await lstat(retained);
    const current = await lstat(file);
    if (
      !(await lstat(directory)).isDirectory() ||
      !current.isFile() ||
      !original.isFile() ||
      current.dev !== original.dev ||
      current.ino !== original.ino
    )
      throw new SnapshotError("registry_store_error", "Invalid retained snapshot");
    const metadata: Metadata = JSON.parse(await readFile(join(directory, "metadata.json"), "utf8"));
    if (
      ![metadata.revision, metadata.url, metadata.fetched_at, metadata.schema].every(
        (field) => typeof field === "string",
      ) ||
      ![metadata.etag, metadata.alias, metadata.alias_etag, metadata.alias_modified].every(
        (field) => field === null || typeof field === "string",
      )
    )
      throw new SnapshotError("registry_store_error", "Invalid metadata");
    if (
      metadata.revision !== revision ||
      (await readFile(join(directory, "SOURCE_REVISION"), "utf8")) !== `${revision}\n`
    )
      throw new SnapshotError("revision_mismatch");
    const registry = SnapshotStore.parse(await SnapshotStore.bytes(file), true);
    return { registry, metadata };
  }

  async current() {
    try {
      const target = await this.pointer("active");
      return target ? await this.read(target) : null;
    } catch (error) {
      if (error instanceof SnapshotError) throw error;
      throw new SnapshotError("registry_store_error");
    }
  }

  private async remember(generation: string) {
    try {
      await symlink(generation, join(this.root, `committed-${generation.slice(2, 42)}`));
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
      const revision = generation.slice(2, 42);
      if ((await this.pointer(`committed-${revision}`))?.slice(2, 42) !== revision)
        throw new SnapshotError("registry_store_error", "Invalid history pointer");
    }
  }

  private async activate(generation: string) {
    for (const filename of ["current.json", "metadata.json", "SOURCE_REVISION"]) {
      const path = join(this.root, filename);
      const alias = `active/${filename}`;
      try {
        await symlink(alias, path);
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== "EEXIST" || (await readlink(path)) !== alias)
          throw error;
      }
    }
    const previous = await this.pointer("active");
    if (previous) await this.remember(previous);
    const pending = join(this.root, `pending-${crypto.randomUUID()}`);
    await symlink(generation, pending);
    await this.replace(pending, join(this.root, "active"));
    // After a crash active itself is evidence for the next writer.
    await this.remember(generation);
  }

  async publish(raw: Uint8Array, metadata: Metadata): Promise<Snapshot> {
    const revision = SnapshotHTTP.revision(metadata.revision);
    const registry = SnapshotStore.parse(raw, true);
    try {
      const retained = join(this.root, "snapshots", `${revision}.json`);
      await mkdir(join(this.root, "snapshots"), { recursive: true });
      const generation = `g-${revision}-${crypto.randomUUID().replaceAll("-", "")}`;
      const directory = join(this.root, generation);
      await mkdir(directory);
      const staged = join(directory, "current.json");
      const options = { flag: "wx", flush: true };
      await writeFile(staged, raw, options);
      await writeFile(join(directory, "metadata.json"), JSON.stringify(metadata), options);
      await writeFile(join(directory, "SOURCE_REVISION"), `${revision}\n`, options);
      try {
        await link(staged, retained);
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
        if (!(await lstat(retained)).isFile()) throw new SnapshotError("registry_store_error");
        if (!(await SnapshotStore.bytes(retained)).equals(raw))
          throw new SnapshotError("revision_mismatch", "Conflicting immutable bytes");
        await unlink(staged);
        await link(retained, staged);
      }
      await this.activate(generation);
      return { registry, metadata };
    } catch (error) {
      if (error instanceof SnapshotError) throw error;
      throw new SnapshotError("registry_store_error", "POSIX links and atomic rename required");
    }
  }

  async rollback(revision: string) {
    SnapshotHTTP.revision(revision);
    try {
      const target =
        (await this.pointer(`committed-${revision}`)) ?? (await this.pointer("active"));
      if (!target || target.slice(2, 42) !== revision)
        throw new SnapshotError("revision_not_found");
      const snapshot = await this.read(target);
      await this.activate(target);
      return snapshot;
    } catch (error) {
      if (error instanceof SnapshotError) throw error;
      throw new SnapshotError("registry_store_error");
    }
  }
}
