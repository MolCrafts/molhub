import { SnapshotError } from "./errors.js";

export class BoundedJsonReader {
  constructor(private readonly maximumBytes: number) {
    if (!Number.isSafeInteger(maximumBytes) || maximumBytes < 1) {
      throw new RangeError("maximumBytes must be a positive safe integer.");
    }
  }

  async bytes(response: Response): Promise<Uint8Array> {
    const declared = Number(response.headers.get("content-length") ?? -1);
    if (declared > this.maximumBytes) {
      await response.body?.cancel();
      throw new SnapshotError(
        "registry_too_large",
        `JSON response exceeds ${this.maximumBytes} bytes.`,
      );
    }
    const chunks: Uint8Array[] = [];
    let total = 0;
    const reader = response.body?.getReader();
    if (reader) {
      try {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          total += value.byteLength;
          if (total > this.maximumBytes) {
            await reader.cancel();
            throw new SnapshotError(
              "registry_too_large",
              `JSON response exceeds ${this.maximumBytes} bytes.`,
            );
          }
          chunks.push(value);
        }
      } finally {
        reader.releaseLock();
      }
    }
    if (
      declared >= 0 &&
      (response.headers.get("content-encoding") ?? "identity") === "identity" &&
      total !== declared
    )
      throw new SnapshotError("registry_truncated");
    const result = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      result.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return result;
  }

  async read(response: Response): Promise<unknown> {
    const body = await this.bytes(response);
    try {
      return JSON.parse(new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(body));
    } catch (error) {
      throw new Error("Response body is not valid JSON.", { cause: error });
    }
  }
}
