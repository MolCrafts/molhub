import { expect, it } from "@rstest/core";
import { ProjectManifest } from "../../src/project/manifest.js";

it("freezes role expansion and resolves distinct retained pins once", async () => {
  const draft = ProjectManifest.empty().add("qm9@v1").add("qm9@v2").remove("qm9@v1");
  expect(() => draft.toToml()).toThrow("invalid_project");
  const seen: string[] = [];
  const resolved = await draft.resolve((pin) => {
    seen.push(pin);
    return ["main"];
  });
  expect(seen).toEqual(["dataset:molcrafts/qm9@v2"]);
  const edited = ProjectManifest.parse(resolved.toToml()).add("qm9@v2", ["main"]);
  expect((await edited.resolve(() => ["main", "later"])).entries).toEqual([
    { coordinate: "dataset:molcrafts/qm9@v2", roles: ["main"] },
  ]);
});

it("rejects an empty registry role before writing", async () => {
  await expect(
    ProjectManifest.empty()
      .add("qm9@v2")
      .resolve(() => [""]),
  ).rejects.toThrow("invalid_project");
});
