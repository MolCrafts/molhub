/**
 * Prove the gate can fail.
 *
 *     npm run registry:test
 *
 * `test/fixtures/` holds complete, registry-shaped directories, each broken in
 * exactly one way. This runs `src/validate.ts` — the real program,
 * as a real process, so the exit code is proven and not just the message — once
 * per fixture, and asserts two things:
 *
 *   1. every broken registry is rejected, **for the reason it was written to
 *      test**. Merely checking that it was rejected would pass even if every
 *      fixture failed for the same unrelated reason;
 *   2. `good/` is accepted, so a fixture failing because of a bug in the
 *      validator shows up as `good/` failing too rather than as a false sense
 *      of coverage.
 *
 * A gate nobody has watched fail is not a gate. When a rule is added to
 * `ManifestValidator` or `lib/validator.ts`, a fixture is added here in the same
 * change: a rule without a fixture has never been proven to fire.
 */

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { ManifestValidator, type MolhubRegistry, Registry } from "@molcrafts/molhub/core";
import yaml from "js-yaml";
import { RegistryBuilder } from "./lib/builder.js";
import { REPO_ROOT, TOOL_ROOT } from "./lib/repo.js";

/** A registry the gate must refuse, and the words it must refuse it with. */
interface RejectedFixture {
  /** Directory under `test/fixtures/`. */
  readonly directory: string;
  /** A phrase the report must contain, identifying *which* rule fired. */
  readonly expects: string;
}

const REJECTED: readonly RejectedFixture[] = [
  { directory: "missing-checkpoint", expects: 'Unknown checkpoint role "missing"' },
  { directory: "unpinned-training", expects: "/profile/training_datasets/0" },
  { directory: "nonfinite-parameter", expects: "/profile/hyperparameters/rate" },
  { directory: "figshare-unpinned", expects: "Pin a Figshare article version" },
  { directory: "github-branch-ref", expects: "Pin GitHub URLs to a commit" },
  { directory: "hf-no-revision", expects: "Pin Hugging Face to a commit revision" },
  { directory: "hf-branch-revision", expects: "Pin Hugging Face to a commit revision" },
  { directory: "unknown-scheme", expects: "No MolHub source handles" },
  { directory: "missing-doi", expects: "Add the DOI for this exact published version" },
  { directory: "no-digest-no-size", expects: "[schema]" },
  { directory: "zero-size", expects: "[schema]" },
  {
    directory: "path-coordinate-mismatch",
    expects: "Filed at a path that does not match the coordinate inside it",
  },
  { directory: "duplicate-role", expects: 'Role "main" is declared more than once' },
  { directory: "duplicate-merge", expects: "Duplicate merge key <<" },
  { directory: "malformed-yaml", expects: "could not be read as YAML" },
  { directory: "schema-violation", expects: "[schema]" },
  { directory: "stray-yml-file", expects: "no MolHub client will read it" },
  { directory: "empty-registry", expects: "No manifests found here" },
];

/** Registries the gate must accept, so that a broken gate cannot pass silently. */
const ACCEPTED: readonly string[] = ["good", "profiles", "ordered-merge"];

const FIXTURES_DIR = join(TOOL_ROOT, "test", "fixtures");
const VALIDATE = join(TOOL_ROOT, "src", "validate.ts");

interface Outcome {
  readonly status: number;
  readonly output: string;
}

/**
 * Run the gate against one fixture directory.
 *
 * `node --import tsx` rather than the `tsx` shim, so the child is the same
 * runtime as the parent and needs nothing on `PATH`.
 */
function validate(directory: string): Outcome {
  const result = spawnSync(
    process.execPath,
    ["--import", "tsx", VALIDATE, join(FIXTURES_DIR, directory)],
    { cwd: TOOL_ROOT, encoding: "utf8" },
  );
  if (result.error !== undefined) throw result.error;
  return { status: result.status ?? -1, output: `${result.stdout}${result.stderr}` };
}

function main(): number {
  const failures: string[] = [];

  for (const fixture of REJECTED) {
    const { status, output } = validate(fixture.directory);
    if (status === 0) {
      failures.push(
        `${fixture.directory}: the gate ACCEPTED a registry that is broken. ` +
          `Expected it to object with "${fixture.expects}".`,
      );
      continue;
    }
    if (status !== 1) {
      failures.push(
        `${fixture.directory}: exited ${status}, which means the validator crashed rather than reporting a violation.\n${output}`,
      );
      continue;
    }
    if (!output.includes(fixture.expects)) {
      failures.push(
        `${fixture.directory}: rejected, but for the wrong reason. ` +
          `Expected the report to contain "${fixture.expects}".\n${output}`,
      );
      continue;
    }
    process.stdout.write(`  rejected  ${fixture.directory} — ${fixture.expects}\n`);
  }

  for (const directory of ACCEPTED) {
    const { status, output } = validate(directory);
    if (status !== 0) {
      failures.push(`${directory}: the gate REJECTED a valid registry.\n${output}`);
      continue;
    }
    process.stdout.write(`  accepted  ${directory}\n`);
  }

  const scratch = mkdtempSync(join(tmpdir(), "molhub-builder-"));
  try {
    for (const fixture of REJECTED) {
      const output = join(scratch, fixture.directory);
      try {
        new RegistryBuilder().build(join(FIXTURES_DIR, fixture.directory), output);
        failures.push(`builder accepted ${fixture.directory}`);
      } catch (error) {
        const detail = error instanceof Error ? error.message : String(error);
        if (!detail.includes(fixture.expects)) {
          failures.push(`builder rejected ${fixture.directory} for the wrong reason: ${detail}`);
        }
      }
      if (existsSync(output)) failures.push(`builder wrote output for ${fixture.directory}`);
    }
    const valid = new RegistryBuilder().build(join(FIXTURES_DIR, "good"), join(scratch, "good"));
    if (valid.entries !== 1) failures.push("builder did not build the valid fixture");

    const source = join(FIXTURES_DIR, "profiles");
    const builder = new RegistryBuilder();
    const first = builder.build(source, join(scratch, "first"));
    const second = builder.build(source, join(scratch, "second"));
    const json = readFileSync(first.jsonPath);
    const text = readFileSync(first.yamlPath);
    assert.deepEqual(json, readFileSync(second.jsonPath));
    assert.deepEqual(text, readFileSync(second.yamlPath));
    const document: MolhubRegistry = JSON.parse(json.toString());
    assert.deepEqual(yaml.load(text.toString()), document);
    const registry = new Registry(document);
    assert.deepEqual(
      registry.entries.map((entry) => entry.profile?.kind),
      ["dataset", "model", "plugin"],
    );
    const model = registry.resolve("model:lab/demo@v1").profile;
    assert(model?.kind === "model");
    assert.deepEqual(model.hyperparameters, {
      rate: 0.001,
      bias: false,
      mode: "on",
      answer: "yes",
      code: "007",
      seed: 0,
      day: "2026-01-01",
    });

    // Feed the same raw parameter spellings to both readers, including merge
    // sources. Reuse a single scratch manifest so every build sees one case.
    const cases: { yaml: string; expect?: unknown; error?: string }[] = JSON.parse(
      readFileSync(join(REPO_ROOT, "spec/conformance/profile-yaml.json"), "utf8"),
    );
    const raw = join(scratch, "raw");
    const relative = "model/lab/demo/v1.yaml";
    mkdirSync(join(raw, "model/lab/demo"), { recursive: true });
    const template = readFileSync(join(source, relative), "utf8");
    for (const item of cases) {
      writeFileSync(
        join(raw, relative),
        template.replace(/^ {2}hyperparameters:.*$/m, () => `  hyperparameters: ${item.yaml}`),
      );
      if (item.error) {
        const output = join(scratch, "rejected");
        assert.throws(() => builder.build(raw, output), new RegExp(item.error));
        assert(!existsSync(output));
        continue;
      }
      const built = builder.build(raw, join(scratch, "accepted"));
      const json = JSON.parse(readFileSync(built.jsonPath, "utf8"));
      assert.deepEqual(json.entries[0].profile.hyperparameters, item.expect);
      assert.deepEqual(yaml.load(readFileSync(built.yamlPath, "utf8")), json);
    }

    {
      const source = join(FIXTURES_DIR, "ordered-merge");
      const built = new RegistryBuilder().build(source, join(scratch, "ordered-first"));
      const repeated = new RegistryBuilder().build(source, join(scratch, "ordered-second"));
      const json = readFileSync(built.jsonPath, "utf8");
      const yaml = readFileSync(built.yamlPath, "utf8");
      assert.equal(readFileSync(repeated.jsonPath, "utf8"), json);
      assert.equal(readFileSync(repeated.yamlPath, "utf8"), yaml);
      const registry = JSON.parse(json);
      assert.deepEqual(ManifestValidator.parseYaml(yaml), registry);
      const [entry] = registry.entries;
      assert.equal(entry.coordinate, "dataset:lab/gas@50e2025");
      assert.equal(entry.version, "50e2025");
      assert.equal(entry.title, "1e999");
      assert.deepEqual(entry.targets.graph_level, ["1.10", "2026-01-01", "true"]);
      assert.equal(entry.artifacts[2].role, "validation");
      assert.equal(entry.artifacts[2].size, 1200);
    }
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }

  if (failures.length > 0) {
    process.stderr.write(`\n${failures.length} fixture(s) behaved wrongly:\n\n`);
    for (const failure of failures) process.stderr.write(`${failure}\n\n`);
    return 1;
  }
  process.stdout.write(
    `\n${REJECTED.length} broken registry(s) rejected for the right reason, ` +
      `${ACCEPTED.length} valid one(s) accepted.\n`,
  );
  return 0;
}

process.exit(main());
