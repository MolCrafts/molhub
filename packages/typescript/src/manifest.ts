import type { ErrorObject, ValidateFunction } from "ajv";
import yaml from "js-yaml";

import { Coordinate } from "./coordinate.js";
import { InvalidManifest } from "./errors.js";
import validateManifestDocument from "./generated-manifest-validator.js";
import { Locator } from "./locator.js";
import { parameterIssue, profileIssues } from "./profiles.js";
import type { ManifestDocument, RegistryArtifact, RegistryEntry } from "./types.js";

export type ManifestIssueCode =
  | "invalid_profile"
  | "schema"
  | "missing_doi"
  | "duplicate_role"
  | "unpinned_locator"
  | "unknown_scheme";

export interface ManifestIssue {
  readonly code: ManifestIssueCode;
  readonly path: string;
  readonly message: string;
}

export type ManifestValidation =
  | {
      readonly ok: true;
      readonly value: ManifestDocument;
      readonly issues: readonly [];
    }
  | { readonly ok: false; readonly issues: readonly ManifestIssue[] };

// CORE_SCHEMA falls back to text for overflowing numbers. Require the
// author to quote that spelling if it is intended as a string.
const NUMERIC_OVERFLOW = new yaml.Type("!numeric-overflow", {
  kind: "scalar",
  resolve: (value: string) => {
    const unsigned = value.replace(/^[+-]/, "");
    return /^(?:[0-9]|\.[0-9])/.test(unsigned) && Number(unsigned) === Number.POSITIVE_INFINITY;
  },
  construct: () => {
    throw new yaml.YAMLException("YAML numeric overflow. Quote the value for text.");
  },
});

// Keep the default dumper's quoting of dates for other YAML consumers.
export const YAML_OUTPUT_SCHEMA = yaml.DEFAULT_SCHEMA.extend({ implicit: [NUMERIC_OVERFLOW] });

// Keep YAML merges, but treat plain dates as text rather than JS Date instances.
const MANIFEST_YAML = yaml.CORE_SCHEMA.extend({
  implicit: [
    NUMERIC_OVERFLOW,
    new yaml.Type("tag:yaml.org,2002:merge", { kind: "scalar", resolve: (text) => text === "<<" }),
  ],
});

const SUPPORTED_SCHEMES = new Set(["https", "http", "figshare", "zenodo", "hf", "molhub"]);
const COMMIT = /^[0-9a-f]{7,64}$/i;

export class ManifestValidator {
  private readonly validateSchema: ValidateFunction;

  constructor() {
    this.validateSchema = validateManifestDocument as ValidateFunction;
  }

  /** Parse authored YAML with core scalars and merge keys. Validate the result separately. */
  static parseYaml(text: string): unknown {
    // js-yaml checks ordinary duplicates but expands each merge immediately.
    // Record explicit << keys on their enclosing node before expansion.
    const merges: ("none" | "pending" | "seen")[] = [];
    return yaml.load(text, {
      schema: MANIFEST_YAML,
      listener(event, state) {
        if (event === "open") {
          merges.push("none");
          return;
        }
        merges.pop();
        const parent = merges.length - 1;
        if (merges[parent] === "pending") {
          // The sibling immediately after a merge key is its resolved value.
          // js-yaml otherwise copies nested array indexes as mapping keys.
          const sources = Array.isArray(state.result) ? state.result : [state.result];
          for (const source of sources) {
            if (source === null || typeof source !== "object" || Array.isArray(source)) {
              throw new yaml.YAMLException(
                `expected a mapping for merging on line ${state.line + 1}.`,
              );
            }
          }
          merges[parent] = "seen";
          return;
        }
        // The close event precedes js-yaml's conversion of mapping keys to
        // JS property names. It also sees aliases and explicit scalar tags.
        const merge = "tag" in state && state.tag === "tag:yaml.org,2002:merge";
        if (!merge && typeof state.result === "string") return;
        const separator = /(?:\s|#[^\r\n]*[\r\n])*:/y;
        separator.lastIndex = state.position;
        if (!separator.test(state.input)) return;
        if (merge) {
          if (merges[parent] === "seen") {
            throw new yaml.YAMLException(
              `Duplicate merge key << (duplicate key '<<') on line ${state.line + 1}.`,
            );
          }
          merges[parent] = "pending";
        } else {
          throw new yaml.YAMLException(
            `Expected a string key on line ${state.line + 1}. Quote numeric and boolean names.`,
          );
        }
      },
    });
  }

  validate(input: unknown): ManifestValidation {
    const issue = parameterIssue(input);
    if (issue) return { ok: false, issues: [issue] };
    if (!this.validateSchema(input)) {
      return {
        ok: false,
        issues: ManifestValidator.schemaIssues(this.validateSchema.errors ?? []),
      };
    }

    const document = input as ManifestDocument;
    const issues: ManifestIssue[] = [];
    if (!document.doi) {
      issues.push({
        code: "missing_doi",
        path: "/doi",
        message: "Add the DOI for this exact published version.",
      });
    }

    issues.push(...ManifestValidator.roleIssues(document.artifacts));
    for (const [artifactIndex, artifact] of document.artifacts.entries()) {
      for (const [locatorIndex, text] of artifact.locators.entries()) {
        issues.push(
          ...this.locatorIssues(text, `/artifacts/${artifactIndex}/locators/${locatorIndex}`),
        );
      }
    }
    if (document.profile?.kind === "model") {
      const roles = new Set(document.artifacts.map((artifact) => artifact.role));
      issues.push(...profileIssues(document.profile, roles));
    }
    return issues.length === 0 ? { ok: true, value: document, issues: [] } : { ok: false, issues };
  }

  /** Check role identity before indexing either authored or snapshot artifacts. */
  static roleIssues(artifacts: readonly { readonly role: string }[]): ManifestIssue[] {
    const issues: ManifestIssue[] = [];
    const roles = new Set<string>();
    for (const [artifactIndex, artifact] of artifacts.entries()) {
      if (/\p{Cs}/u.test(artifact.role)) {
        issues.push({
          code: "schema",
          path: `/artifacts/${artifactIndex}/role`,
          message: "Expected a Unicode role name.",
        });
      }
      if (roles.has(artifact.role)) {
        issues.push({
          code: "duplicate_role",
          path: `/artifacts/${artifactIndex}/role`,
          message: `Role ${JSON.stringify(artifact.role)} is declared more than once.`,
        });
      }
      roles.add(artifact.role);
    }
    return issues;
  }

  private locatorIssues(text: string, path: string): ManifestIssue[] {
    const locator = Locator.parse(text);
    if (!SUPPORTED_SCHEMES.has(locator.scheme)) {
      return [
        {
          code: "unknown_scheme",
          path,
          message: `No MolHub source handles ${locator.scheme}://.`,
        },
      ];
    }
    if (locator.scheme === "figshare") {
      const parts = locator.path.split("/");
      if (!/^v\d+$/.test(parts[1] ?? "")) {
        return [
          {
            code: "unpinned_locator",
            path,
            message: "Pin a Figshare article version as /vN/.",
          },
        ];
      }
    }
    if (locator.scheme === "hf") {
      const repo = locator.path.split("/")[1] ?? "";
      const revision = repo.split("@", 2)[1];
      if (!revision || !COMMIT.test(revision)) {
        return [
          {
            code: "unpinned_locator",
            path,
            message: "Pin Hugging Face to a commit revision.",
          },
        ];
      }
    }
    if (
      (locator.scheme === "http" || locator.scheme === "https") &&
      /github\.com|githubusercontent\.com|raw\.githubusercontent\.com/i.test(locator.path)
    ) {
      const url = new URL(locator.toString());
      const segments = url.pathname.split("/").filter(Boolean);
      // A GitHub Release asset is pinned by its tag (`releases/download/<tag>/`).
      // A branch name in that slot is still a moving ref.
      const releaseTag =
        segments[2] === "releases" && segments[3] === "download" ? segments[4] : undefined;
      if (releaseTag && /\d/.test(releaseTag) && !/^(main|master|dev|head)$/i.test(releaseTag)) {
        return [];
      }
      const marker = segments.findIndex((segment) => segment === "blob" || segment === "raw");
      const revision = marker !== -1 ? segments[marker + 1] : segments[2];
      if (!COMMIT.test(revision ?? "")) {
        return [
          {
            code: "unpinned_locator",
            path,
            message: "Pin GitHub URLs to a commit, not a branch.",
          },
        ];
      }
    }
    return [];
  }

  private static schemaIssue(error: ErrorObject): ManifestIssue {
    const detail =
      error.keyword === "additionalProperties"
        ? ` Remove ${JSON.stringify(error.params.additionalProperty)}.`
        : "";
    return {
      code: error.instancePath.startsWith("/profile") ? "invalid_profile" : "schema",
      path: error.instancePath || "/",
      message: `${error.message ?? "Invalid value"}.${detail}`,
    };
  }

  private static schemaIssues(errors: readonly ErrorObject[]): ManifestIssue[] {
    const crossCheck = (error: ErrorObject) =>
      error.instancePath.startsWith("/artifacts/") && error.schemaPath.includes("/anyOf");
    const digestOrSize = errors.find(crossCheck);
    // The enclosing kind enum and the selected profile already report the
    // actionable errors. Suppress the branch-selection diagnostics.
    const issues = errors
      .filter(
        (error) =>
          !crossCheck(error) &&
          !(error.instancePath === "" && error.schemaPath.startsWith("#/oneOf")),
      )
      .map(ManifestValidator.schemaIssue);
    if (digestOrSize) {
      issues.push({
        code: "schema",
        path: digestOrSize.instancePath,
        message: "Each artifact needs a published digest or a positive byte size.",
      });
    }
    return issues;
  }
}

export function manifestCoordinate(document: ManifestDocument): Coordinate {
  return new Coordinate(document.kind, document.namespace, document.name, document.version);
}

export function serializeManifest(document: ManifestDocument): string {
  return yaml.dump(document, {
    schema: YAML_OUTPUT_SCHEMA,
    noRefs: true,
    sortKeys: false,
    lineWidth: 100,
  });
}

export function toRegistryEntry(document: ManifestDocument): RegistryEntry {
  const coordinate = manifestCoordinate(document);
  return {
    coordinate: coordinate.canonical,
    kind: document.kind,
    namespace: document.namespace,
    name: document.name,
    version: document.version,
    title: document.title,
    description: document.description ?? null,
    license: document.license ?? null,
    doi: document.doi ?? null,
    targets: {
      graph_level: document.targets?.graph_level ?? [],
      atom_level: document.targets?.atom_level ?? [],
    },
    ...(document.profile === undefined ? {} : { profile: document.profile }),
    artifacts: document.artifacts
      .map(
        (artifact): RegistryArtifact => ({
          role: artifact.role,
          filename: artifact.filename,
          format: artifact.format ?? null,
          media_type: artifact.media_type ?? null,
          locators: [...artifact.locators],
          digest: artifact.digest ?? null,
          size: artifact.size ?? null,
        }),
      )
      .sort((left, right) => compareCodePoints(left.role, right.role)),
  };
}

export function compareCodePoints(left: string, right: string): number {
  let offset = 0;
  while (offset < left.length && offset < right.length) {
    const a = left.codePointAt(offset);
    const b = right.codePointAt(offset);
    if (a === undefined || b === undefined) break;
    if (a !== b) return a < b ? -1 : 1;
    offset += a > 0xffff ? 2 : 1;
  }
  return Math.sign(left.length - right.length);
}

/** Index aggregate evidence without letting a later role hide an earlier file. */
export function artifactsByRole(entry: RegistryEntry): Map<string, RegistryArtifact> {
  const [issue] = ManifestValidator.roleIssues(entry.artifacts);
  if (issue) throw new InvalidManifest(`${entry.coordinate} ${issue.message}`);
  return new Map(entry.artifacts.map((artifact) => [artifact.role, artifact]));
}
