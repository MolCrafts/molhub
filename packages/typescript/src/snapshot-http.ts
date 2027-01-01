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
    private readonly timeoutMs = 30000,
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
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    const timeout = new Promise<never>((_, reject) =>
      controller.signal.addEventListener(
        "abort",
        () => reject(new SnapshotError("registry_timeout")),
        { once: true },
      ),
    );
    try {
      return await Promise.race([
        this.receive(url, limit, etag, modified, controller.signal),
        timeout,
      ]);
    } finally {
      clearTimeout(timer);
    }
  }

  private async receive(
    url: string,
    limit: number,
    etag: string | null,
    modified: string | null,
    signal: AbortSignal,
  ): Promise<Resource> {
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
      let retried = false;
      let i = 0;
      while (i < 4) {
        signal.throwIfAborted();
        if (target.origin !== initial.origin || target.username || target.password)
          throw new SnapshotError("registry_http_error", "Unsafe redirect");
        const headers = new Headers({ "Accept-Encoding": "identity" });
        if (i === 0) {
          if (etag) headers.set("If-None-Match", etag);
          else if (modified) headers.set("If-Modified-Since", modified);
        }
        let response: Response;
        try {
          response = await this.fetcher(target.href, { headers, signal, redirect: "manual" });
        } catch (error) {
          if (
            retried ||
            signal.aborted ||
            !(
              error instanceof TypeError ||
              (error instanceof Error && error.name === "TimeoutError")
            )
          )
            throw error;
          retried = true;
          continue;
        }
        if (response.status !== 200) {
          await response.body?.cancel();
          if (!retried && [408, 429, 500, 502, 503, 504].includes(response.status)) {
            retried = true;
            continue;
          }
          if (i === 0 && response.status === 304 && (etag || modified))
            return {
              body: null,
              etag: response.headers.get("etag") ?? etag,
              modified: response.headers.get("last-modified") ?? modified,
            };
          const location = response.headers.get("location");
          if ([301, 302, 303, 307, 308].includes(response.status) && location) {
            i++;
            target = new URL(location, target);
            continue;
          }
          throw new SnapshotError("registry_http_error", `HTTP ${response.status}`);
        }
        if (
          (response.headers.get("content-encoding") ?? "identity").trim().toLowerCase() !==
          "identity"
        ) {
          await response.body?.cancel();
          throw new SnapshotError("registry_http_error", "Expected identity encoding");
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
