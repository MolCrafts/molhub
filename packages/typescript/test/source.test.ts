import { describe, expect, it } from "@rstest/core";
import { Locator } from "../src/locator.js";
import { FigshareSource, ZenodoSource } from "../src/source.js";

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
    it.each(["50", true, 1.5, null, 0, -1])("rejects a declared size of %s", async (size) => {
      const source = new Driver("https://example.test", async () =>
        Response.json({ files: [{ ...file, size }] }),
      );
      await expect(source.resolve(Locator.parse(url))).rejects.toThrow("positive integer");
    });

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
