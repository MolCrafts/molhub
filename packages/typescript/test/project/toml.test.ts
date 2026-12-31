import { expect, it } from "@rstest/core";
import { IntentToml } from "../../src/project/toml.js";

const prefix = "schema_version=1\r\n[[artifacts]]\r\ncoordinate='dataset:lab/a@1'\r\nroles=";
for (const value of ["'''main'''", '"\\uD800"', "1", "''", '"bad\\q"', '"a" "b"']) {
  it(`rejects invalid role ${value}`, () => {
    expect(() => new IntentToml(`${prefix}[${value}]`).read()).toThrow("invalid_project");
  });
}
it("decodes escapes, inline comments and literal strings", () => {
  expect(new IntentToml(`${prefix}[\"\\U0001F600#\\n\\u007F\", 'x\\y'] # done`).read()).toEqual([
    { coordinate: "dataset:lab/a@1", roles: ["😀#\n\x7f", "x\\y"] },
  ]);
});
