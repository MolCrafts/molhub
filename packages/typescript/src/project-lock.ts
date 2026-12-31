import type { ValidateFunction } from "ajv";
import { Coordinate } from "./coordinate.js";
import validate from "./generated-project-lock-validator.js";
import { REGISTRY_SCHEMA } from "./generated-registry-schema.js";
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
  /^(?:[a-z0-9]*(?:accesstoken|authtoken|apikey|password|credentials?|secretaccesskey|clientsecret)|(?:access|auth|api|refresh|bearer|hf|github|private|session|download|registry)?token|(?:api|private|access|secret|ssh)key|(?:client|aws|api)?secret|passwd|authorization|cookie|signature|signedurl)$/;
const hook =
  /^(?:(?:pre|post|on)?(?:install|load|run|download|fetch|exec|sync|import|python|shell)?(?:hook|script|command)s?|exec(?:ute|utable)?|shell|entrypoint|(?:pre|post|on)(?:install|load|download|fetch|sync)|trustremotecode|remotecode|pythoncode|cmd)$/;
const localPath = /^(?:[/\\]|[a-zA-Z]:[/\\]|~[/\\])|(?:^|[/\\])\.\.(?:[/\\]|$)/;
const auth =
  /:\/\/[^/\s?#]*@|(?:^|\s)bearer\s+\S|(?:^|[?&;#\s])(?:[^=&\s]*(?:token|signature|credential|secret|password|api[_-]?key)|sig|key|auth|awsaccesskeyid|policy|key-pair-id)=/i;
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

function check(value: unknown): void {
  if (Array.isArray(value)) {
    for (const item of value) check(item);
  } else if (value && typeof value === "object") {
    const prototype = Object.getPrototypeOf(value);
    if (prototype !== Object.prototype && prototype !== null)
      throw new ProjectError("invalid_lock");
    for (const key of Reflect.ownKeys(value)) {
      const field = Object.getOwnPropertyDescriptor(value, key);
      if (typeof key !== "string" || !field?.enumerable || !("value" in field))
        throw new ProjectError("invalid_lock");
      check(key);
      const name = key.toLowerCase().replace(/[^a-z0-9]/g, "");
      if (
        secret.test(name) ||
        hook.test(name) ||
        (name === "entrypoints" && !(key === "entry_points" && Array.isArray(field.value)))
      )
        throw new ProjectError("unsafe_lock");
      check(field.value);
    }
  } else if (typeof value === "string") {
    if (/\p{Cs}/u.test(value)) throw new ProjectError("invalid_lock");
    const text = decode(value);
    if (
      localPath.test(text) ||
      auth.test(text) ||
      /-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----/.test(text) ||
      text.includes("\0") ||
      /^file:/i.test(text)
    )
      throw new ProjectError("unsafe_lock");
  } else if (value !== null && typeof value !== "boolean" && !Number.isFinite(value))
    throw new ProjectError("invalid_lock");
}

/** An admitted portable lock with detached document views. */
export class ProjectLock {
  readonly #text: string;
  constructor(document: unknown) {
    try {
      check(document);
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

  static parse(raw: string | Uint8Array) {
    try {
      return new ProjectLock(RegistryJson.decode(raw));
    } catch (error) {
      if (error instanceof ProjectError) throw error;
      throw new ProjectError("invalid_lock");
    }
  }

  get document(): LockDocument {
    return JSON.parse(this.#text);
  }
  toJson() {
    return this.#text;
  }

  static project(entry: RegistryEntry): Evidence {
    if (entry.artifacts.some((file) => !Object.hasOwn(file, "digest")))
      throw new ProjectError("invalid_lock");
    return {
      ...entry,
      artifacts: entry.artifacts.map(({ digest, ...file }) =>
        digest === null ? file : { ...file, digest },
      ),
    };
  }

  /** Resolve against one selected registry without fetching artifacts. */
  static async resolve(
    intent: ProjectManifest,
    lookup: (pin: string) => RegistryEntry | undefined,
    revision: string | null,
  ) {
    const evidence = new Map<string, RegistryEntry>();
    const resolved = await intent.resolve((pin) => {
      const entry = lookup(pin);
      if (!entry) return;
      evidence.set(pin, entry);
      return entry.artifacts.map((a) => a.role);
    });
    return new ProjectLock({
      schema_version: 1,
      registry: { schema: REGISTRY_SCHEMA.$id, source_revision: revision },
      artifacts: resolved.entries.map(({ coordinate, roles }) => {
        const entry = evidence.get(coordinate);
        if (!entry) throw new ProjectError("unknown_artifact", coordinate);
        check(entry);
        return { coordinate, selected_roles: roles, manifest: ProjectLock.project(entry) };
      }),
    });
  }

  /** Compare every retained manifest before considering a refresh. */
  replaces(old: ProjectLock, refresh = false) {
    const before = old.document;
    const after = this.document;
    const prior = new Map(before.artifacts.map((row) => [row.coordinate, row]));
    for (const row of after.artifacts) {
      const previous = prior.get(row.coordinate);
      if (previous && canonicalJson(previous.manifest) !== canonicalJson(row.manifest))
        throw new ProjectError("registry_drift", row.coordinate);
    }
    if (!refresh && before.registry.source_revision !== after.registry.source_revision) {
      const selection = (doc: LockDocument) =>
        JSON.stringify(doc.artifacts.map((row) => [row.coordinate, row.selected_roles]));
      if (selection(before) !== selection(after)) throw new ProjectError("refresh_required");
      return false;
    }
    return this.#text !== old.#text;
  }
}
