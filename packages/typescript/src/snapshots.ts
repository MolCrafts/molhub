import { homedir } from "node:os";
import { SnapshotError } from "./errors.js";
import { BUNDLE } from "./generated-bundle.js";
import { REGISTRY_SCHEMA } from "./generated-registry-schema.js";
import { Registry } from "./registry.js";
import { type Resource, SnapshotHTTP } from "./snapshot-http.js";
import { type Metadata, type Snapshot, SnapshotStore } from "./snapshot-store.js";
import type { MolhubRegistry } from "./types.js";

interface Selection {
  readonly registry: Registry;
  readonly metadata: Readonly<Metadata> | null;
}

/** Keep one consistent selection until this client updates or rolls back. */
export class Snapshots {
  private readonly input: MolhubRegistry | string | undefined;
  private readonly remote: boolean;
  private readonly base: string;
  private selection: Selection | undefined;
  private pending: Promise<Selection> | undefined;
  private publication = Promise.resolve();
  private nextSwitch = 0;
  private committedSwitch = 0;

  constructor(
    private readonly store: SnapshotStore,
    private readonly http: SnapshotHTTP,
    input?: MolhubRegistry | string,
    origin = process.env.MOLHUB_REGISTRY_ORIGIN ?? "",
    private readonly clock = () => new Date(),
  ) {
    this.base = origin.replace(/\/+$/, "");
    this.input =
      input ??
      (process.env.MOLHUB_REGISTRY ||
        process.env.MOLHUB_REGISTRY_JSON ||
        process.env.MOLHUB_REGISTRY_URL ||
        undefined);
    this.remote = typeof this.input === "string" && this.input.includes("://");
  }

  private get origin() {
    if (!this.base) throw new SnapshotError("registry_origin_missing");
    if (/[?#]/.test(this.base))
      throw new SnapshotError("registry_http_error", "Origin requires a base URL");
    return this.base;
  }

  private async load(): Promise<Selection> {
    if (this.input === undefined) {
      return (
        (await this.store.current()) ?? {
          registry: new Registry(JSON.parse(BUNDLE)),
          metadata: null,
        }
      );
    }
    if (typeof this.input !== "string")
      return { registry: new Registry(this.input), metadata: null };
    if (this.remote) {
      const data = await this.http.read(this.input);
      return { registry: SnapshotStore.parse(data.body ?? new Uint8Array()), metadata: null };
    }
    try {
      const path = this.input.replace(/^~(?=\/|$)/, homedir());
      return { registry: SnapshotStore.parse(await SnapshotStore.bytes(path)), metadata: null };
    } catch (error) {
      if (error instanceof SnapshotError) throw error;
      throw new SnapshotError("registry_source_missing", this.input);
    }
  }

  private commit({ registry, metadata }: Selection): Selection {
    // Registry exposes detached evidence. Also protect its methods and provenance.
    Object.freeze(registry);
    this.selection = Object.freeze({
      registry,
      metadata: metadata && Object.freeze({ ...metadata }),
    });
    return this.selection;
  }

  get selected(): Promise<Selection> {
    if (this.selection) return Promise.resolve(this.selection);
    // An update or rollback can commit while the first read is in flight.
    this.pending ??= this.load()
      .then((loaded) => this.selection ?? this.commit(loaded))
      .finally(() => {
        this.pending = undefined;
      });
    return this.pending;
  }

  private async alias(meta: Metadata | null) {
    const url = `${this.origin}/v1/SOURCE_REVISION`;
    const local = meta?.alias === url ? meta : null;
    const reply = await this.http.read(url, 128, local?.alias_etag, local?.alias_modified);
    const revision = reply.body === null && local ? local.revision : SnapshotHTTP.commit(reply);
    return { revision, reply };
  }

  /** Capture local evidence and provenance together without starting a remote read. */
  get local() {
    if (this.remote && !this.selection) return undefined;
    return this.selected;
  }

  /** Ordinary status never loads a remote input. Only check reads the alias. */
  async status({ check = false } = {}) {
    const selected = await this.local;
    const meta = selected?.metadata ?? null;
    const current = check ? (await this.alias(meta)).revision : null;
    return {
      source: this.input !== undefined ? "explicit" : meta ? "cached" : "bundled",
      revision: meta?.revision ?? null,
      entry_count: selected?.registry.size ?? null,
      schema: selected ? REGISTRY_SCHEMA.$id : null,
      fetched_at: meta?.fetched_at ?? null,
      etag: meta?.etag ?? null,
      current_revision: current,
      update_available: meta && check ? meta.revision !== current : null,
    };
  }

  private async select(turn: number, publish: () => Promise<Snapshot>) {
    // Downloads may overlap. Serialize the active pointer and in-memory selection
    // together so a delayed download cannot reverse a newer successful rollback.
    const next = this.publication.then(async () => {
      if (turn < this.committedSwitch) return;
      const snapshot = await publish();
      if (this.input === undefined) this.commit(snapshot);
      this.committedSwitch = turn;
    });
    // Propagate errors to this caller without blocking later publications.
    this.publication = next.catch(() => undefined);
    await next;
    return this.status();
  }

  /** Pin a full revision or revalidate the official current alias. */
  async update(pin?: string) {
    const turn = ++this.nextSwitch;
    let revision = pin;
    if (revision !== undefined) SnapshotHTTP.revision(revision);
    if (this.input !== undefined) await this.status();
    let alias: Resource | undefined;
    const url = `${this.origin}/v1/SOURCE_REVISION`;
    if (revision === undefined) {
      const current = await this.store.current();
      const result = await this.alias(current?.metadata ?? null);
      revision = result.revision;
      alias = result.reply;
      if (
        current?.metadata.revision === revision &&
        current.metadata.url === `${this.origin}/snapshots/${revision}/registry.json`
      )
        return this.select(turn, () => this.store.revalidate(current, url, result.reply));
    }
    const base = `${this.origin}/snapshots/${revision}/`;
    if (SnapshotHTTP.commit(await this.http.read(`${base}SOURCE_REVISION`, 128)) !== revision)
      throw new SnapshotError("revision_mismatch");
    const json = `${base}registry.json`;
    const data = await this.http.read(json);
    const metadata: Metadata = {
      revision,
      schema: REGISTRY_SCHEMA.$id,
      url: json,
      fetched_at: this.clock().toISOString(),
      etag: data.etag,
      alias: alias ? url : null,
      alias_etag: alias?.etag ?? null,
      alias_modified: alias?.modified ?? null,
    };
    return this.select(turn, () => this.store.publish(data.body ?? new Uint8Array(), metadata));
  }

  /** Restore a previously committed local generation without a request. */
  async rollback(revision: string) {
    const turn = ++this.nextSwitch;
    if (this.input !== undefined) await this.status();
    return this.select(turn, () => this.store.rollback(revision));
  }
}
