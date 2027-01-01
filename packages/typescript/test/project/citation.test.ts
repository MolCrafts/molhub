import { expect, it } from "@rstest/core";
import type { LockDocument } from "../../src/parsed-lock.js";
import { ProjectCitation } from "../../src/project/citation.js";

it("detaches evidence and folds only ASCII in DOI groups", () => {
  const artifacts = ["É", "é", "É"].map((suffix, i) => ({
    coordinate: `dataset:lab/a@${i}`,
    manifest: {
      title: "水\u2028line",
      kind: "dataset",
      version: String(i),
      doi: `10.1234/${suffix}`,
    },
  }));
  const document = {
    registry: { source_revision: null },
    artifacts: [...artifacts].reverse(),
  } as LockDocument;
  const citation = new ProjectCitation({ document });
  for (const pin of artifacts) pin.manifest.title = "changed";
  const records = JSON.parse(citation.render("csl-json"));
  expect(records.map((row: { DOI: string }) => row.DOI)).toEqual(["10.1234/É", "10.1234/é"]);
  expect(records[0].title).toBe("水 line");
  expect(records[0].note).toContain("dataset:lab/a@2");
  expect(records[0].note).not.toContain("dataset:lab/a@1");
});

it("requires a lock", () => {
  expect(() => new ProjectCitation(null)).toThrow(/^missing_lock$/);
});
