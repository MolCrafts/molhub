#!/usr/bin/env node

import { copyFile, mkdir, rename, rm } from "node:fs/promises";
import path from "node:path";

import {
  AllLocatorsFailed,
  FamilyMismatch,
  FileStore,
  InvalidCoordinate,
  InvalidManifest,
  Molhub,
  ProjectCitation,
  ProjectError,
  ProjectFile,
  ProjectLocker,
  ProjectManifest,
  type SearchQuery,
  SnapshotError,
  SyncPlan,
  UnknownArtifact,
} from "./node.js";

type Arguments = (
  | {
      readonly command: "compare";
      readonly value: string;
      readonly right: string;
    }
  | {
      readonly command:
        | "search"
        | "info"
        | "fetch"
        | "versions"
        | "registry"
        | "cite"
        | "sync"
        | "verify"
        | "lock"
        | "status"
        | "init"
        | "add"
        | "remove";
      readonly value: string | undefined;
    }
) & {
  readonly roles: string[];
  readonly json: boolean;
  readonly action: string | undefined;
  readonly revision: string | undefined;
  readonly home: string | undefined;
  readonly refresh: boolean;
  readonly check: boolean;
  readonly offline: boolean;
  readonly registry: string | undefined;
  readonly filters: SearchQuery;
  readonly into: string | undefined;
  readonly files: boolean;
};

const USAGE = [
  "Usage (all commands accept --offline and --home path):",
  "  molhub-js sync [--offline] [--into directory] [--json]  (fetch or copy verified locked roles)",
  "  molhub-js verify [--json]  (check locked files offline)",
  "  molhub-js cite [--format plain|bibtex|csl-json]  (offline from molhub.lock, default plain)",
  "  molhub-js lock [--refresh] [--registry source] [--json]  (record immutable evidence)",
  "  molhub-js status [--registry source] [--json]  (offline project and cache differences)",
  "  molhub-js registry status [--check]",
  "  molhub-js registry update [--revision commit]  (requires MOLHUB_REGISTRY_ORIGIN, identity encoding)",
  "  molhub-js registry rollback <commit>",
  "  molhub-js init",
  "  molhub-js add <coordinate> [--role name ...] [--registry snapshot.json]",
  "  molhub-js remove <coordinate> [--registry snapshot.json]",
  "  molhub-js versions [kind:namespace/name] [--json] [--registry snapshot.json]",
  "  molhub-js compare <left@version> <right@version> [--json] [--registry snapshot.json]",
  "  molhub-js search [query] [--kind dataset|model|plugin] [--registry snapshot.json] [--json]",
  "    Search text includes profile strings. --json emits pinned coordinates.",
  "    [--namespace name] [--license label] [--source scheme] [--format format]",
  "    [--inspectable direct|derived|unsupported] [--target name [--scope graph|atom]] [--versions all|head]",
  "  molhub-js info <coordinate> [--files] [--registry snapshot.json]",
  "    Use @version. Profiles print as JSON without fetching files.",
  "  molhub-js fetch <coordinate> [--into path] [--registry snapshot.json]",
].join("\n");

if (process.argv.slice(2).includes("--help")) {
  process.stdout.write(`${USAGE}\n`);
  process.exit(0);
}

try {
  await execute(parseArguments(process.argv.slice(2)));
} catch (error) {
  if (
    process.argv.includes("--json") &&
    (error instanceof ProjectError ||
      error instanceof SnapshotError ||
      error instanceof InvalidManifest ||
      error instanceof InvalidCoordinate ||
      error instanceof UnknownArtifact ||
      error instanceof FamilyMismatch)
  ) {
    console.error(JSON.stringify({ error: error.code }));
  } else {
    if (error instanceof AllLocatorsFailed) process.stderr.write("all_locators_failed: ");
    if (error instanceof InvalidCoordinate) process.stderr.write("invalid_coordinate: ");
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n\n${USAGE}\n`);
  }
  process.exitCode = 1;
}

async function execute(args: Arguments) {
  if (args.command === "cite") {
    const citation = new ProjectCitation(await new ProjectLocker().read());
    process.stdout.write(citation.render(args.value));
    return;
  }
  const store = new FileStore(args.home);
  const hub = new Molhub({
    store,
    offline: args.offline,
    ...(args.registry !== undefined ? { registry: args.registry } : {}),
  });
  if (args.command === "sync" || args.command === "verify") {
    const lock = await new ProjectLocker().read();
    if (!lock) throw new ProjectError("lock_missing");
    const plan = new SyncPlan(lock, store);
    const results =
      args.command === "verify"
        ? await plan.verify()
        : await plan.sync({
            offline: args.offline,
            ...(args.into !== undefined ? { into: args.into } : {}),
            progress: ({ coordinate, role, state }) => {
              if (!args.json) console.error(`${coordinate} ${role} ${state}`);
            },
          });
    console.log(JSON.stringify(results));
    if (results.some((row) => row.state !== "verified")) process.exitCode = 1;
  } else if (args.command === "registry") {
    let status: Awaited<ReturnType<typeof hub.snapshots.status>>;
    if (args.action === "status" && !args.value)
      status = await hub.snapshots.status({ check: args.check });
    else if (args.action === "update" && !args.value)
      status = await hub.snapshots.update(args.revision);
    else if (args.action === "rollback" && args.value)
      status = await hub.snapshots.rollback(args.value);
    else throw new Error(USAGE);
    process.stdout.write(`${JSON.stringify(status)}\n`);
  } else if (args.command === "lock") {
    const result = await new ProjectLocker().lock(hub.snapshots, { refresh: args.refresh });
    if (args.json) process.stdout.write(result.toJson());
  } else if (args.command === "status") {
    console.log(JSON.stringify(await new ProjectLocker().status(hub.snapshots, store)));
  } else if (args.command === "init") {
    await new ProjectFile().init();
  } else if (args.command === "add" || args.command === "remove") {
    const project = new ProjectFile();
    const original = await project.read();
    const intent = ProjectManifest.parse(original);
    const coordinate = requiredValue(args);
    const edited =
      args.command === "add"
        ? intent.add(coordinate, args.roles.length ? args.roles : undefined)
        : intent.remove(coordinate);
    const resolved = await edited.resolve(async (pin) => {
      try {
        return (await hub.resolve(pin)).artifacts.map((artifact) => artifact.role);
      } catch (error) {
        if (error instanceof UnknownArtifact) throw error;
        throw new ProjectError("project_io_error", String(error));
      }
    });
    await project.write(resolved, original);
  } else if (args.command === "versions") {
    if (args.value === undefined) {
      const groups = await hub.families();
      if (args.json) console.log(JSON.stringify(groups));
      else for (const group of groups) console.log(`${group.head_coordinate}  (${group.basis})`);
    } else {
      const group = await hub.family(args.value);
      if (args.json) console.log(JSON.stringify(group));
      else if (!group) console.log("No versions registered.");
      else
        for (const pin of group.versions) {
          const state =
            pin.label === group.head ? `head (${group.basis})` : pin.superseded ? "superseded" : "";
          console.log(`${pin.coordinate}  ${state}`.trimEnd());
        }
    }
  } else if (args.command === "compare") {
    const diff = await hub.compare(args.value, args.right);
    if (args.json) console.log(JSON.stringify(diff));
    else {
      console.log(`${diff.left} -> ${diff.right}`);
      for (const change of diff.changes) {
        console.log(
          `${change.operation} ${change.path.join(" / ")}  ${JSON.stringify(change.before)} -> ${JSON.stringify(change.after)}`,
        );
      }
    }
  } else if (args.command === "search") {
    const entries = await hub.search({
      ...(args.value ? { query: args.value } : {}),
      ...args.filters,
    });
    if (args.json) {
      console.log(JSON.stringify(entries.map((entry) => entry.coordinate)));
    } else {
      if (entries.length === 0) throw new Error("No artifacts matched.");
      const width = Math.max(...entries.map((entry) => entry.coordinate.length));
      for (const entry of entries) {
        const license = entry.license ? `  ${entry.license}` : "";
        process.stdout.write(`${entry.coordinate.padEnd(width)}  ${entry.title}${license}\n`);
      }
    }
  } else if (args.command === "info") {
    const entry = await hub.resolve(requiredValue(args));
    process.stdout.write(`${entry.coordinate}\n`);
    field("title", entry.title);
    field("about", entry.description);
    field("license", entry.license);
    field("doi", entry.doi);
    field("graph", entry.targets.graph_level.join(", "));
    field("atom", entry.targets.atom_level.join(", "));
    if (entry.profile) {
      field(
        "profile",
        JSON.stringify(entry.profile, (_, value) =>
          value && typeof value === "object" && !Array.isArray(value)
            ? Object.fromEntries(
                Object.keys(value)
                  .sort()
                  .map((key) => [key, value[key]]),
              )
            : value,
        ),
      );
    }
    // File-level detail stays behind --files, mirroring the Python CLI: what
    // a dataset IS leads; which shards carry it is plumbing on request.
    for (const artifact of args.files ? entry.artifacts : []) {
      const size = artifact.size ? `  ${artifact.size} B` : "";
      process.stdout.write(`  [${artifact.role}] ${artifact.filename}${size}\n`);
      if (artifact.format) process.stdout.write(`    format: ${artifact.format}\n`);
      if (artifact.media_type) process.stdout.write(`    media-type: ${artifact.media_type}\n`);
      if (artifact.digest) process.stdout.write(`    ${artifact.digest}\n`);
      for (const locator of artifact.locators) process.stdout.write(`    - ${locator}\n`);
    }
  } else {
    const coordinate = requiredValue(args);
    const entry = await hub.resolve(coordinate);
    const files = await hub.fetch(coordinate);
    for (const [role, source] of Object.entries(files)) {
      let destination = source;
      if (args.into) {
        await mkdir(args.into, { recursive: true });
        const artifact = entry.artifacts.find((candidate) => candidate.role === role);
        if (!artifact) throw new Error(`${entry.coordinate} does not declare role ${role}.`);
        const filename = artifact.filename;
        if (
          !filename ||
          [".", ".."].includes(filename) ||
          filename.includes("/") ||
          filename.includes("\\") ||
          filename.includes("\0")
        )
          throw new SnapshotError("invalid_registry", "Unsafe filename");
        destination = path.join(args.into, filename);
        const temp = path.join(args.into, crypto.randomUUID());
        try {
          await copyFile(source, temp);
          await rename(temp, destination);
        } finally {
          await rm(temp, { force: true });
        }
      }
      process.stdout.write(`${role}\t${destination}\n`);
    }
  }
}

function field(label: string, value: string | null): void {
  if (value) process.stdout.write(`  ${label.padEnd(10)} ${value}\n`);
}

function requiredValue(args: Arguments): string {
  if (args.value === "" && (args.command === "add" || args.command === "remove"))
    throw new ProjectError("invalid_coordinate");
  if (!args.value) throw new Error(`${args.command} requires a coordinate.`);
  return args.value;
}

function parseArguments(argv: readonly string[]): Arguments {
  let index = 0;
  while (argv[index] === "--offline") index += 1;
  let offline = index > 0;
  const command = argv[index++];
  let action: string | undefined;
  let revision: string | undefined;
  let home: string | undefined;
  let refresh = false;
  let check = false;
  if (
    command !== "registry" &&
    command !== "search" &&
    command !== "info" &&
    command !== "fetch" &&
    command !== "cite" &&
    command !== "sync" &&
    command !== "verify" &&
    command !== "lock" &&
    command !== "status" &&
    command !== "init" &&
    command !== "add" &&
    command !== "remove" &&
    command !== "versions" &&
    command !== "compare"
  ) {
    throw new Error(USAGE);
  }
  let value: string | undefined;
  let registry: string | undefined;
  const filters: { -readonly [K in keyof SearchQuery]: SearchQuery[K] } = {};
  let into: string | undefined;
  let right: string | undefined;
  let json = false;
  let files = false;
  const roles: string[] = [];
  for (; index < argv.length; index += 1) {
    const token = argv[index];
    if (token === undefined) continue;
    // Keep flags in place so a value-taking option sees its immediate neighbour.
    if (token === "--offline") {
      offline = true;
      continue;
    }
    if (command === "registry" && action === undefined) {
      action = token;
      continue;
    }
    if (command === "init") throw new Error(USAGE);
    if (command === "lock" && token === "--refresh") {
      refresh = true;
      continue;
    }
    if (
      token === "--json" &&
      (command === "sync" ||
        command === "verify" ||
        command === "lock" ||
        command === "status" ||
        command === "search" ||
        command === "versions" ||
        command === "compare")
    ) {
      json = true;
      continue;
    }
    if (!token.startsWith("--")) {
      if (["cite", "sync", "verify", "lock", "status"].includes(command)) throw new Error(USAGE);
      if (command === "compare" && value !== undefined && right === undefined) {
        right = token;
        continue;
      }
      if (value !== undefined) throw new Error(`Unexpected argument ${JSON.stringify(token)}.`);
      value = token;
      continue;
    }
    if (token === "--files" && command === "info") {
      files = true;
      continue;
    }
    if (token === "--check" && action === "status") {
      check = true;
      continue;
    }
    const next = argv[index + 1];
    if (next === undefined || next.startsWith("--")) throw new Error(`${token} requires a value.`);
    index += 1;
    if (command === "cite" && token === "--format") {
      value = next;
      continue;
    }
    const key = token.slice(2);
    if (
      command === "search" &&
      (key === "namespace" ||
        key === "license" ||
        key === "format" ||
        key === "target" ||
        key === "source")
    ) {
      filters[key] = next;
      continue;
    }
    if (command === "sync" && token === "--into" && next === "")
      throw new ProjectError("unsafe_destination");
    if (next === "" && token !== "--role") throw new Error(`${token} requires a value.`);
    if (token === "--revision" && action === "update") revision = next;
    else if (token === "--home") home = next;
    else if (token === "--registry" && !["cite", "sync", "verify"].includes(command))
      registry = next;
    else if (token === "--role" && command === "add") roles.push(next);
    else if (command === "search") {
      if (key === "kind") {
        if (next !== "dataset" && next !== "model" && next !== "plugin")
          throw new Error(`Unknown artifact kind ${JSON.stringify(next)}.`);
        filters.kind = next;
      } else if (key === "versions" && (next === "all" || next === "head")) filters.versions = next;
      else if (key === "scope" && (next === "atom" || next === "graph")) filters.scope = next;
      else if (
        key === "inspectable" &&
        (next === "direct" || next === "derived" || next === "unsupported")
      )
        filters.inspectable = next;
      else throw new Error(`Invalid search option ${token} ${next}.`);
    } else if (token === "--into" && (command === "fetch" || command === "sync")) into = next;
    else throw new Error(`Unknown option ${token} for ${command}.`);
  }
  const options = {
    action,
    revision,
    home,
    check,
    refresh,
    offline,
    json,
    registry,
    filters,
    into,
    files,
    roles,
  };
  if (command === "compare") {
    if (value === undefined || right === undefined)
      throw new Error("compare requires two coordinates.");
    return { command, value, right, ...options };
  }
  return { command, value, ...options };
}
