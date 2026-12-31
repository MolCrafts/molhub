import { describe, expect, it, rs } from "@rstest/core";
import { Locator } from "../src/locator.js";
import { FigshareSource, MolhubSource, Sources, ZenodoSource } from "../src/source.js";

const file = {
  key: "ids",
  name: "ids",
  links: { self: "https://example.test/ids" },
  download_url: "https://example.test/ids",
};

for (const [Driver, url] of [
  [ZenodoSource, "zenodo://12/ids"],
  [FigshareSource, "figshare://12/v1/ids"],
] as const) {
  describe(url, () => {
    it.each([true, false])("checks only the requested file (invalid first: %s)", async (first) => {
      const good = { ...file, size: 4096.0 };
      const bad = { ...file, key: "empty.txt", name: "empty.txt", size: 0 };
      const source = new Driver("https://example.test", async () =>
        Response.json({ files: first ? [bad, good] : [good, bad] }),
      );
      const base = url.slice(0, url.lastIndexOf("/"));
      expect(await source.resolve(Locator.parse(url))).toEqual([
        { filename: "ids", url: file.download_url, size: 4096 },
      ]);
      await expect(source.resolve(Locator.parse(`${base}/empty.txt`))).rejects.toThrow(
        "positive integer",
      );
      await expect(source.resolve(Locator.parse(`${base}/missing`))).rejects.toThrow(
        'has no file "missing"',
      );
    });

    it("returns every valid entry for a whole record", async () => {
      const source = new Driver("https://example.test", async () =>
        Response.json({ files: [file, { ...file, key: "extra", name: "extra", size: 42 }] }),
      );
      const entries = await source.resolve(Locator.parse(url.slice(0, url.lastIndexOf("/"))));
      expect(entries.map((entry) => entry.filename)).toEqual(["ids", "extra"]);
    });

    it.each(["50", true, 1.5, null, 0, -1, Number.MAX_SAFE_INTEGER + 1])(
      "rejects a declared size of %s",
      async (size) => {
        const source = new Driver("https://example.test", async () =>
          Response.json({ files: [{ ...file, size }] }),
        );
        await expect(source.resolve(Locator.parse(url))).rejects.toThrow("positive integer");
      },
    );

    it("preserves a published size and accepts its omission", async () => {
      for (const entry of [file, { ...file, size: 4 }]) {
        const source = new Driver("https://example.test", async () =>
          Response.json({ files: [entry] }),
        );
        const [remote] = await source.resolve(Locator.parse(url));
        expect(remote?.size).toBe("size" in entry ? 4 : undefined);
      }
    });
  });
}

it.each([
  { base: undefined, expected: "https://hub.molcrafts.org/weights" },
  { base: "", expected: "https://hub.molcrafts.org/weights" },
  { base: "https://mirror.test", expected: "https://mirror.test/weights" },
])("selects the default MolHub mirror for %s", async ({ base, expected }) => {
  rs.stubEnv("MOLHUB_SOURCE_BASE", base);
  try {
    const locator = Locator.parse("molhub://weights");
    const explicit = new Sources([new MolhubSource("https://explicit.test")]);
    expect((await Sources.defaults().for(locator).resolve(locator))[0]?.url).toBe(expected);
    expect((await explicit.for(locator).resolve(locator))[0]?.url).toBe(
      "https://explicit.test/weights",
    );
  } finally {
    rs.unstubAllEnvs();
  }
});
