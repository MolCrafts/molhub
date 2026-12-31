import { InvalidLocator } from "./errors.js";

export class Locator {
  readonly scheme: string;
  readonly path: string;

  constructor(scheme: string, path: string) {
    if (!scheme || !path) throw new InvalidLocator("A locator needs both a scheme and a path.");
    this.scheme = scheme.toLowerCase();
    this.path = path;
  }

  static parse(text: string): Locator {
    const separator = text.indexOf("://");
    if (separator <= 0 || separator === text.length - 3) {
      throw new InvalidLocator(
        `Malformed locator ${JSON.stringify(text)}; expected scheme://path.`,
      );
    }
    return new Locator(text.slice(0, separator), text.slice(separator + 3));
  }

  toString(): string {
    return `${this.scheme}://${this.path}`;
  }
}
