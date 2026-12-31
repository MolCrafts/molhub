import { UnknownArtifact } from "./errors.js";
import { compareCodePoints } from "./manifest.js";

export interface FamilyVersion {
  readonly label: string;
  readonly coordinate: string;
  readonly superseded: boolean;
}

interface RankedLabel {
  label: string;
  parts: string[];
}

function numericOrder(a: RankedLabel, b: RankedLabel): number {
  for (const [index, left] of a.parts.entries()) {
    const right = b.parts[index];
    if (right === undefined) return 1;
    const order = left.length - right.length || compareCodePoints(left, right);
    if (order) return order;
  }
  return a.parts.length - b.parts.length;
}

/** A navigation head and all pins in display order. */
export class ArtifactFamily {
  readonly head: string;
  readonly head_coordinate: string;
  readonly basis: "override" | "numeric" | "fallback";
  readonly versions: FamilyVersion[];

  constructor(
    readonly family: string,
    labels: readonly string[],
    head?: string,
  ) {
    const ordered = labels
      .map((label) => ({
        label,
        parts: /^v?[0-9]+(?:\.[0-9]+)*$/.test(label)
          ? label
              .replace(/^v/, "")
              .split(".")
              .map((part) => part.replace(/^0+(?=\d)/, ""))
          : [],
      }))
      .sort((a, b) => numericOrder(a, b) || compareCodePoints(a.label, b.label));
    const maximum = ordered.at(-1);
    if (!maximum || (head !== undefined && !labels.includes(head))) {
      throw new UnknownArtifact(`${family}@${head ?? ""} is not registered.`);
    }
    this.head = head ?? maximum.label;
    this.head_coordinate = `${family}@${this.head}`;
    this.basis = head !== undefined ? "override" : maximum.parts.length ? "numeric" : "fallback";
    this.versions = ordered.map((item) => ({
      label: item.label,
      coordinate: `${family}@${item.label}`,
      superseded: item.parts.length > 0 && numericOrder(item, maximum) < 0,
    }));
  }
}
