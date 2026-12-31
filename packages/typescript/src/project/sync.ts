import path from "node:path";
import { Coordinate } from "../coordinate.js";
import { Digest } from "../digest.js";
import { AllLocatorsFailed } from "../errors.js";
import { Fetcher } from "../fetcher.js";
import type { FileStore } from "../file-store.js";
import type { ParsedLock } from "../parsed-lock.js";
import { Destination } from "./materialize.js";
import { ProjectError } from "./toml.js";

interface Role {
  coordinate: string;
  role: string;
  key: string;
  locators: string[];
  digest: Digest | undefined;
  size: number | null;
}

export interface RoleResult {
  coordinate: string;
  role: string;
  path: string;
  state: string;
}

/** Detached selection in lock order. Only sync may write. */
export class SyncPlan {
  readonly #roles: Role[] = [];
  constructor(
    lock: ParsedLock,
    private readonly store: FileStore,
  ) {
    for (const { coordinate, manifest, selected_roles } of lock.document.artifacts) {
      const files = new Map(manifest.artifacts.map((file) => [file.role, file]));
      const prefix = Coordinate.parse(coordinate).cachePath;
      for (const role of selected_roles) {
        const file = files.get(role);
        if (!file) throw new ProjectError("invalid_lock");
        this.#roles.push({
          coordinate,
          role,
          key: `${prefix}/${role}`,
          locators: file.locators,
          digest: file.digest ? Digest.parse(file.digest) : undefined,
          size: file.size,
        });
      }
    }
  }

  plan(): RoleResult[] {
    return this.#roles.map(({ coordinate, role, key }) => ({
      coordinate,
      role,
      path: `files/${key}`,
      state: "planned",
    }));
  }

  private async preflight(into: string | undefined, online: boolean) {
    if (online) await Destination.check(path.join(this.store.root, "tmp"), true);
    if (into !== undefined) {
      if (!into || into.split(path.sep).includes(".."))
        throw new ProjectError("unsafe_destination");
      await Destination.check(into, true);
      const target = path.resolve(into).normalize("NFC").toUpperCase().toLowerCase();
      for (const reserved of ["files", "tmp"]) {
        const base = path
          .join(this.store.root, reserved)
          .normalize("NFC")
          .toUpperCase()
          .toLowerCase();
        if (target === base || target.startsWith(base + path.sep))
          throw new ProjectError("unsafe_destination");
      }
    }
    for (const { key } of this.#roles) {
      const file = this.store.pathFor(key);
      if (file !== path.join(this.store.root, "files", key))
        throw new ProjectError("unsafe_destination");
      await Destination.check(file);
      if (into !== undefined) await Destination.check(path.join(into, key));
    }
  }

  /** Inspect every role without registry access, downloads or writes. */
  verify() {
    return this.execute();
  }

  /** Report each completion immediately, return all results in plan order. */
  sync(
    options: {
      offline?: boolean;
      into?: string;
      fetcher?: Fetcher;
      progress?: (result: RoleResult) => void;
    } = {},
  ) {
    const offline =
      options.offline || options.fetcher?.offline || process.env.MOLHUB_OFFLINE === "1";
    const fetcher = offline ? undefined : (options.fetcher ?? new Fetcher({ store: this.store }));
    if (fetcher && fetcher.store.root !== this.store.root)
      throw new ProjectError("unsafe_destination");
    return this.execute(fetcher, options.into, options.progress);
  }

  private async execute(fetcher?: Fetcher, into?: string, progress?: (result: RoleResult) => void) {
    await this.preflight(into, !!fetcher);
    const results = this.plan();
    const queue = this.#roles.entries();
    const work = async () => {
      for (const [i, { key, digest, size, locators }] of queue) {
        const result = results[i];
        if (!result) throw new ProjectError("invalid_lock");
        const file = this.store.pathFor(key);
        try {
          if (fetcher) {
            await fetcher.fetch(locators, key, digest?.toString(), size);
            result.state = "verified";
          } else result.state = await Fetcher.verify(file, digest, size);
          if (result.state === "verified" && into !== undefined)
            result.state = await new Destination(path.join(into, key)).copy(file, digest, size);
        } catch (error) {
          result.state =
            error instanceof AllLocatorsFailed ? "all_locators_failed" : "project_io_error";
        }
        progress?.({ ...result });
      }
    };
    await Promise.all(Array.from({ length: Math.min(4, results.length) }, work));
    return results;
  }
}
