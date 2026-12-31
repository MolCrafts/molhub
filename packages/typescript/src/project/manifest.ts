import { Coordinate } from "../coordinate.js";
import { InvalidCoordinate } from "../errors.js";
import { compareCodePoints } from "../manifest.js";
import { IntentToml, ProjectError } from "./toml.js";

interface Selection {
  readonly roles: ReadonlySet<string>;
  readonly expand: boolean;
}

type Lookup = (
  pin: string,
) => Promise<readonly string[] | undefined> | readonly string[] | undefined;

/** Immutable project intent. Resolve edits against metadata before serialization. */
export class ProjectManifest {
  private constructor(
    private readonly items: ReadonlyMap<string, Selection>,
    private readonly resolved: boolean,
  ) {}

  static empty(): ProjectManifest {
    return new ProjectManifest(new Map(), true);
  }

  static pin(text: string, stored = false): string {
    let pin: Coordinate;
    try {
      pin = Coordinate.parse(text);
    } catch (error) {
      if (!(error instanceof InvalidCoordinate)) throw error;
      throw new ProjectError("invalid_coordinate", text);
    }
    const version = pin.version.toLowerCase();
    if (
      (stored && text !== pin.canonical) ||
      /\P{ASCII}/u.test(text) ||
      version === "latest" ||
      version.includes("..") ||
      version.split(".").includes("x")
    )
      throw new ProjectError("invalid_coordinate", text);
    return pin.canonical;
  }

  private static selection(pin: string, roles?: readonly string[]): Selection {
    const names = new Set(roles);
    if (roles && names.size !== roles.length) throw new ProjectError("duplicate_role", pin);
    return { roles: names, expand: roles === undefined };
  }

  /** Parse the shared TOML subset without consulting a registry. */
  static parse(text: string): ProjectManifest {
    const items = new Map<string, Selection>();
    for (const row of new IntentToml(text).read()) {
      const pin = ProjectManifest.pin(row.coordinate, true);
      if (items.has(pin)) throw new ProjectError("duplicate_coordinate", pin);
      items.set(pin, ProjectManifest.selection(pin, row.roles));
    }
    return new ProjectManifest(items, false);
  }

  private static checkRoles(roles: readonly string[]): void {
    if (!Array.isArray(roles) || !roles.length)
      throw new ProjectError("invalid_project", "Expected a nonempty array of role names.");
    for (const role of roles) {
      if (typeof role !== "string" || !role || /\p{Cs}/u.test(role))
        throw new ProjectError("invalid_project", "Invalid role name.");
    }
  }

  /** Union distinct roles. Omitting roles requests all currently declared roles. */
  add(coordinate: string, roles?: readonly string[]): ProjectManifest {
    if (roles !== undefined) ProjectManifest.checkRoles(roles);
    const pin = ProjectManifest.pin(coordinate);
    const next = ProjectManifest.selection(pin, roles);
    const items = new Map(this.items);
    const old = items.get(pin);
    items.set(
      pin,
      old
        ? { roles: new Set([...old.roles, ...next.roles]), expand: old.expand || next.expand }
        : next,
    );
    return new ProjectManifest(items, false);
  }

  /** Drop one exact pin, including a stale one. */
  remove(coordinate: string): ProjectManifest {
    const pin = ProjectManifest.pin(coordinate);
    const items = new Map(this.items);
    if (!items.delete(pin)) throw new ProjectError("entry_missing", pin);
    return new ProjectManifest(items, false);
  }

  /** Lookup returns declared names, or undefined for an absent coordinate. */
  async resolve(lookup: Lookup): Promise<ProjectManifest> {
    const items = new Map<string, Selection>();
    for (const pin of [...this.items.keys()].sort(compareCodePoints)) {
      const item = this.items.get(pin);
      if (!item) throw new ProjectError("entry_missing", pin);
      const declared = await lookup(pin);
      if (declared === undefined) throw new ProjectError("unknown_artifact", pin);
      ProjectManifest.checkRoles(declared);
      const available = new Set(declared);
      if (available.size !== declared.length)
        throw new ProjectError("invalid_project", "Duplicate registry role.");
      if ([...item.roles].some((role) => !available.has(role)))
        throw new ProjectError("unknown_role", pin);
      items.set(pin, { roles: item.expand ? available : item.roles, expand: false });
    }
    return new ProjectManifest(items, true);
  }

  /** Detached draft selections. Null means pending expansion. */
  get selections() {
    return new Map(
      [...this.items].map(
        ([pin, item]) =>
          [pin, item.expand ? null : [...item.roles].sort(compareCodePoints)] as const,
      ),
    );
  }

  get entries() {
    if (!this.resolved) throw new ProjectError("invalid_project", "Resolve the manifest first.");
    // Lexicographic UTF-8 preserves scalar order, including supplementary characters.
    return [...this.items].map(([coordinate, item]) => ({
      coordinate,
      roles: [...item.roles].sort(compareCodePoints),
    }));
  }

  toToml(): string {
    const lines = ["schema_version = 1"];
    for (const { coordinate, roles } of this.entries) {
      const names = roles.map((role) => JSON.stringify(role).replaceAll("\x7f", "\\u007f"));
      lines.push(
        "",
        "[[artifacts]]",
        `coordinate = "${coordinate}"`,
        `roles = [${names.join(", ")}]`,
      );
    }
    return `${lines.join("\n")}\n`;
  }
}
