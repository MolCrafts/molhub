import { compareCodePoints } from "../manifest.js";
import { canonicalJson, type LockDocument } from "../parsed-lock.js";
import type { ProjectLock } from "../project-lock.js";
import { ProjectError } from "./toml.js";

type Pin = LockDocument["artifacts"][number];
type Citation = Readonly<
  {
    id: string;
    type: "dataset" | "software";
    title: string;
    version: string;
    note: string;
  } & ({ DOI: string } | { URL: string })
>;

// BibTeX counts braces even when preceded by a backslash.
const tex: Record<string, string> = {
  "{": "\\textbraceleft{}",
  "}": "\\textbraceright{}",
  "\\": "\\textbackslash{}",
  "~": "\\textasciitilde{}",
  "^": "\\textasciicircum{}",
};

/** Group admitted project evidence by DOI without looking up any sources. */
export class ProjectCitation {
  readonly #records: readonly Citation[];

  constructor(lock: Pick<ProjectLock, "document"> | null) {
    if (!lock) throw new ProjectError("missing_lock");
    const { registry, artifacts } = lock.document;
    const groups = new Map<string, { pin: Pin; title: string }[]>();
    for (const pin of [...artifacts].sort((a, b) =>
      compareCodePoints(a.coordinate, b.coordinate),
    )) {
      const key = pin.manifest.doi?.replace(/[A-Z]/g, (c) => c.toLowerCase()) ?? pin.coordinate;
      const title = pin.manifest.title.replace(/\r\n|[\r\n\v\f\u0085\u2028\u2029]/gu, " ");
      const group = groups.get(key) ?? [];
      group.push({ pin, title });
      groups.set(key, group);
    }
    this.#records = Array.from(groups.values(), (group, index): Citation => {
      const first = group[0];
      if (!first) throw new ProjectError("invalid_lock");
      const { manifest, selected_roles } = first.pin;
      const notes = group.map(
        ({ pin, title }) => `${title} (${pin.coordinate}, version ${pin.manifest.version})`,
      );
      notes.push(`Source revision: ${registry.source_revision ?? "unavailable"}`);
      let link: { DOI: string } | { URL: string };
      if (manifest.doi === null) {
        // Admission guarantees scalar-sorted selected roles and nonempty locator lists.
        const locator = manifest.artifacts.find((file) => file.role === selected_roles[0])
          ?.locators[0];
        if (!locator) throw new ProjectError("invalid_lock");
        link = { URL: locator };
        notes.push("Access via declared upstream locator");
      } else {
        link = { DOI: manifest.doi };
      }
      return {
        id: `molhub${index + 1}`,
        type: manifest.kind === "dataset" ? "dataset" : "software",
        title: first.title,
        version: manifest.version,
        note: notes.join(" | "),
        ...link,
      };
    });
  }

  /** Return plain, bibtex or csl-json text including one final LF. */
  render(format = "plain"): string {
    if (format === "csl-json") return `${canonicalJson(this.#records)}\n`;
    if (format !== "plain" && format !== "bibtex") throw new ProjectError("invalid_format");
    const records = this.#records.map((record) => {
      const fields: [string, string][] = [
        ["Title", record.title],
        ["Version", record.version],
        "DOI" in record ? ["DOI", record.DOI] : ["URL", record.URL],
        ["Note", record.note],
      ];
      if (format === "plain") return fields.map(([key, value]) => `${key}: ${value}`).join("\n");
      const body = fields
        .map(([key, value]) => {
          const escaped = value.replace(/[#$%&_{}\\~^]/g, (c) => tex[c] ?? `\\${c}`);
          return `  ${key.toLowerCase()} = {${escaped}}`;
        })
        .join(",\n");
      return `@misc{${record.id},\n${body}\n}`;
    });
    return `${records.join("\n\n")}\n`;
  }
}
