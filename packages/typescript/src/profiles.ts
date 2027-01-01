import { Coordinate } from "./coordinate.js";
import type { ManifestIssue } from "./manifest.js";

export interface DatasetProfile {
  readonly kind: "dataset";
  readonly domains: readonly string[];
  readonly tasks: readonly string[];
  readonly sample_count?: number;
  readonly structure_count?: number;
  readonly elements?: readonly string[];
  readonly splits: readonly string[];
  readonly roles: readonly string[];
  readonly authors: readonly string[];
}

export interface ModelDeclaration {
  readonly name: string;
  readonly type: string;
  readonly units?: string;
}

export interface Evaluation {
  readonly metric: string;
  readonly value: number;
  readonly reference: string;
  readonly unit?: string;
  readonly split?: string;
  readonly dataset?: string;
}

export interface ModelProfile {
  readonly kind: "model";
  readonly framework: string;
  readonly format: string;
  readonly task: string;
  readonly elements: readonly string[];
  readonly inputs: readonly ModelDeclaration[];
  readonly outputs: readonly ModelDeclaration[];
  readonly hyperparameters: Readonly<Record<string, string | number | boolean>>;
  readonly training_datasets: readonly string[];
  readonly checkpoint_roles: readonly string[];
  readonly evaluations: readonly Evaluation[];
}

/** Declarative metadata only. Entry points are never executed. */
export interface PluginProfile {
  readonly kind: "plugin";
  readonly host: string;
  readonly host_version: string;
  readonly entry_points: readonly string[];
  readonly capabilities: readonly string[];
  readonly package: string;
  readonly permissions: readonly string[];
}

export type Profile = DatasetProfile | ModelProfile | PluginProfile;

/** Check descriptors before Ajv reads any parameter values. */
export function parameterIssue(input: unknown): ManifestIssue | undefined {
  const issue: ManifestIssue = {
    code: "invalid_profile",
    path: "/profile/hyperparameters",
    message: "Expected a plain record of enumerable string keys and scalar values.",
  };
  let parameters = input;
  for (const key of ["profile", "hyperparameters"]) {
    if (parameters === null || typeof parameters !== "object") return;
    const descriptor = Object.getOwnPropertyDescriptor(parameters, key);
    if (!descriptor) return key in parameters ? issue : undefined;
    if (!descriptor.enumerable || !("value" in descriptor)) return issue;
    parameters = descriptor.value;
  }
  // Leave missing fields and ordinary type mismatches to the schema.
  if (parameters === null || typeof parameters !== "object" || Array.isArray(parameters)) return;
  const prototype = Object.getPrototypeOf(parameters);
  if (prototype !== Object.prototype && prototype !== null) return issue;
  for (const key of Reflect.ownKeys(parameters)) {
    const descriptor = Object.getOwnPropertyDescriptor(parameters, key);
    if (typeof key !== "string" || !descriptor?.enumerable || !("value" in descriptor))
      return issue;
  }
}

/** Cross-field checks after structural validation, including external snapshots. */
export function profileIssues(
  profile: ModelProfile,
  roles: Pick<ReadonlySet<string>, "has">,
): ManifestIssue[] {
  const issues: ManifestIssue[] = [];
  for (const [index, role] of profile.checkpoint_roles.entries()) {
    if (!roles.has(role)) {
      issues.push({
        code: "invalid_profile",
        path: `/profile/checkpoint_roles/${index}`,
        message: `Unknown checkpoint role ${JSON.stringify(role)}.`,
      });
    }
  }
  function checkPin(text: string, path: string): void {
    const coordinate = Coordinate.parse(text);
    if (coordinate.kind !== "dataset" || coordinate.canonical !== text) {
      issues.push({ code: "invalid_profile", path, message: "Require a canonical dataset pin." });
    }
  }
  profile.training_datasets.forEach((pin, i) => {
    checkPin(pin, `/profile/training_datasets/${i}`);
  });
  profile.evaluations.forEach(({ dataset }, i) => {
    if (dataset !== undefined) checkPin(dataset, `/profile/evaluations/${i}/dataset`);
  });
  return issues;
}
