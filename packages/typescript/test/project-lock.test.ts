import { expect, it } from "@rstest/core";
import { ProjectLock } from "../src/browser.js";
import { canonicalJson } from "../src/project-lock.js";
import { REGISTRY } from "./fixtures.js";

it("retains inert plugin declarations and detaches views", () => {
  const coordinate = "plugin:molcrafts/example@v1";
  const profile = {
    kind: "plugin",
    host: "molhub",
    host_version: ">=1",
    entry_points: ["missingmodule:run"],
    permissions: [],
    capabilities: [],
    package: "demo",
  };
  const manifest = {
    ...REGISTRY.entries[0],
    coordinate,
    kind: "plugin",
    profile,
    artifacts: [
      {
        role: "main",
        filename: "demo.py",
        format: null,
        media_type: null,
        locators: ["zenodo://1/demo.py"],
        size: 1,
      },
    ],
  };
  const doc = {
    schema_version: 1,
    registry: { schema: "https://molcrafts.org/schema/molhub/registry/1", source_revision: null },
    artifacts: [{ coordinate, selected_roles: ["main"], manifest }],
  };
  const lock = new ProjectLock(doc);
  profile.entry_points.pop();
  lock.document.artifacts.pop();
  expect(lock.document.artifacts[0]?.manifest.profile).toMatchObject({
    entry_points: ["missingmodule:run"],
  });
  profile.entry_points.push("tool:run");
  Object.assign(profile, { post_install: "run" });
  expect(() => new ProjectLock(doc)).toThrow("unsafe_lock");
});

it("rejects invalid bytes", () => {
  for (const raw of [new Uint8Array([255]), "\ufeff{}", '{"a":1,"\\u0061":2}']) {
    expect(() => ProjectLock.parse(raw)).toThrow("invalid_lock");
  }
});

it("spells finite binary64 at fixed-point thresholds", () => {
  expect(canonicalJson([1e-7, 1e-6, -0, 1e20, 1e21, 5e-324])).toBe(
    "[1e-7,0.000001,0,100000000000000000000,1e+21,5e-324]",
  );
});
