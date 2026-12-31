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

for (const declared of [
  "main",
  2,
  false,
  null,
  [],
  [2],
  [[]],
  ["main", "main"],
  ["\ud800"],
  Array(1),
]) {
  it(`rejects malformed lookup metadata ${JSON.stringify(declared)}`, async () => {
    const draft = ProjectManifest.empty().add("qm9@v2");
    await expect(draft.resolve(() => declared as unknown as string[])).rejects.toMatchObject({
      code: "invalid_project",
    });
  });
}

it("round-trips explicit selections from async metadata", async () => {
  const lookup = async () => ["main", "exclude"];
  const resolved = await ProjectManifest.empty().add("qm9@v2").resolve(lookup);
  expect(resolved.entries).toEqual([
    { coordinate: "dataset:molcrafts/qm9@v2", roles: ["exclude", "main"] },
  ]);
  expect((await ProjectManifest.parse(resolved.toToml()).resolve(lookup)).entries).toEqual(
    resolved.entries,
  );
});

it("rejects an unpaired surrogate in edit arguments", () => {
  expect(() => ProjectManifest.empty().add("qm9@v2", ["\ud800"])).toThrow("invalid_project");
});

it("detaches pending and explicit selections", () => {
  const draft = ProjectManifest.empty().add("qm9@v2", ["main"]).add("qm9@v3");
  const view = draft.selections;
  view.get("dataset:molcrafts/qm9@v2")?.push("other");
  view.clear();
  expect([...draft.selections]).toEqual([
    ["dataset:molcrafts/qm9@v2", ["main"]],
    ["dataset:molcrafts/qm9@v3", null],
  ]);
});
