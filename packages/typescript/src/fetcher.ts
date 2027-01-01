import { createHash } from "node:crypto";
import { createReadStream } from "node:fs";
import { open, stat } from "node:fs/promises";

import { Digest } from "./digest.js";
import {
  AllLocatorsFailed,
  BadStatus,
  DigestMismatch,
  InvalidDigest,
  SnapshotError,
} from "./errors.js";
import { FileStore } from "./file-store.js";
import { Locator } from "./locator.js";
import { type RemoteFile, requireSize, Sources } from "./source.js";

export interface FetcherOptions {
  readonly offline?: boolean;
  readonly sources?: Sources;
  readonly store?: FileStore;
  readonly fetch?: typeof globalThis.fetch;
}

export class Fetcher {
  readonly offline: boolean;
  readonly sources: Sources;
  readonly store: FileStore;
  readonly #fetch: typeof globalThis.fetch;

  constructor(options: FetcherOptions = {}) {
    this.offline = options.offline === true || process.env.MOLHUB_OFFLINE === "1";
    this.sources = options.sources ?? Sources.defaults();
    this.store = options.store ?? new FileStore();
    this.#fetch = options.fetch ?? globalThis.fetch;
  }

  /** Downloads must be nonempty and match all published byte counts and the supplied digest. */
  async fetch(
    locators: readonly string[],
    key: string,
    expectedDigest?: string | null,
    expectedSize?: number | null,
  ): Promise<string> {
    if (expectedSize != null) requireSize(expectedSize);
    if (expectedDigest != null && typeof expectedDigest !== "string")
      throw new InvalidDigest("Expected an algorithm:hex string.");
    const expected = expectedDigest == null ? undefined : Digest.parse(expectedDigest);
    const path = this.store.pathFor(key);
    if ((await Fetcher.verify(path, expected, expectedSize)) === "verified") return path;
    if (this.offline || process.env.MOLHUB_OFFLINE === "1")
      throw new SnapshotError("offline_artifact", key);
    const reasons: Array<readonly [string, Error]> = [];

    for (const text of locators) {
      try {
        // Trim only for resolution. Failure reports retain the original spelling.
        const locator = Locator.parse(text.trim());
        const remotes = await this.sources.for(locator).resolve(locator);
        const remote = remotes[0];
        if (!remote) throw new Error(`${locator} resolved to no files.`);
        if (remote.size !== undefined) requireSize(remote.size);
        return await this.transfer(remote, key, expected, expectedSize);
      } catch (error) {
        reasons.push([text, error instanceof Error ? error : new Error(String(error))]);
      }
    }
    throw new AllLocatorsFailed(reasons);
  }

  /** Stream only when a digest was published. A size alone is valid evidence. */
  static async verify(path: string, digest?: Digest, size?: number | null) {
    try {
      const info = await stat(path);
      if (!info.isFile()) throw new Error("Expected a regular file");
      if (!info.size || (size != null && info.size !== size)) return "size_mismatch";
      if (digest) {
        const hash = createHash(digest.algorithm);
        for await (const chunk of createReadStream(path)) hash.update(chunk);
        if (hash.digest("hex") !== digest.hex) return "digest_mismatch";
      }
      return "verified";
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return "missing";
      throw error;
    }
  }

  private async transfer(
    remote: RemoteFile,
    key: string,
    expected?: Digest,
    expectedSize?: number | null,
  ): Promise<string> {
    const { url } = remote;
    const partial = this.store.tempPath(key);
    await this.store.ensureTempParent(partial);
    const hash = expected ? createHash(expected.algorithm) : undefined;
    const handle = await open(partial, "wx");
    try {
      const response = await this.#fetch(url, { headers: { "user-agent": "molhub-js/0.1" } });
      if (response.status !== 200)
        throw new BadStatus(`${url} returned HTTP ${response.status}, expected 200.`);
      if (!response.body) throw new Error(`${url} returned no response body.`);
      const reader = response.body.getReader();
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        let offset = 0;
        while (offset < value.byteLength) {
          const { bytesWritten } = await handle.write(value.subarray(offset));
          if (bytesWritten === 0) throw new Error(`${url}: filesystem write made no progress.`);
          offset += bytesWritten;
        }
        hash?.update(value);
      }
      const { size: received } = await handle.stat();
      if (received === 0) throw new Error("Empty download.");
      for (const declared of [expectedSize, remote.size]) {
        if (declared != null && received !== declared)
          throw new Error(`Received ${received} bytes, expected ${declared}.`);
      }
      await handle.sync();
      if (expected && hash) {
        const actual = new Digest(expected.algorithm, hash.digest("hex"));
        if (!actual.matches(expected)) {
          throw new DigestMismatch(`${url} returned ${actual}, expected ${expected}.`);
        }
      }
      await handle.close();
      return await this.store.put(partial, key);
    } catch (error) {
      await handle.close().catch(() => undefined);
      throw error;
    } finally {
      await this.store.discard(partial);
    }
  }
}
