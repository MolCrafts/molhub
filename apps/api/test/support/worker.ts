import { readdir, readFile } from "node:fs/promises";
import path from "node:path";

import { convertV4MiniflareOptions, type Json, Miniflare } from "miniflare";
import { unstable_getMiniflareWorkerOptions, unstable_splitSqlQuery } from "wrangler";

import { MIGRATIONS_DIR, WORKER_BUNDLE, WRANGLER_CONFIG } from "./paths.js";

/** Secrets `wrangler.jsonc` leaves to the deployment, as the tests set them. */
export const TEST_SECRETS = {
  ADMIN_TOKEN: "test-admin-token",
  GITHUB_WEBHOOK_SECRET: "test-webhook-secret",
  GITHUB_TOKEN: "test-github-token",
} as const;

/** The bundled worker running in its own workerd, with a fresh D1 database. */
export interface TestWorker {
  /** The worker's bindings, usable from the test: `env.DB` is the worker's D1. */
  readonly env: Cloudflare.Env;
  /** Send a request to the worker, as a client of the deployed API would. */
  fetch(pathname: string, init?: RequestInit): Promise<Response>;
  dispose(): Promise<void>;
}

/**
 * Start the bundle `build-worker.ts` wrote under the bindings of
 * `wrangler.jsonc` (D1, rate limiter, vars) plus {@link TEST_SECRETS}, and
 * apply the D1 migrations. Each call is an isolated runtime and database.
 */
export async function startWorker(): Promise<TestWorker> {
  const { workerOptions } = unstable_getMiniflareWorkerOptions(WRANGLER_CONFIG);
  // Wrangler still describes a worker in the options of Miniflare 4. The bundle is
  // one module, so the rules for finding others go.
  const { modulesRules: _, bindings, ...worker } = workerOptions;
  const options = convertV4MiniflareOptions({
    ...worker,
    modules: true,
    scriptPath: WORKER_BUNDLE,
    bindings: { ...(bindings as Record<string, Json>), ...TEST_SECRETS },
  });
  const miniflare = new Miniflare(options);
  try {
    await miniflare.ready;
    const env = await miniflare.getBindings<Cloudflare.Env>();
    await applyMigrations(env.DB);
    return {
      env,
      async fetch(pathname, init) {
        const url = new URL(pathname, "https://api.molcrafts.test");
        // Miniflare's fetch types are undici's; the values are the same.
        const response = await miniflare.dispatchFetch(url, init as never);
        return response as unknown as Response;
      },
      dispose: () => miniflare.dispose(),
    };
  } catch (error) {
    await miniflare.dispose();
    throw error;
  }
}

async function applyMigrations(db: D1Database): Promise<void> {
  const files = (await readdir(MIGRATIONS_DIR)).filter((name) => name.endsWith(".sql")).sort();
  for (const file of files) {
    const sql = await readFile(path.join(MIGRATIONS_DIR, file), "utf8");
    const statements = unstable_splitSqlQuery(sql).filter((statement) => statement.trim());
    if (statements.length === 0) continue;
    await db.batch(statements.map((statement) => db.prepare(statement)));
  }
}
