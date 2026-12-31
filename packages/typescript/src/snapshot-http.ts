import { SnapshotError } from "./errors.js";
import { BoundedJsonReader } from "./json-response.js";

export const JSON_LIMIT = 32 * 1024 * 1024;

export interface Resource {
  body: Uint8Array | null;
  etag: string | null;
  modified: string | null;
}

/** Bounded GETs with validators scoped to a single URL. */
export class SnapshotHTTP {
  constructor(
    private readonly fetcher: typeof fetch = globalThis.fetch,
    private readonly offline = false,
  ) {}

  static revision(value: string) {
    if (!/^[a-f0-9]{40}$/.test(value)) throw new SnapshotError("invalid_revision");
    return value;
  }

  static commit(resource: Resource) {
    return SnapshotHTTP.revision(
      new TextDecoder("utf-8", { ignoreBOM: true })
        .decode(resource.body ?? undefined)
        .replace(/\r?\n$/, ""),
    );
  }

  async read(
    url: string,
    limit = JSON_LIMIT,
    etag: string | null = null,
    modified: string | null = null,
  ): Promise<Resource> {
    if (this.offline || process.env.MOLHUB_OFFLINE === "1")
      throw new SnapshotError("offline_registry");
    const signal = AbortSignal.timeout(30000);
    let reading = false;
    try {
      const initial = new URL(url);
      if (
        initial.protocol !== "https:" &&
        !(
          initial.protocol === "http:" &&
          ["localhost", "127.0.0.1", "[::1]"].includes(initial.hostname)
        )
      )
        throw new SnapshotError("registry_http_error", "Expected HTTPS or loopback HTTP");
      let target = initial;
      for (let i = 0; i < 4; i++) {
        if (target.origin !== initial.origin || target.username || target.password)
          throw new SnapshotError("registry_http_error", "Unsafe redirect");
        const headers = new Headers({ "Accept-Encoding": "identity" });
        if (i === 0) {
          if (etag) headers.set("If-None-Match", etag);
          else if (modified) headers.set("If-Modified-Since", modified);
        }
        const response = await this.fetcher(target.href, { headers, signal, redirect: "manual" });
        if (response.status !== 200) {
          await response.body?.cancel();
          if (i === 0 && response.status === 304 && (etag || modified))
            return { body: null, etag, modified };
          const location = response.headers.get("location");
          if ([301, 302, 303, 307, 308].includes(response.status) && location) {
            target = new URL(location, target);
            continue;
          }
          throw new SnapshotError("registry_http_error", `HTTP ${response.status}`);
        }
        reading = true;
        const body = await new BoundedJsonReader(limit).bytes(response);
        return {
          body,
          etag: i === 0 ? response.headers.get("etag") : null,
          modified: i === 0 ? response.headers.get("last-modified") : null,
        };
      }
      throw new SnapshotError("registry_http_error", "Too many redirects");
    } catch (error) {
      if (error instanceof SnapshotError) throw error;
      if (signal.aborted || (error instanceof Error && error.name === "TimeoutError"))
        throw new SnapshotError("registry_timeout");
      throw new SnapshotError(reading ? "registry_truncated" : "registry_http_error");
    }
  }
}
