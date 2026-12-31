import { expect, it, rs } from "@rstest/core";

const { resolve, fetch } = rs.hoisted(() => ({ resolve: rs.fn(), fetch: rs.fn() }));
rs.mock("../src/node.js", () => ({
  FileStore: rs.fn(),
  Molhub: class {
    resolve = resolve;
    fetch = fetch;
  },
}));

it("prints declarative profile JSON without fetching files", async () => {
  const profile = {
    kind: "dataset",
    domains: [],
    tasks: [],
    splits: [],
    authors: [],
    roles: [],
    sample_count: 0,
  };
  const original = process.argv;
  const output = rs.spyOn(process.stdout, "write").mockReturnValue(true);
  const coordinate = "dataset:lab/example@1";
  resolve.mockResolvedValue({
    coordinate,
    title: "Example",
    profile,
    targets: { graph_level: [], atom_level: [] },
    artifacts: [{ filename: "example.xyz" }],
  });
  try {
    process.argv = ["node", "molhub-js", "info", coordinate];
    await import("../src/cli.js");
    const text = output.mock.calls.map(([chunk]) => chunk).join("");
    expect(JSON.parse(text.split("profile")[1]?.trim() ?? "")).toEqual(profile);
    expect(text).not.toContain("example.xyz");
    expect(fetch).not.toHaveBeenCalled();
    expect(resolve).toHaveBeenCalledWith(coordinate);
  } finally {
    process.argv = original;
    rs.restoreAllMocks();
  }
});
