const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");

async function checkHealth(t, accountsEnabled) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), "sportsslate-health-"));
  const database = path.join(directory, "accounts.sqlite3");
  if (accountsEnabled) await fs.writeFile(database, "");

  const server = spawn(process.env.PYTHON || "python", [
    "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "0",
  ], {
    env: {
      ...process.env,
      DEBUG: "0",
      SPORTS_SLATE_ORIGIN: accountsEnabled ? "http://localhost" : "",
      GOOGLE_CLIENT_ID: "test-client",
      GOOGLE_CLIENT_SECRET: "test-secret",
      ACCOUNT_OAUTH_SECRET: "x".repeat(32),
      ACCOUNT_DATABASE_URL: `sqlite:///${database}`,
      APPLE_BUNDLE_ID: "",
      CACHE_DB_PATH: path.join(directory, "cache.sqlite3"),
    },
  });

  t.after(async () => {
    if (server.pid && server.exitCode === null && server.signalCode === null) {
      const closed = once(server, "close");
      server.kill("SIGKILL");
      await closed;
    }
    await fs.rm(directory, { recursive: true, force: true });
  });

  const baseUrl = await new Promise((resolve, reject) => {
    let startupLog = "";
    server.stderr.on("data", (data) => {
      startupLog += data;
      const match = startupLog.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
      if (match) resolve(match[1]);
    });
    server.once("error", reject);
    server.once("exit", () => reject(new Error(startupLog)));
    t.signal.addEventListener("abort", () => reject(t.signal.reason), { once: true });
  });

  const options = { redirect: "manual", signal: t.signal, headers: { connection: "close" } };
  const response = await fetch(baseUrl + "/health", options);
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("cache-control"), "no-store");
  assert.deepEqual(await response.json(), { status: "ok" });

  const account = await fetch(baseUrl + "/api/account/session", options);
  await account.arrayBuffer();
  assert.equal(account.status, accountsEnabled ? 200 : 404);
}

test("production health route with accounts disabled", { timeout: 30_000 }, (t) => checkHealth(t, false));
test("production health route with accounts enabled", { timeout: 30_000 }, (t) => checkHealth(t, true));
