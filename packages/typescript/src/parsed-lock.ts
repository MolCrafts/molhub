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
// Match normalized field names without rejecting token_count or activation.
const secret =
  /^(?:[a-z0-9]*(?:token|apikey|password|credentials?|accesskey(?:id)?|clientsecret|privatekey|authkey|secretkey|accountkey)|sshkey|(?:client|aws|api)?secret|passwd|authorization|cookie|signature|signedurl)$/;
const tokenizer =
  /^(?:use|add)?(?:mask|pad|cls|sep|unk|bos|eos|sos|special|decoderstart|start|end|blank|replacement|additional|image|audio|video)token$/;
const event = /^(?:[Oo][Nn][_.-]|on[A-Z])/;
const assignment = /(?:^|[^a-zA-Z0-9_.-])([a-zA-Z0-9_.-]+)\s*=\s*[^=\s]/g;
function credential(name: string): boolean {
  const field = name.toLowerCase().replace(/[^a-z0-9]/g, "");
  return secret.test(field) && !tokenizer.test(field);
}
const hook =
  /^(?:[a-z0-9]*(?:hook|callback)s?|on(?:sanity|optimizer|eval|log|train|test|validat(?:e|ion)|predict|fit|save|load|checkpoint|batch|epoch|step|before|after|exception|init)[a-z0-9]*|(?:pre|post|on)?(?:install|load|run|download|fetch|exec|sync|import|python|shell)?(?:script|command)s?|exec(?:ute|utable)?|shell|entrypoint|(?:pre|post|on)(?:install|load|download|fetch|sync)|trustremotecode|remotecode|pythoncode|cmd)$/;
const localPath = /^(?:[/\\]|[a-zA-Z]:[/\\]|~[/\\])|(?:^|[/\\])\.\.(?:[/\\]|$)/;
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
      const name = key.toLowerCase().replace(/[^a-z0-9]/g, "");
      if (
        safety &&
        (credential(name) ||
          event.test(key) ||
          hook.test(name) ||
          (name === "entrypoints" && !(key === "entry_points" && Array.isArray(field.value))))
      )
        throw new ProjectError("unsafe_lock");
      checkLockValue(field.value, safety);
    }
  } else if (typeof value === "string") {
    if (/\p{Cs}/u.test(value)) throw new ProjectError("invalid_lock");
    if (!safety) return;
    for (const match of value.matchAll(assignment)) {
      if (credential(match[1] ?? "")) throw new ProjectError("unsafe_lock");
    }
    // Decode URL spans only. Scientific descriptions can contain literal percentages.
    for (const match of value.matchAll(/(?<![a-zA-Z])[a-zA-Z][a-zA-Z0-9+.-]*:\/\/[^\s]+/g)) {
      const url = decode(match[0]);
      if (auth.test(url) || localPath.test(url) || url.includes("\0") || /^file:/i.test(url))
        throw new ProjectError("unsafe_lock");
    }
    const text = value;
    if (
      localPath.test(text) ||
      /(?:^|\s)bearer\s+\S/i.test(text) ||
      /-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----/.test(text) ||
      text.includes("\0") ||
      /^file:/i.test(text)
    )
      throw new ProjectError("unsafe_lock");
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
      const paths = new Set<string>();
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
          if (paths.has(key)) throw new ProjectError("invalid_lock");
          paths.add(key);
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
