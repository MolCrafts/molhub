// The secrets the tests set (test/support/worker.ts TEST_SECRETS).
declare namespace Cloudflare {
  interface Env {
    ADMIN_TOKEN: string;
    GITHUB_WEBHOOK_SECRET: string;
    GITHUB_TOKEN: string;
  }
}
