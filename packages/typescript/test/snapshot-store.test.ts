import { expect, it, rs } from "@rstest/core";
import { InvalidManifest, SnapshotError } from "../src/errors.js";
import { RegistryJson } from "../src/registry-json.js";
import { SnapshotStore } from "../src/snapshot-store.js";

for (const [code, expected] of [
  ["invalid_profile", "invalid_profile"],
  [undefined, "invalid_registry"],
] as const) {
  it(`translates manifest code ${code} independently of diagnostic text`, () => {
    const parse = rs.spyOn(RegistryJson, "parse").mockImplementation(() => {
      throw new InvalidManifest("/entries/0/profile", code);
    });
    try {
      SnapshotStore.parse(new Uint8Array());
    } catch (error) {
      expect(error).toBeInstanceOf(SnapshotError);
      expect(error).toMatchObject({
        code: expected,
        message: expect.stringContaining("/entries/0/profile"),
      });
      return;
    } finally {
      parse.mockRestore();
    }
    throw new Error("Expected snapshot rejection.");
  });
}
