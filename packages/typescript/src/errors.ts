export class MolhubError extends Error {
  constructor(message: string) {
    super(message);
    this.name = new.target.name;
  }
}

export class InvalidCoordinate extends MolhubError {
  readonly code = "invalid_coordinate";
}
export class InvalidLocator extends MolhubError {}
export class InvalidDigest extends MolhubError {}
export class InvalidManifest extends MolhubError {
  constructor(
    message: string,
    readonly code?: "invalid_profile" | "invalid_registry" | "duplicate_role",
  ) {
    super(code ? `[${code}] ${message}` : message);
  }
}
export class UnknownArtifact extends MolhubError {
  readonly code = "unknown_artifact";
}

export class FamilyMismatch extends MolhubError {
  readonly code = "family_mismatch";
}
export class UnknownScheme extends MolhubError {}
export class BadStatus extends MolhubError {}
export class DigestMismatch extends MolhubError {}

export class AllLocatorsFailed extends MolhubError {
  readonly reasons: ReadonlyArray<readonly [string, Error]>;

  constructor(reasons: ReadonlyArray<readonly [string, Error]>) {
    const detail = reasons.map(
      ([locator, error]) => `  ${locator} -> ${error.name}: ${error.message}`,
    );
    super(
      reasons.length === 0
        ? "No locators were supplied."
        : `All ${reasons.length} locator(s) failed:\n${detail.join("\n")}`,
    );
    this.reasons = reasons;
  }
}

/** Stable registry and offline error codes shared by the CLIs. */
export class SnapshotError extends MolhubError {
  constructor(
    readonly code: string,
    detail = "",
  ) {
    super(detail ? `${code}: ${detail}` : code);
  }
}
