#!/usr/bin/env node

import { copyFile, mkdir } from "node:fs/promises";
import path from "node:path";

import {
  type ArtifactKind,
  Molhub,
  ProjectError,
  ProjectFile,
  ProjectManifest,
  UnknownArtifact,
} from "./node.js";

interface Arguments {
  readonly command: "search" | "info" | "fetch" | "init" | "add" | "remove";
  readonly roles: string[];
  readonly value: string | undefined;
  readonly registry: string | undefined;
  readonly kind: ArtifactKind | undefined;
  readonly into: string | undefined;
  readonly files: boolean;
}

const USAGE = [
  "Usage:",
  "  molhub-js init",
  "  molhub-js add <coordinate> [--role name ...] [--registry snapshot.json]",
  "  molhub-js remove <coordinate> [--registry snapshot.json]",
  "  molhub-js search [query] [--kind dataset|model|plugin] [--registry snapshot.json]",
  "  molhub-js info <coordinate> [--files] [--registry snapshot.json]",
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
    const coordinate = requiredValue(args);
    const project = new ProjectFile();
    const original = await project.read();
    const intent = ProjectManifest.parse(original);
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
    command !== "remove"
  ) {
    throw new Error(USAGE);
  }
  let value: string | undefined;
  let registry: string | undefined;
  let kind: ArtifactKind | undefined;
  let into: string | undefined;
  let files = false;
  const roles: string[] = [];
  for (let index = 1; index < argv.length; index += 1) {
    const token = argv[index];
    if (token === undefined) continue;
    if (command === "init") throw new Error(USAGE);
    if (!token.startsWith("--")) {
      if (value !== undefined) throw new Error(`Unexpected argument ${JSON.stringify(token)}.`);
      value = token;
      continue;
    }
    if (token === "--files" && command === "info") {
      files = true;
      continue;
    }
    const next = argv[index + 1];
    if (token === "--role" && command === "add" && next === "")
      throw new ProjectError("invalid_project");
    if (!next || next.startsWith("--")) throw new Error(`${token} requires a value.`);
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
  return { command, value, registry, kind, into, files, roles };
}
