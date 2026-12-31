import { expect, it } from "@rstest/core";
import { InvalidManifest } from "../src/errors.js";
import { BoundedJsonReader } from "../src/json-response.js";
import { RegistryJson } from "../src/registry-json.js";

const encoder = new TextEncoder();

function streamed(...chunks: Uint8Array[]): Response {
  return new Response(
    new ReadableStream({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(chunk);
        controller.close();
      },
    }),
  );
}

it("checks decoded keys in each object before parsing local and streamed JSON", async () => {
  for (const text of [
    '{"entries":[],"entries":[]}',
    '{"entries":[{"role":"x","r\\u006fle" \n : "y"}]}',
    '{"a":{"k":true},"\\u0061":{}}',
    '{"a\\"b":0,"a\\u0022b":1}',
  ]) {
    const bytes = encoder.encode(text);
    await expect(new RegistryJson().read(bytes)).rejects.toThrow(InvalidManifest);
    await expect(new RegistryJson().read(streamed(bytes))).rejects.toThrow(InvalidManifest);
  }
});

it("allows repeated names in separate objects and key-like text inside strings", async () => {
  const document = { entries: [{ role: '"}{"role":' }, { role: "café" }] };
  const bytes = encoder.encode(JSON.stringify(document));
  const split = bytes.indexOf(0xc3) + 1;
  expect(split).toBeGreaterThan(0);
  expect(
    await new RegistryJson().read(streamed(bytes.slice(0, split), bytes.slice(split))),
  ).toEqual(document);
  expect(await new RegistryJson().read(bytes)).toEqual(document);
});

it("rejects malformed UTF-8 inside a string and incomplete bytes at EOF", async () => {
  const prefix = encoder.encode('{"role":"');
  const invalid = Uint8Array.of(0xc3);
  const suffix = encoder.encode('"}');
  await expect(new RegistryJson().read(streamed(prefix, invalid, suffix))).rejects.toThrow(
    /encoding/i,
  );
  await expect(new RegistryJson().read(streamed(prefix, invalid))).rejects.toThrow(/encoding/i);
  await expect(
    new RegistryJson().read(Uint8Array.of(...prefix, ...invalid, ...suffix)),
  ).rejects.toThrow(/encoding/i);
});

it("keeps JSON syntax strict and enforces the registry response limit", async () => {
  for (const text of ['{"entries":[],}', "{entries: []}", '{"entries":[]} garbage']) {
    await expect(new RegistryJson().read(encoder.encode(text))).rejects.toThrow(SyntaxError);
  }
  await expect(
    new RegistryJson().read(new Response("{}", { headers: { "content-length": "33554433" } })),
  ).rejects.toThrow("exceeds 33554432 bytes");
});

it("counts streamed bytes and preserves source API JSON parsing", async () => {
  const bytes = encoder.encode('{"x":"a","x":"é"}');
  const response = streamed(bytes.slice(0, -1), bytes.slice(-1));
  await expect(new BoundedJsonReader(bytes.length - 1).read(response)).rejects.toThrow(/exceeds/);
  expect(await new BoundedJsonReader(bytes.length).read(streamed(bytes))).toEqual({ x: "é" });
});
