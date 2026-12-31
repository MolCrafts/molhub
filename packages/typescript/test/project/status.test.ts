import { expect, it } from "@rstest/core";
import type { ProjectManifest } from "../../src/project/manifest.js";
import { ProjectStatus } from "../../src/project/status.js";

it("separates unresolved expansion from observed missing pins", async () => {
  const status = new ProjectStatus({
    pathFor: () => {
      throw new Error("unexpected lookup");
    },
    root: ".",
  });
  const pin = "dataset:acme/a@1";
  const intent = { selections: new Map([[pin, null]]) } as ProjectManifest;
  await expect(status.compare(intent, null, () => ({}) as never, null)).rejects.toMatchObject({
    code: "invalid_lock",
  });
  expect(await status.compare(intent, null, null, null)).toMatchObject({
    unresolved: [pin],
    missing: [],
    lock_present: false,
    registry_available: false,
  });
  expect(await status.compare(intent, null, () => undefined, null)).toMatchObject({
    missing: [pin],
    registry_available: true,
  });
});
