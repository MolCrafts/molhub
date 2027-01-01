import fs from "node:fs/promises";
import { readFile, readdir, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { ProjectLock as BrowserLock } from "../src/browser.js";
import { ProjectCitation, ProjectLock, SyncPlan } from "../src/node.js";
import { AtomicFile } from "../src/project/file.js";
import { ProjectStatus } from "../src/project/status.js";

import { afterEach, describe, expect, it, rstest } from "@rstest/core";
import { Ajv2020 } from "ajv/dist/2020.js";
import yaml from "js-yaml";
import { Molhub as Browser } from "../src/browser.js";

import { serializeManifest, toRegistryEntry } from "../src/manifest.js";
import {
  AllLocatorsFailed,
  Coordinate,
  Digest,
  FamilyMismatch,
  Fetcher,
  FileStore,
  InvalidCoordinate,
  InvalidDigest,
  InvalidManifest,
  ManifestValidator,
  type MolhubRegistry,
  ProjectError,
  ProjectManifest,
  Registry,
  type Source,
  Sources,
  UnknownArtifact,
  digestBytes,
} from "../src/node.js";

// biome-ignore lint/suspicious/noExplicitAny: each YAML file intentionally has a different data-only shape.
type VectorCase = Record<string, any>;
const vectorRoot = path.resolve(import.meta.dirname, "../../../spec/conformance/vectors");
const temporaryDirectories: string[] = [];

afterEach(async () => {
  await Promise.all(
    temporaryDirectories.splice(0).map((directory) => rm(directory, { recursive: true })),
  );
});

const registered: string[] = [];

function register(file: string, name: string, body: () => void | Promise<void>): void {
  const id = `${file}:${name}`;
  it(id, body);
  registered.push(id);
}

function vector(name: string): VectorCase {
  return yaml.load(requireText(path.join(vectorRoot, name))) as VectorCase;
}

function requireText(file: string): string {
  const fs = process.getBuiltinModule("node:fs");
  if (!fs) throw new Error("Node fs is unavailable.");
  return fs.readFileSync(file, "utf8");
}

function cases(name: string): VectorCase[] {
  return vector(name).cases;
}

const inventory: string[] = JSON.parse(
  requireText(path.join(vectorRoot, "../required-cases.json")),
);
const pinnedCounts: Record<string, number> = {
  "authored.yaml": 31,
  "cache_layout.yaml": 4,
  "coordinate.yaml": 6,
  "digest.yaml": 4,
  "fallback.yaml": 16,
  "discovery.yaml": 41,
  "family_versions.yaml": 32,
  "manifest.yaml": 49,
  "registry.yaml": 10,
  "registry-snapshots.yaml": 25,
  "http-locators.yaml": 32,
  "project_intent.yaml": 39,
  "project-cite.yaml": 12,
  "project-lock.yaml": 232,
  "project-sync.yaml": 5,
};

function checkCoverage(corpus: string[], tests: string[]) {
  expect([...corpus].sort()).toEqual(inventory);
  expect(new Set(corpus).size).toBe(corpus.length);
  expect(tests).toEqual(corpus);
}

describe("coordinate conformance", () => {
  for (const testCase of cases("coordinate.yaml")) {
    register("coordinate.yaml", testCase.name, () => {
      const expected = testCase.expect;
      if (expected.error) {
        expect(expected.error).toBe("invalid_coordinate");
        expect(() => Coordinate.parse(testCase.input)).toThrow(InvalidCoordinate);
        return;
      }
      const coordinate = Coordinate.parse(testCase.input);
      expect({
        kind: coordinate.kind,
        namespace: coordinate.namespace,
        name: coordinate.name,
        version: coordinate.version,
        canonical: coordinate.canonical,
        manifest_path: coordinate.manifestPath,
        cache_path: coordinate.cachePath,
      }).toEqual(expected);
    });
  }
});

describe("digest conformance", () => {
  for (const testCase of cases("digest.yaml")) {
    register("digest.yaml", testCase.name, async () => {
      const expected = testCase.expect;
      if (expected.error) {
        expect(expected.error).toBe("invalid_digest");
        expect(() => Digest.parse(testCase.input)).toThrow(InvalidDigest);
        return;
      }
      const actual =
        "body_utf8" in testCase
          ? await digestBytes(new TextEncoder().encode(testCase.body_utf8), testCase.algorithm)
          : Digest.parse(testCase.input);
      expect(actual.toString()).toBe(expected.canonical);
    });
  }
});

describe("cache-layout conformance", () => {
  for (const testCase of cases("cache_layout.yaml")) {
    register("cache_layout.yaml", testCase.name, async () => {
      const root = await temporaryDirectory();
      const relative = path
        .relative(root, new FileStore(root).pathFor(testCase.key))
        .split(path.sep)
        .join("/");
      expect(relative).toBe(testCase.expect_path);
    });
  }
});

describe("manifest conformance", () => {
  const validator = new ManifestValidator();
  for (const testCase of cases("manifest.yaml")) {
    register("manifest.yaml", testCase.name, () => {
      const result = validator.validate(testCase.document);
      if (testCase.expect.valid) {
        expect(result.ok).toBe(true);
        if (!result.ok) throw new Error("Expected a valid manifest.");
        const entry = toRegistryEntry(result.value);
        expect(entry.coordinate).toBe(testCase.expect.coordinate);
        expect("profile" in entry).toBe("profile" in testCase.expect);
        expect(entry.profile).toStrictEqual(testCase.expect.profile);
        expect(result.value.profile).toStrictEqual(testCase.expect.profile);
        expect(yaml.load(serializeManifest(result.value))).toStrictEqual(testCase.document);
        return;
      }
      expect(result.ok).toBe(false);
      if (result.ok) throw new Error("Expected invalid manifest.");
      const stableCode = result.issues.some((issue) => issue.code === "duplicate_role")
        ? "duplicate_role"
        : result.issues.some((issue) => issue.code === "invalid_profile")
          ? "invalid_profile"
          : "invalid_manifest";
      expect(stableCode).toBe(testCase.expect.error);
    });
  }
});

describe("authored YAML conformance", () => {
  const validator = new ManifestValidator();
  for (const item of cases("authored.yaml")) {
    register("authored.yaml", item.name, () => {
      let document: unknown;
      try {
        document = ManifestValidator.parseYaml(item.yaml);
      } catch (error) {
        if (!(error instanceof yaml.YAMLException)) throw error;
        expect(item.expect).toEqual({ error: "invalid_manifest" });
        return;
      }
      const result = validator.validate(document);
      if (!result.ok) {
        expect(item.expect).toEqual({ error: "invalid_manifest" });
        return;
      }
      const reloaded = ManifestValidator.parseYaml(serializeManifest(result.value));
      expect(reloaded).toEqual(result.value);
      const entry = toRegistryEntry(result.value);
      expect({
        coordinate: entry.coordinate,
        targets: entry.targets.graph_level,
        artifacts: entry.artifacts,
      }).toEqual(item.expect);
    });
  }
});

describe("registry conformance", () => {
  const document = vector("registry.yaml");
  const registry = new Registry(document.registry as MolhubRegistry);
  for (const testCase of cases("registry.yaml")) {
    register("registry.yaml", testCase.name, () => {
      if (testCase.action === "reject") {
        const entries = (document.registry as MolhubRegistry).entries.map((entry) =>
          entry.kind === "model" ? { ...entry, profile: testCase.profile } : entry,
        );
        try {
          new Registry({ entries });
        } catch (error) {
          expect(error).toBeInstanceOf(InvalidManifest);
          if (!(error instanceof InvalidManifest)) throw error;
          expect(error.code).toBe(testCase.expect.error);
          expect(error.message).toContain("/profile");
          return;
        }
        throw new Error("Expected registry rejection.");
      }
      if (testCase.action === "resolve") {
        const entry = registry.resolve(testCase.coordinate);
        expect(entry.coordinate).toBe(testCase.expect.coordinate);
        expect(entry.profile).toStrictEqual(testCase.expect.profile);
        return;
      }
      expect(testCase.action).toBe("search");
      const result = registry.search({ kind: testCase.kind, query: testCase.query });
      expect(result.map((entry) => entry.coordinate)).toEqual(testCase.expect.coordinates);
    });
  }
});

describe("family conformance", () => {
  for (const file of ["family_versions.yaml", "discovery.yaml"]) {
    const document = vector(file);
    const registry = new Registry(document.registry as MolhubRegistry);
    for (const c of cases(file)) {
      register(file, c.name, () => {
        let actual: unknown;
        try {
          switch (c.action) {
            case "families":
              actual = registry.families();
              break;
            case "family":
              actual = registry.family(c.family, c.head);
              break;
            case "versions":
              actual = registry.versions(c.family);
              break;
            case "compare":
              actual = registry.compare(c.left, c.right);
              break;
            case "search":
              actual = registry.search(c.filters).map((entry) => entry.coordinate);
              break;
            default:
              throw new Error(c.action);
          }
        } catch (error) {
          if (
            !(
              error instanceof InvalidCoordinate ||
              error instanceof UnknownArtifact ||
              error instanceof FamilyMismatch
            )
          )
            throw error;
          actual = { error: error.code };
        }
        expect(actual).toEqual(c.expect);
      });
    }
  }
});

describe("fallback conformance", () => {
  for (const testCase of cases("fallback.yaml")) {
    register("fallback.yaml", testCase.name, async () => {
      const root = await temporaryDirectory();
      const store = new FileStore(root);
      const key = "dataset/molcrafts/example@v1/main";
      if (testCase.cached_body_utf8) {
        const cached = store.pathFor(key);
        await store.ensureTempParent(cached);
        await writeFile(cached, testCase.cached_body_utf8, "utf8");
      }

      const resolutions: string[] = [];
      const transfers: string[] = [];
      const source: Source = {
        scheme: "mock",
        async resolve(locator) {
          const url = locator.toString();
          resolutions.push(url);
          return [{ url, filename: locator.path, size: testCase.responses[url].remote_size }];
        },
      };
      const fetcher = new Fetcher({
        sources: new Sources([source]),
        store,
        fetch: async (input) => {
          transfers.push(String(input));
          const response = testCase.responses[String(input)];
          if (response.interrupted) {
            return new Response(
              new ReadableStream({
                start(controller) {
                  controller.enqueue(new TextEncoder().encode(response.body_utf8));
                },
                pull(controller) {
                  controller.error(new Error("interrupted stream"));
                },
              }),
            );
          }
          return new Response(response.body_utf8, { status: response.status });
        },
      });

      const transfer = fetcher.fetch(testCase.locators, key, testCase.digest, testCase.size);
      if (testCase.expect.error) {
        expect(testCase.expect.error).toBe("all_locators_failed");
        await expect(transfer).rejects.toThrow(AllLocatorsFailed);
        await expect(
          new Fetcher({ store, offline: true }).fetch(testCase.locators, key),
        ).rejects.toThrow("offline_artifact");
        await expect(transfer).rejects.toMatchObject({
          reasons: testCase.locators.map((url: string) => [url, expect.any(Error)]),
        });
      } else {
        const result = await transfer;
        expect(path.relative(root, result)).toBe(
          path.join("files", "dataset", "molcrafts", "example@v1", "main"),
        );
        expect(await readFile(result)).toEqual(Buffer.from(testCase.expect.body_utf8));
      }
      const attempted = testCase.locators.slice(0, testCase.expect.network_calls);
      expect(resolutions).toEqual(testCase.expect.resolutions ?? attempted);
      expect(transfers).toHaveLength(testCase.expect.network_calls);
      expect(transfers).toEqual(testCase.expect.transfers ?? attempted);
      expect(await countFiles(path.join(root, "tmp"))).toBe(0);
      expect(await countFiles(path.join(root, "files"))).toBe(testCase.expect.files_written);
    });
  }
});

it("collects every language-neutral vector case", async () => {
  const names = (await readdir(vectorRoot)).filter((name) => name.endsWith(".yaml"));
  names.sort();
  const corpus = names.flatMap((file) => cases(file).map((item) => `${file}:${item.name}`));
  expect([...new Set(registered.map((id) => id.split(":")[0]))].sort()).toEqual(names.sort());
  checkCoverage(
    corpus,
    names.flatMap((file) => registered.filter((id) => id.startsWith(`${file}:`))),
  );
  expect(Object.keys(pinnedCounts).sort()).toEqual(names);
  for (const file of names) expect(cases(file).length, file).toBe(pinnedCounts[file]);
});

it("detects a deleted case even when every remaining case is registered", () => {
  const reduced = inventory.filter((id) => id !== "manifest.yaml:missing checkpoint");
  expect(() => checkCoverage(reduced, reduced)).toThrow();
});

it("detects a missing registration even when the complete file was read", () => {
  expect(() => checkCoverage(inventory, inventory.slice(1))).toThrow();
});

it("the runner rejects an intentionally wrong expectation", () => {
  expect(() =>
    expect(Coordinate.parse("qm9@v2").canonical).toBe("dataset:molcrafts/qm9@wrong"),
  ).toThrow();
});

async function temporaryDirectory(): Promise<string> {
  const fs = process.getBuiltinModule("node:fs/promises");
  if (!fs) throw new Error("Node fs/promises is unavailable.");
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), "molhub-conformance-"));
  temporaryDirectories.push(directory);
  return directory;
}

async function countFiles(root: string): Promise<number> {
  try {
    const entries = await readdir(root, { withFileTypes: true, recursive: true });
    return entries.filter((entry) => entry.isFile()).length;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    return 0;
  }
}

describe("snapshot aggregate conformance", () => {
  for (const item of cases("registry-snapshots.yaml")) {
    register("registry-snapshots.yaml", item.name, () => {
      const document = vector("registry.yaml").registry;
      const entries = document.entries;
      const artifacts = entries[0].artifacts;
      switch (item.name) {
        case "baseline":
          expect(new Registry(document).entries.map((e) => e.coordinate)).toEqual(
            Object.keys(vector("registry-snapshots.yaml").roles).slice(0, 2),
          );
          return;
        case "inconsistent":
          entries[0].version = "3";
          break;
        case "unordered":
          entries.reverse();
          break;
        case "duplicate":
          entries.push(entries[0]);
          break;
        case "duplicate_role":
          artifacts.push(artifacts[0]);
          break;
        case "unordered_roles":
          artifacts.push({ ...artifacts[0], role: "a" });
          break;
        case "unsafe_role":
          artifacts[0].role = "../escape";
          break;
        case "bad_locator":
          artifacts[0].locators = ["mock:// "];
          break;
        case "bad_digest":
          artifacts[0].digest = "md5:1";
          break;
        case "extra_field":
          document.unknown = true;
          break;
        default:
          if (!item.entry && !item.artifact) throw new Error(item.name);
          Object.assign(entries[0], item.entry);
          Object.assign(artifacts[0], item.artifact);
          if (!item.error) {
            expect(new Registry(document).resolve("qm9@v2").artifacts[0]?.locators).toEqual(
              item.artifact.locators,
            );
            return;
          }
      }
      expect(() => new Registry(document)).toThrow(item.error);
    });
  }
});

describe("HTTP locator admission", () => {
  const validator = new ManifestValidator();
  for (const item of cases("http-locators.yaml")) {
    register("http-locators.yaml", item.name, async () => {
      const authored = vector("manifest.yaml").cases[0].document;
      const registry = vector("registry.yaml").registry;
      for (const record of [authored, registry.entries[0]]) {
        record.artifacts[0].locators = [item.url];
      }
      const browser = new Browser({ registry });
      if (item.error) {
        await expect(browser.search()).rejects.toMatchObject({ code: item.error });
        expect(() => new Registry(registry)).toThrow(item.error);
        expect(validator.validate(authored).ok).toBe(false);
      } else {
        expect((await browser.resolve("qm9@v2")).artifacts[0]?.locators).toEqual([item.url]);
        expect(new Registry(registry).resolve("qm9@v2").artifacts[0]?.locators).toEqual([item.url]);
        expect(validator.validate(authored).ok).toBe(true);
      }
    });
  }
});

describe("project intent", () => {
  const { roles, schema_cases } = vector("project_intent.yaml");
  const lookup = (pin: string) => roles[pin];
  const schema = yaml.load(
    requireText(path.join(vectorRoot, "../../project-intent.schema.yaml")),
  ) as object;
  const validate = new Ajv2020().compile(schema);
  it("checks decoded intent against the schema", () => {
    for (const row of schema_cases) expect(validate(row.document)).toBe(row.valid);
  });
  for (const row of cases("project_intent.yaml")) {
    register("project_intent.yaml", row.name, async () => {
      let resolved: ProjectManifest;
      try {
        let project = ProjectManifest.parse(row.input);
        if ("add" in row) project = project.add(row.add, row.roles);
        if ("remove" in row) project = project.remove(row.remove);
        resolved = await project.resolve(lookup);
      } catch (error) {
        if (!(error instanceof ProjectError)) throw error;
        expect(error.code).toBe(row.expect.error);
        return;
      }
      expect(resolved.entries).toEqual(row.expect.entries);
      expect(resolved.toToml()).toBe(row.expect.toml);
      expect((await ProjectManifest.parse(resolved.toToml()).resolve(lookup)).entries).toEqual(
        resolved.entries,
      );
      expect(validate({ schema_version: 1, artifacts: resolved.entries })).toBe(true);
    });
  }
});

describe("portable project locks", () => {
  const file = "project-lock.yaml";
  const fixture = vector(file);
  const golden: string = fixture.golden;
  for (const row of cases(file)) {
    register(file, row.name, async () => {
      const original = ProjectLock.parse(golden);
      expect(original.toJson()).toBe(golden);
      let candidate = row.revision
        ? golden.replace('"source_revision":null', `"source_revision":"${row.revision}"`)
        : golden;
      if (row.old) {
        expect(candidate).toContain(row.old);
        candidate = candidate.replace(row.old, row.new);
      }
      if (row.action === "precedence") {
        const registry = new Registry(
          JSON.parse(fixture.registry_json.replaceAll(row.old, row.new)),
        );
        const intent = ProjectManifest.parse(fixture.intent.replaceAll(row.missing, "absent"));
        await expect(
          ProjectLock.resolve(intent, (pin) => registry.evidence(pin), null),
        ).rejects.toMatchObject({ code: row.error });
        return;
      }
      if (row.action === "admission") {
        const text = golden.replaceAll(row.old, row.new);
        if (row.error)
          expect(() => BrowserLock.parse(text)).toThrow(
            expect.objectContaining({ code: row.error }),
          );
        else expect(BrowserLock.parse(text).toJson()).toBe(text);
        const raw = fixture.registry_json.replaceAll(row.old, row.new);
        if (row.source_error) {
          expect(() => new Registry(JSON.parse(raw))).toThrow(
            expect.objectContaining({ code: row.source_error }),
          );
          return;
        }
        const registry = new Registry(JSON.parse(raw));
        const intent = ProjectManifest.parse(fixture.intent.replaceAll(row.old, row.new));
        const generated = ProjectLock.resolve(intent, (pin) => registry.evidence(pin), null);
        if (row.error) await expect(generated).rejects.toMatchObject({ code: row.error });
        else expect(Buffer.from((await generated).toJson())).toEqual(Buffer.from(text));
        return;
      }
      if (row.action === "interrupt") {
        const directory = await temporaryDirectory();
        const target = path.join(directory, "molhub.lock");
        await writeFile(target, golden);
        const next = golden.replace(
          '"source_revision":null',
          `"source_revision":"${"b".repeat(40)}"`,
        );
        const rename = fs.rename;
        const spy = rstest.spyOn(fs, "rename").mockImplementation(async (src, dst) => {
          if (row.after) await rename(src, dst);
          throw new Error("interrupted");
        });
        try {
          await expect(new AtomicFile(target).publish(next, false)).rejects.toMatchObject({
            code: row.error,
          });
          expect(spy).toHaveBeenCalledTimes(1);
          expect(await readFile(target)).toEqual(Buffer.from(row.after ? next : golden));
          expect(await readdir(directory)).toEqual(["molhub.lock"]);
        } finally {
          spy.mockRestore();
        }
        return;
      }
      if (row.action === "generate" || row.action === "status") {
        const registry = new Registry(JSON.parse(fixture.registry_json));
        const intent = ProjectManifest.parse(fixture.intent);
        const lookup = (pin: string) => registry.evidence(pin);
        if (row.action === "status") {
          const status = new ProjectStatus(new FileStore(await temporaryDirectory()));
          expect(await status.compare(intent, original, lookup, "a".repeat(40))).toEqual(
            fixture.status,
          );
        } else {
          const lock = await ProjectLock.resolve(intent, lookup, row.revision ?? null);
          expect(Buffer.from(lock.toJson())).toEqual(Buffer.from(candidate));
        }
        return;
      }
      if (row.action === "parse") {
        expect(() => BrowserLock.parse(candidate)).toThrow(
          expect.objectContaining({ code: row.error }),
        );
        return;
      }
      expect(row.action).toBe("transition");
      const lock = ProjectLock.parse(candidate);
      if (row.error)
        expect(() => lock.replaces(original, row.refresh)).toThrow(
          expect.objectContaining({ code: row.error }),
        );
      else expect(lock.replaces(original, row.refresh)).toBe(row.write);
    });
  }
});

describe("selected project roles", () => {
  const file = "project-sync.yaml";
  const fixture = vector(file);
  for (const example of cases(file)) {
    register(file, example.name, async () => {
      const home = await temporaryDirectory();
      const text = vector("project-lock.yaml").golden.replaceAll(
        `md5:${"a".repeat(32)}`,
        fixture.digest,
      );
      const plan = new SyncPlan(ProjectLock.parse(text), new FileStore(home));
      expect(plan.plan()).toEqual(fixture.plan);
      if (example.blocked_parent) {
        const parent = path.join(home, example.blocked_parent);
        await fs.mkdir(path.dirname(parent), { recursive: true });
        await writeFile(parent, "stale");
      }
      const expected = fixture.plan.map((row: VectorCase, i: number) => ({
        ...row,
        state: example.states[i],
      }));
      for (const [i, row] of expected.entries()) {
        const body = example.bodies[i];
        if (body === null) continue;
        const target = path.join(home, row.path);
        await fs.mkdir(path.dirname(target), { recursive: true });
        await writeFile(target, body);
      }
      expect(await plan.verify()).toEqual(expected);
      const into = path.join(home, "out");
      expect(await plan.sync({ offline: true, into })).toEqual(expected);
      for (const [i, row] of expected.entries()) {
        const copy = readFile(path.join(into, row.path.slice(6)), "utf8");
        if (row.state === "verified") expect(await copy).toBe(example.bodies[i]);
        else await expect(copy).rejects.toMatchObject({ code: "ENOENT" });
      }
    });
  }
});

describe("offline citations", () => {
  const file = "project-cite.yaml";
  for (const row of cases(file)) {
    register(file, row.name, () => {
      if (row.expect.error) {
        expect(() =>
          new ProjectCitation(row.input === null ? null : ProjectLock.parse(row.input)).render(
            row.format,
          ),
        ).toThrow(expect.objectContaining({ code: row.expect.error }));
        return;
      }
      const citation = new ProjectCitation(ProjectLock.parse(row.input));
      expect(citation.render()).toBe(row.expect.plain);
      for (const format of ["plain", "bibtex", "csl-json"])
        expect(Buffer.from(citation.render(format))).toEqual(Buffer.from(row.expect[format]));
    });
  }
});
