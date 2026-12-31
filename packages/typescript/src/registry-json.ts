import { InvalidManifest } from "./errors.js";
import { BoundedJsonReader } from "./json-response.js";
import type { MolhubRegistry } from "./types.js";

/** Decode snapshot bytes before the registry validates and indexes the document. */
export class RegistryJson {
  private readonly response = new BoundedJsonReader(32 * 1024 * 1024);

  async read(input: Uint8Array | Response): Promise<MolhubRegistry> {
    return RegistryJson.parse(
      input instanceof Uint8Array ? input : await this.response.bytes(input),
    );
  }

  static parse(bytes: Uint8Array): MolhubRegistry {
    return RegistryJson.decode(bytes) as MolhubRegistry;
  }

  static decode(bytes: string | Uint8Array): unknown {
    const text =
      typeof bytes === "string"
        ? bytes
        : new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    RegistryJson.checkKeys(text);
    return JSON.parse(text);
  }

  // JSON.parse owns syntax but keeps only the last occurrence of a key.
  // Track object scopes and skip quoted values, including escaped quotes.
  private static checkKeys(text: string): void {
    const scopes: Set<string>[] = [];
    for (let i = 0; i < text.length; i++) {
      if (text[i] === "{") scopes.push(new Set());
      else if (text[i] === "}") scopes.pop();
      else if (text[i] === '"') {
        const start = i;
        for (i++; i < text.length && text[i] !== '"'; i++) {
          if (text[i] === "\\") i++;
        }
        let next = i + 1;
        while (next < text.length && /[ \t\r\n]/.test(text.charAt(next))) next++;
        const keys = scopes.at(-1);
        if (keys && text[next] === ":") {
          const key = JSON.parse(text.slice(start, i + 1)) as string;
          if (keys.has(key))
            throw new InvalidManifest(`Duplicate registry JSON key: ${JSON.stringify(key)}`);
          keys.add(key);
        }
      }
    }
  }
}
