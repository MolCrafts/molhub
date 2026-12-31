import { expect, it } from "@rstest/core";
import { Locator } from "../src/locator.js";

it("preserves the opaque source path", () => {
  const text = "zenodo://123/a.csv ";
  expect(Locator.parse(text).toString()).toBe(text);
});
