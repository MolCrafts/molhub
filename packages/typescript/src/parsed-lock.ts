import type { ValidateFunction } from "ajv";
import { Coordinate } from "./coordinate.js";
import validate from "./generated-project-lock-validator.js";
import type { REGISTRY_SCHEMA } from "./generated-registry-schema.js";
import { compareCodePoints } from "./manifest.js";
import { ProjectManifest } from "./project/manifest.js";
import { ProjectError } from "./project/toml.js";
import { RegistryJson } from "./registry-json.js";
import { Registry } from "./registry.js";
import type { RegistryArtifact, RegistryEntry } from "./types.js";

type Evidence = Omit<RegistryEntry, "artifacts"> & {
  artifacts: (Omit<RegistryArtifact, "digest"> & { digest?: string })[];
};
export interface LockDocument {
  schema_version: 1;
  registry: { schema: typeof REGISTRY_SCHEMA.$id; source_revision: string | null };
  artifacts: { coordinate: string; selected_roles: string[]; manifest: Evidence }[];
}
const valid = validate as ValidateFunction<LockDocument>;
// Credential names retain their meaning across provider and service prefixes.
const secret =
  /(?:token|apikey|password|passwd|credentials?|accesskey(?:id)?|privatekey|authkey|secretkey|accountkey|sshkey|secret|authorization|cookie|signature|signedurl)$/;
const tokenizer =
  /^(?:use|add)?(?:additional(?:special)?|mask|pad|cls|sep|unk|bos|eos|sos|special|decoderstart|start|end|blank|replacement|image|audio|video)token$/;
const event = /^(?:[Oo][Nn][_.-]|on[A-Z])/;
const assignment =
  /(?<![a-zA-Z0-9_.-])([a-zA-Z0-9_.-]+)["']?\s*(?::?=|[：:](?!\/\/))(?=\s*[^=\s])/g;
// Keep the same lexical boundaries as LockJson, including Unicode letters and numbers.
const boundary = /(?<![\p{L}\p{N}_.\/\\:-])|(?<=:)(?!\/\/)/gu;
const markup = /[\x60*~"'‘’“”]+|(?<![\p{L}\p{N}_])_+|_+(?![\p{L}\p{N}_])/gu;
const argument = /(?:--?([a-zA-Z0-9_.-]+)|bearer)(?=(?:"?\s*[,，、]\s*|"?\s+|")\S)/iy;
const shellExpansion = /\$\{([A-Za-z_][A-Za-z0-9_]*):?[-=+?]/g;
// Preserve word boundaries for script (e.g. transcript is scientific evidence).
const execution =
  /(?:^|[^a-z0-9])(?:scripts?|commands?|cmd|exec|execute|executable|shell|entrypoint)(?:[_.-]?(?:path|file)s?)?$/i;
const hook =
  /^(?:[a-z0-9]*(?:hook|callback)s?|on(?:sanity|optimizer|eval|log|train|test|validat(?:e|ion)|predict|fit|save|load|checkpoint|batch|epoch|step|before|after|exception|init)[a-z0-9]*|(?:pre|post|on)?(?:install|load|run|download|fetch|exec|sync|import|python|shell|train|fit)?(?:script|command)s?|exec(?:ute|utable)?|shell|entrypoint|(?:pre|post|on)(?:install|load|download|fetch|sync)|trustremotecode|remotecode|pythoncode|cmd)$/;

function unsafeField(name: string, value?: unknown): boolean {
  const words = name.replace(/([a-z0-9])([A-Z])/g, "$1_$2");
  const field = name.toLowerCase().replace(/[^a-z0-9]/g, "");
  return (
    (secret.test(field) && !tokenizer.test(field)) ||
    (event.test(name) && typeof value !== "boolean") ||
    execution.test(words) ||
    hook.test(field) ||
    (field === "entrypoints" && !(name === "entry_points" && Array.isArray(value)))
  );
}

function unsafeText(value: string): boolean {
  const text = value
    .replace(scientificSlash, "$1 ")
    .replace(energyUnit, "(unit)")
    .replace(/[\p{Pi}\p{Pf}\p{Ps}\p{Pe}]/gu, '"')
    .replace(markup, '"');
  for (const start of text.matchAll(boundary)) {
    localPath.lastIndex = argument.lastIndex = start.index;
    if (localPath.test(text)) return true;
    const option = argument.exec(text);
    if (option && (!option[1] || unsafeField(option[1]))) return true;
  }
  if (
    /(?<![\p{L}\p{N}_.-])\.\.(?![\p{L}\p{N}_.-])/u.test(text) ||
    /-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----/.test(text) ||
    text.includes("\0")
  )
    return true;
  for (const [pattern, source] of [
    [assignment, text],
    [shellExpansion, value],
  ] as const) {
    for (const match of source.matchAll(pattern)) {
      if (unsafeField(match[1] ?? "")) return true;
    }
  }
  return false;
}

// Use the union of Python and ECMAScript whitespace on the scanning view.
// biome-ignore lint/suspicious/noControlCharactersInRegex: U+001C–U+001F are Python whitespace separators.
const space = /[\s\u001c-\u001f\u0085]/gu;
// Only the separator is exempt. Require a complete unit/basis token,
// including paired groups, before a boundary other than a path separator.
const scientificSlash =
  /(\([\p{L}\p{N}_,+-]+(?:\/[\p{L}\p{N}_,+-]+)*\))\/(?=[\p{L}\p{N}_+-]+(?:(?:\([\p{L}\p{N}_,+-]+\)|\[[\p{L}\p{N}_,+-]+\]|\{[\p{L}\p{N}_,+-]+\})[\p{L}\p{N}_+-]*)*\.*(?![\p{L}\p{N}_.\/\\(\[{+-]))/gu;
// Exclude only the unit expression from path detection, keeping surrounding prose.
const energyUnit = /\((?:[mkM]?eV|[mkM]?J|k?cal|Ha|Ry)[ \t]+\/(?:atoms?|molecules?|mol)\)/g;
const localPath = /[/\\](?!\s)|[a-zA-Z]:[/\\](?!\/)|file:(?!"\s)(?=\S)|local:\/\/\//iy;
// As in LockJson, preserve & and ; in the outer path, but keep nested
// remote paths from absorbing a separate local query value.
const urlFields = /(^[^?#]+|[&;])/;
const remotePath = /(?<![a-zA-Z])([a-zA-Z][a-zA-Z0-9+.-]*:\/\/[^/\s?#]+)(\/[^\s?#]*)/g;
const auth =
  /:\/\/[^/\s?#]*@|[?&;#](?:[^=&\s]*(?:token|signature|credential|secret|password|(?:api|access|auth|secret|account)[_-]?key(?:[_-]?id)?)|sig|key|auth|authorization|policy|key-pair-id)=/i;
const badName = /[/\\:*?"<>|\p{Cc}]|[. ]$|^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/iu;

export function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value)
      .sort(compareCodePoints)
      .map((k) => `${JSON.stringify(k)}:${canonicalJson(Reflect.get(value, k))}`)
      .join(",")}}`;
  }
  return JSON.stringify(value);
}

function decode(value: string) {
  try {
    return decodeURIComponent(value.replace(/%(?![a-f0-9]{2})/gi, "%25"));
  } catch {
    throw new ProjectError("invalid_lock");
  }
}

export function checkLockValue(value: unknown, safety = true): void {
  if (Array.isArray(value)) {
    for (const item of value) checkLockValue(item, safety);
  } else if (value && typeof value === "object") {
    const prototype = Object.getPrototypeOf(value);
    if (prototype !== Object.prototype && prototype !== null)
      throw new ProjectError("invalid_lock");
    for (const key of Reflect.ownKeys(value)) {
      const field = Object.getOwnPropertyDescriptor(value, key);
      if (typeof key !== "string" || !field?.enumerable || !("value" in field))
        throw new ProjectError("invalid_lock");
      checkLockValue(key, safety);
      if (safety && unsafeField(key, field.value)) throw new ProjectError("unsafe_lock");
      checkLockValue(field.value, safety);
    }
  } else if (typeof value === "string") {
    if (/\p{Cs}/u.test(value)) throw new ProjectError("invalid_lock");
    if (!safety) return;
    // Mark remote separators before decoding can introduce whitespace.
    const scan = value
      .replace(space, " ")
      .replace(/(?<![a-zA-Z])[a-zA-Z][a-zA-Z0-9+.-]*:\/\/[^\s]+/g, (raw) => {
        const marked = raw
          .split(urlFields)
          .map((field) =>
            field.replace(
              remotePath,
              (_, authority: string, path: string) => authority + path.replaceAll("/", "|"),
            ),
          )
          .join("");
        if (
          auth.test(decode(raw)) ||
          (marked.includes("%") && unsafeText(decode(marked).replace(space, " ")))
        )
          throw new ProjectError("unsafe_lock");
        return marked;
      });
    if (unsafeText(scan)) throw new ProjectError("unsafe_lock");
  } else if (value !== null && typeof value !== "boolean" && !Number.isFinite(value))
    throw new ProjectError("invalid_lock");
}

/** An admitted portable lock with detached document views. */
export class ParsedLock {
  readonly #text: string;
  protected constructor(document: unknown) {
    try {
      checkLockValue(document);
      if (!valid(document)) throw new ProjectError("invalid_lock");
      // Registry admission requires every role to survive cache normalization verbatim.
      const paths = new Map<string, string>();
      const entries = document.artifacts.map(({ coordinate, selected_roles, manifest }) => {
        ProjectManifest.pin(coordinate, true);
        const roles = new Set(manifest.artifacts.map((a) => a.role));
        if (
          coordinate !== manifest.coordinate ||
          selected_roles.some(
            (role, i) =>
              !roles.has(role) ||
              (i > 0 && compareCodePoints(selected_roles[i - 1] ?? "", role) >= 0),
          )
        )
          throw new ProjectError("invalid_lock");
        const prefix = Coordinate.parse(coordinate).cachePath;
        if (prefix.split("/").some((part) => badName.test(part)))
          throw new ProjectError("unsafe_lock");
        const artifacts = manifest.artifacts.map((file) => {
          const key = `${prefix}/${file.role}`;
          const normalized = key.normalize("NFC").toUpperCase().toLowerCase();
          if (paths.has(normalized))
            throw new ProjectError(paths.get(normalized) === key ? "invalid_lock" : "unsafe_lock");
          paths.set(normalized, key);
          for (const name of [file.role, file.filename]) {
            if (badName.test(decode(name))) throw new ProjectError("unsafe_lock");
          }
          for (const locator of file.locators) {
            if (locator !== locator.trim() || /[\\\p{Cc}\ufeff]/u.test(locator))
              throw new ProjectError("unsafe_lock");
          }
          return { ...file, digest: file.digest ?? null };
        });
        return { ...manifest, artifacts };
      });
      new Registry({ entries });
      this.#text = `${canonicalJson(document)}\n`;
    } catch (error) {
      if (error instanceof ProjectError && error.code === "unsafe_lock") throw error;
      throw new ProjectError("invalid_lock");
    }
  }

  static parse(raw: string | Uint8Array): ParsedLock {
    return new ParsedLock(decodeLock(raw));
  }

  get document(): LockDocument {
    return JSON.parse(this.#text);
  }
  toJson() {
    return this.#text;
  }
}

export function decodeLock(raw: string | Uint8Array): unknown {
  try {
    return RegistryJson.decode(raw);
  } catch {
    throw new ProjectError("invalid_lock");
  }
}
