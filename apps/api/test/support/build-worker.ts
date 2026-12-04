import { execFileSync } from "node:child_process";
import { rmSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

import { API_ROOT, BUNDLE_DIR, WORKER_BUNDLE } from "./paths.js";

/**
 * rstest global setup: bundle the worker exactly as `wrangler deploy` would
 * (`--dry-run` stops before uploading), so every test file runs the code
 * that ships, in workerd, rather than the sources in Node.
 */
export default function buildWorker(): void {
  const wrangler = path.join(
    path.dirname(createRequire(import.meta.url).resolve("wrangler/package.json")),
    "bin",
    "wrangler.js",
  );
  rmSync(BUNDLE_DIR, { recursive: true, force: true });
  try {
    execFileSync(process.execPath, [wrangler, "deploy", "--dry-run", "--outdir", BUNDLE_DIR], {
      cwd: API_ROOT,
      env: { ...process.env, WRANGLER_SEND_METRICS: "false" },
      stdio: "pipe",
    });
  } catch (error) {
    const output = (error as { stderr?: Buffer; stdout?: Buffer }).stderr?.toString() ?? "";
    throw new Error(`Bundling the worker for tests failed:\n${output}`, { cause: error });
  }
  console.info(`test worker bundled: ${path.relative(API_ROOT, WORKER_BUNDLE)}`);
}
