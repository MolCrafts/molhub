import type { ErrorObject, ValidateFunction } from "ajv";
import yaml from "js-yaml";

import { Coordinate } from "./coordinate.js";
import validateManifestDocument from "./generated-manifest-validator.js";
import { Locator } from "./locator.js";
import type { ManifestDocument, RegistryArtifact, RegistryEntry } from "./types.js";

export type ManifestIssueCode =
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

const SUPPORTED_SCHEMES = new Set(["https", "http", "figshare", "zenodo", "hf", "molhub"]);
const COMMIT = /^[0-9a-f]{7,64}$/i;

export class ManifestValidator {
  private readonly validateSchema: ValidateFunction;

  constructor() {
    this.validateSchema = validateManifestDocument as ValidateFunction;
  }

  validate(input: unknown): ManifestValidation {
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

    const roles = new Set<string>();
    for (const [artifactIndex, artifact] of document.artifacts.entries()) {
      if (roles.has(artifact.role)) {
        issues.push({
          code: "duplicate_role",
          path: `/artifacts/${artifactIndex}/role`,
          message: `Role ${JSON.stringify(artifact.role)} is declared more than once.`,
        });
      }
      roles.add(artifact.role);
      for (const [locatorIndex, text] of artifact.locators.entries()) {
        issues.push(
          ...ManifestValidator.locatorIssues(
            text,
            `/artifacts/${artifactIndex}/locators/${locatorIndex}`,
          ),
        );
      }
    }
    return issues.length === 0 ? { ok: true, value: document, issues: [] } : { ok: false, issues };
  }

  static locatorIssues(text: string, path: string, allowCustom = false): ManifestIssue[] {
    if (text.trim() !== text || /[\r\n\u2028\u2029]/.test(text)) {
      return [{ code: "schema", path, message: "Invalid locator whitespace." }];
    }
    const locator = Locator.parse(text);
    if (!allowCustom && !SUPPORTED_SCHEMES.has(locator.scheme)) {
      return [
        {
          code: "unknown_scheme",
          path,
          message: `No MolHub source handles ${locator.scheme}://.`,
        },
      ];
    }
    if (locator.scheme === "figshare") {
      if (!/^\d+\/v\d+\/.+$/.test(locator.path)) {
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
      const revision = /^[^/]+\/[^/@]+@([^/]+)\/.+$/.exec(locator.path)?.[1];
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
    const http = locator.scheme === "http" || locator.scheme === "https";
    // Inspect raw segments before URL removes dot segments or rewrites separators.
    const rawPath = http ? (locator.path.split(/[?#]/, 1)[0] ?? "") : locator.path;
    if (
      (http || locator.scheme === "hf" || locator.scheme === "figshare") &&
      /%2f|%5c|\\|(?:^|\/)(?:\.|%2e){1,2}(?:\/|$)/i.test(rawPath)
    )
      return [{ code: "schema", path, message: "Ambiguous locator path." }];
    if (http) {
      const invalid = (): ManifestIssue[] => [
        { code: "schema", path, message: "Invalid HTTP locator." },
      ];
      const authority = /^([a-zA-Z0-9.-]+|\[[0-9a-fA-F:.]+\])(?::[0-9]+)?(?=[/?#]|$)/.exec(
        locator.path,
      );
      if (!authority?.[1] || /[\s\\\p{Cc}]|%(?![0-9a-fA-F]{2})/u.test(text)) return invalid();
      let url: URL;
      try {
        url = new URL(locator.toString());
      } catch {
        return invalid();
      }
      const host = url.hostname.replace(/\.$/, "");
      if (url.port === "0") return invalid();
      if (!host.startsWith("[")) {
        // Reject noncanonical numeric hosts that URL silently converts to IPv4.
        if (
          host !== authority[1].toLowerCase().replace(/\.$/, "") ||
          host.length > 253 ||
          host.split(".").some((label) => !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))
        )
          return invalid();
      }
      if (/(^|\.)(huggingface\.co|hf\.co)$/.test(host)) {
        const revision =
          /^\/(?:(?:datasets|spaces|models)\/)?(?:[^/]+\/)?[^/]+\/(?:resolve|blob|raw)\/([^/]+)\/.+$/.exec(
            url.pathname,
          )?.[1];
        if (!revision || !COMMIT.test(revision))
          return [
            { code: "unpinned_locator", path, message: "Pin Hugging Face to a commit revision." },
          ];
      }
      if (!/(^|\.)(github|githubusercontent)\.com$/.test(host)) return [];
      const segments = url.pathname.split("/").filter(Boolean);
      const github = host === "github.com" || host === "www.github.com";
      // A GitHub Release asset is pinned by its tag (`releases/download/<tag>/`).
      // A branch name in that slot is still a moving ref.
      const releaseTag =
        segments[2] === "releases" && segments[3] === "download" ? segments[4] : undefined;
      if (
        github &&
        releaseTag &&
        segments.length > 5 &&
        /\d/.test(releaseTag) &&
        !releaseTag.includes("%")
      ) {
        return [];
      }
      const revision =
        github && (segments[2] === "raw" || segments[2] === "blob") ? segments[3] : segments[2];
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
      code: "schema",
      path: error.instancePath || "/",
      message: `${error.message ?? "Invalid value"}.${detail}`,
    };
  }

  private static schemaIssues(errors: readonly ErrorObject[]): ManifestIssue[] {
    const digestOrSize = errors.some((error) => error.schemaPath.includes("/anyOf"));
    const issues = errors
      .filter((error) => !error.schemaPath.includes("/anyOf"))
      .map(ManifestValidator.schemaIssue);
    if (digestOrSize) {
      issues.push({
        code: "schema",
        path:
          errors.find((error) => error.schemaPath.includes("/anyOf"))?.instancePath || "/artifacts",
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
  return yaml.dump(document, { noRefs: true, sortKeys: false, lineWidth: 100 });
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
  return left < right ? -1 : left > right ? 1 : 0;
}
