#!/usr/bin/env node

import { copyFile, mkdir } from "node:fs/promises";
import path from "node:path";

import {
  type ArtifactKind,
  FamilyMismatch,
  InvalidCoordinate,
  Molhub,
  ProjectError,
  ProjectFile,
  ProjectManifest,
  UnknownArtifact,
} from "./node.js";

type Arguments = (
  | { readonly command: "compare"; readonly value: string; readonly right: string }
  | {
      readonly command: "search" | "info" | "fetch" | "versions" | "init" | "add" | "remove";
      readonly value: string | undefined;
    }
) & {
  readonly roles: string[];
  readonly json: boolean;
  readonly registry: string | undefined;
  readonly kind: ArtifactKind | undefined;
  readonly into: string | undefined;
  readonly files: boolean;
};

const USAGE = [
  "Usage:",
  "  molhub-js init",
  "  molhub-js add <coordinate> [--role name ...] [--registry snapshot.json]",
  "  molhub-js remove <coordinate> [--registry snapshot.json]",
  "  molhub-js versions [kind:namespace/name] [--json] [--registry snapshot.json]",
  "  molhub-js compare <left@version> <right@version> [--json] [--registry snapshot.json]",
  "  molhub-js search [query] [--kind dataset|model|plugin] [--registry snapshot.json]",
  "  molhub-js info <coordinate> [--files] [--registry snapshot.json]",
  "    Use @version. Profiles print as JSON without fetching files.",
  "  molhub-js fetch <coordinate> [--into path] [--registry snapshot.json]",
].join("\n");

try {
  const args = parseArguments(process.argv.slice(2));
  let client: Molhub | undefined;
  const hub = () => {
    client ??= new Molhub(args.registry ? { registry: args.registry } : {});
    return client;
  };
  if (args.command === "init") {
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
        return (await hub().resolve(pin)).artifacts.map((artifact) => artifact.role);
      } catch (error) {
        if (error instanceof UnknownArtifact) return undefined;
        throw new ProjectError("project_io_error", String(error));
      }
    });
    await project.write(resolved, original);
  } else if (args.command === "versions") {
    if (args.value === undefined) {
      const groups = await hub().families();
      if (args.json) console.log(JSON.stringify(groups));
      else for (const group of groups) console.log(`${group.head_coordinate}  (${group.basis})`);
    } else {
      const group = await hub().family(args.value);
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
    const diff = await hub().compare(args.value, args.right);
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
    const entries = await hub().search({
      ...(args.value ? { query: args.value } : {}),
      ...(args.kind ? { kind: args.kind } : {}),
    });
    if (entries.length === 0) throw new Error("No artifacts matched.");
    const width = Math.max(...entries.map((entry) => entry.coordinate.length));
    for (const entry of entries) {
      const license = entry.license ? `  ${entry.license}` : "";
      process.stdout.write(`${entry.coordinate.padEnd(width)}  ${entry.title}${license}\n`);
    }
  } else if (args.command === "info") {
    const entry = await hub().resolve(requiredValue(args));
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
    const entry = await hub().resolve(coordinate);
    const files = await hub().fetch(coordinate);
    for (const [role, source] of Object.entries(files)) {
      let destination = source;
      if (args.into) {
        await mkdir(args.into, { recursive: true });
        const artifact = entry.artifacts.find((candidate) => candidate.role === role);
        if (!artifact) throw new Error(`${entry.coordinate} does not declare role ${role}.`);
        destination = path.join(args.into, artifact.filename);
        await copyFile(source, destination);
      }
      process.stdout.write(`${role}\t${destination}\n`);
    }
  }
} catch (error) {
  if (
    process.argv.includes("--json") &&
    (error instanceof InvalidCoordinate ||
      error instanceof UnknownArtifact ||
      error instanceof FamilyMismatch)
  ) {
    console.error(JSON.stringify({ error: error.code }));
  } else
    process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n\n${USAGE}\n`);
  process.exitCode = 1;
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
  const command = argv[0];
  if (
    command !== "search" &&
    command !== "info" &&
    command !== "fetch" &&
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
  let kind: ArtifactKind | undefined;
  let into: string | undefined;
  let right: string | undefined;
  let json = false;
  let files = false;
  const roles: string[] = [];
  for (let index = 1; index < argv.length; index += 1) {
    const token = argv[index];
    if (token === undefined) continue;
    if (command === "init") throw new Error(USAGE);
    if (token === "--json" && (command === "versions" || command === "compare")) {
      json = true;
      continue;
    }
    if (!token.startsWith("--")) {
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
    const next = argv[index + 1];
    if (next === undefined || next.startsWith("--") || (next === "" && token !== "--role"))
      throw new Error(`${token} requires a value.`);
    index += 1;
    if (token === "--registry") registry = next;
    else if (token === "--role" && command === "add") roles.push(next);
    else if (token === "--kind" && command === "search") {
      if (next !== "dataset" && next !== "model" && next !== "plugin") {
        throw new Error(`Unknown artifact kind ${JSON.stringify(next)}.`);
      }
      kind = next;
    } else if (token === "--into" && command === "fetch") into = next;
    else throw new Error(`Unknown option ${token} for ${command}.`);
  }
  const options = { json, registry, kind, into, files, roles };
  if (command === "compare") {
    if (value === undefined || right === undefined)
      throw new Error("compare requires two coordinates.");
    return { command, value, right, ...options };
  }
  return { command, value, ...options };
}
