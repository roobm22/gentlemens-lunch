#!/usr/bin/env node
// Optional manual pre-migration encrypted backup + restore verifier.
// Under the Phase 4 approved strategy, standard production writes may instead capture a
// Cloudflare D1 Time Travel bookmark (`wrangler d1 time-travel info ...`) and pass
// `--confirm-production --time-travel-bookmark <bookmark>`.
import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const backupScript = path.join(__dirname, "backup-d1.mjs");
const restoreScript = path.join(__dirname, "restore-verify.mjs");

function main() {
  const args = process.argv.slice(2);
  if (!args.includes("--reason")) {
    args.push("--reason", "pre-migration");
  }

  const backupStdout = execFileSync(process.execPath, [backupScript, ...args], {
    encoding: "utf8",
  });
  const backupResult = JSON.parse(backupStdout);

  const restoreArgs = ["--manifest", backupResult.manifestPath];
  if (backupResult.checkpoint?.checkpointFile) {
    restoreArgs.push("--checkpoint-file", backupResult.checkpoint.checkpointFile);
  }

  const restoreStdout = execFileSync(process.execPath, [restoreScript, ...restoreArgs], {
    encoding: "utf8",
  });
  const restoreResult = JSON.parse(restoreStdout);

  process.stdout.write(
    `${JSON.stringify(
      {
        preMigrationVerified: restoreResult.verified === true,
        backup: backupResult,
        restoreVerification: restoreResult,
      },
      null,
      2,
    )}\n`,
  );
}

try {
  main();
} catch (err) {
  const message = err instanceof Error ? err.message : String(err);
  process.stderr.write(`pre-migration-backup error: ${message}\n`);
  process.exit(1);
}
