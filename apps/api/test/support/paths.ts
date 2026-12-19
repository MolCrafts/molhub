import path from "node:path";
import { fileURLToPath } from "node:url";

/** The API package (where `wrangler.jsonc` lives). */
export const API_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");

/** The wrangler configuration the tests run the worker under. */
export const WRANGLER_CONFIG = path.join(API_ROOT, "wrangler.jsonc");

/** Where `build-worker.ts` writes the bundle (`.wrangler/` is git-ignored). */
export const BUNDLE_DIR = path.join(API_ROOT, ".wrangler", "test-build");

/** The worker module `wrangler deploy` would upload. */
export const WORKER_BUNDLE = path.join(BUNDLE_DIR, "index.js");

/** The D1 migrations, applied in file order to each test database. */
export const MIGRATIONS_DIR = path.join(API_ROOT, "migrations");
