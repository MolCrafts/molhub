import {
  link,
  lstat,
  mkdir,
  open,
  readFile,
  readdir,
  readlink,
  rename,
  symlink,
  unlink,
  writeFile,
} from "node:fs/promises";
import { join } from "node:path";
import { InvalidManifest, SnapshotError } from "./errors.js";
import { DuplicateRole } from "./manifest.js";
import { RegistryJson } from "./registry-json.js";
import { Registry } from "./registry.js";
import { JSON_LIMIT, type Resource, SnapshotHTTP } from "./snapshot-http.js";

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
  generation: string;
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
      const document = RegistryJson.parse(bytes);
      const registry = new Registry(document);
      if (official && !registry.entries.length) throw new SnapshotError("empty_registry");
      return registry;
    } catch (error) {
      if (error instanceof SnapshotError) throw error;
      if (error instanceof DuplicateRole) throw new SnapshotError(error.code);
      if (error instanceof InvalidManifest)
        throw new SnapshotError(error.code ?? "invalid_registry", error.message);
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
    return { registry, metadata, generation };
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

  /** Only refresh alias metadata on the captured generation. */
  async revalidate(current: Snapshot, alias: string, reply: Resource): Promise<Snapshot> {
    const old = current.metadata;
    if (
      old.alias === alias &&
      old.alias_etag === reply.etag &&
      old.alias_modified === reply.modified
    )
      return current;
    const metadata = { ...old, alias, alias_etag: reply.etag, alias_modified: reply.modified };
    const directory = join(this.root, current.generation);
    const temp = join(directory, crypto.randomUUID());
    try {
      await writeFile(temp, JSON.stringify(metadata), { flag: "wx", flush: true });
      await this.replace(temp, join(directory, "metadata.json"));
      return { ...current, metadata };
    } catch {
      throw new SnapshotError("registry_store_error");
    }
  }

  private async history(revision: string) {
    const directory = join(this.root, `committed-${revision}`);
    let entries: string[];
    try {
      if (!(await lstat(directory)).isDirectory())
        throw new SnapshotError("registry_store_error", "Invalid history directory");
      entries = await readdir(directory);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return [];
      throw error;
    }
    const committed: string[] = [];
    for (const generation of entries.sort()) {
      if (
        !/^g-[0-9a-f]{40}-[0-9a-f]{32}$/.test(generation) ||
        generation.slice(2, 42) !== revision ||
        (await readlink(join(directory, generation))) !== `../${generation}`
      )
        throw new SnapshotError("registry_store_error", "Invalid history link");
      // Index only after pending exists. Its removal and the active switch
      // are the same rename, even when multiple writers race.
      try {
        await lstat(join(this.root, generation, "pending"));
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
        committed.push(generation);
      }
    }
    return committed;
  }

  private async activate(generation: string, fresh = false) {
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
    const pending = fresh
      ? join(this.root, generation, "pending")
      : join(this.root, `pending-${crypto.randomUUID()}`);
    await symlink(generation, pending);
    if (fresh) {
      const history = join(this.root, `committed-${generation.slice(2, 42)}`);
      await mkdir(history, { recursive: true });
      if (!(await lstat(history)).isDirectory())
        throw new SnapshotError("registry_store_error", "Invalid history directory");
      await symlink(`../${generation}`, join(history, generation));
    }
    await this.replace(pending, join(this.root, "active"));
  }

  async publish(raw: Uint8Array, metadata: Metadata): Promise<Snapshot> {
    const revision = SnapshotHTTP.revision(metadata.revision);
    const registry = SnapshotStore.parse(raw, true);
    try {
      const retained = join(this.root, "snapshots", `${revision}.json`);
      await mkdir(join(this.root, "snapshots"), { recursive: true });
      const committed = await this.history(revision);
      if (committed.length && metadata.alias === null) {
        if (!(await SnapshotStore.bytes(retained)).equals(raw))
          throw new SnapshotError("revision_mismatch", "Conflicting immutable bytes");
        for (const generation of committed) {
          const previous = await this.read(generation);
          if (previous.metadata.url === metadata.url && previous.metadata.etag === metadata.etag) {
            await this.activate(generation);
            return previous;
          }
        }
      }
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
      await this.activate(generation, true);
      return { registry, metadata, generation };
    } catch (error) {
      if (error instanceof SnapshotError) throw error;
      throw new SnapshotError("registry_store_error", "POSIX links and atomic rename required");
    }
  }

  async rollback(revision: string) {
    SnapshotHTTP.revision(revision);
    try {
      const [target] = await this.history(revision);
      if (!target) throw new SnapshotError("revision_not_found");
      const snapshot = await this.read(target);
      await this.activate(target);
      return snapshot;
    } catch (error) {
      if (error instanceof SnapshotError) throw error;
      throw new SnapshotError("registry_store_error");
    }
  }
}
