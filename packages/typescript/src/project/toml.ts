import { MolhubError } from "../errors.js";

export class ProjectError extends MolhubError {
  constructor(
    readonly code: string,
    detail = "",
  ) {
    super(detail ? `${code}: ${detail}` : code);
  }
}

interface Table {
  coordinate?: string;
  roles?: string[];
}

/** Reader for the closed, line-oriented product-10 TOML profile. */
export class IntentToml {
  private offset = 0;
  private readonly source: string;

  constructor(text: string) {
    this.source = `${text.replaceAll("\r\n", "\n")}\n`;
    for (const char of this.source) {
      if ((char < " " && char !== "\t" && char !== "\n") || char === "\x7f" || /\p{Cs}/u.test(char))
        this.invalid();
    }
  }

  private invalid(): never {
    throw new ProjectError("invalid_project", `Invalid intent near offset ${this.offset}`);
  }

  private take(pattern: RegExp): string | undefined {
    pattern.lastIndex = this.offset;
    const token = pattern.exec(this.source);
    if (!token) return undefined;
    this.offset = pattern.lastIndex;
    return token[0];
  }

  private space(): void {
    this.take(/[ \t]*(?:#[^\n]*)?/y);
  }

  private lines(): void {
    this.space();
    while (this.take(/\n/y)) this.space();
  }

  private string(): string {
    const literal = this.take(/'[^'\n]*'/y);
    if (literal) return literal.slice(1, -1);
    const basic = this.take(/"(?:[^"\\\n]|\\(?:[btnfr"\\]|u[\da-fA-F]{4}|U[\da-fA-F]{8}))*"/y);
    if (!basic) this.invalid();
    return basic.slice(1, -1).replace(/\\(?:u[\da-fA-F]{4}|U[\da-fA-F]{8}|.)/g, (sequence) => {
      if (sequence.length === 2) return JSON.parse(`"${sequence}"`) as string;
      const point = Number.parseInt(sequence.slice(2), 16);
      if (point > 0x10ffff || (point >= 0xd800 && point <= 0xdfff)) this.invalid();
      return String.fromCodePoint(point);
    });
  }

  private array(): string[] {
    if (!this.take(/\[/y)) this.invalid();
    this.lines();
    const roles: string[] = [];
    while (!this.take(/\]/y)) {
      const role = this.string();
      if (!role) this.invalid();
      roles.push(role);
      this.lines();
      if (!this.take(/,/y)) {
        if (!this.take(/\]/y)) this.invalid();
        break;
      }
      this.lines();
    }
    if (!roles.length) this.invalid();
    return roles;
  }

  read(): (Table & { coordinate: string })[] {
    this.lines();
    if (!this.take(/schema_version[ \t]*=[ \t]*1/y)) this.invalid();
    const rows: Table[] = [];
    let row: Table | undefined;
    for (;;) {
      this.space();
      if (!this.take(/\n/y)) this.invalid();
      this.lines();
      if (this.offset === this.source.length) break;
      if (this.take(/\[\[[ \t]*artifacts[ \t]*\]\]/y)) {
        row = {};
        rows.push(row);
      } else if (row && row.coordinate === undefined && this.take(/coordinate[ \t]*=[ \t]*/y)) {
        row.coordinate = this.string();
      } else if (row && !row.roles && this.take(/roles[ \t]*=[ \t]*/y)) {
        row.roles = this.array();
      } else this.invalid();
    }
    return rows.map((row) => ({ ...row, coordinate: row.coordinate ?? this.invalid() }));
  }
}
