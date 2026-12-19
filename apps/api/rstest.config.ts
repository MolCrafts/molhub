import { defineConfig } from "@rstest/core";

export default defineConfig({
  include: ["test/**/*.test.ts"],
  // Bundles the worker once, as `wrangler deploy` does; each file then runs
  // that bundle in its own workerd (test/support/worker.ts).
  globalSetup: ["./test/support/build-worker.ts"],
  // One workerd at a time: parallel native-runtime startups race for
  // resources and fail intermittently on shared hosts, and several workerd
  // boots buy no wall-clock on a suite this size.
  pool: { maxWorkers: 1 },
  testTimeout: 30_000,
  hookTimeout: 60_000,
});
