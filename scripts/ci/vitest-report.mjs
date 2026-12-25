// SPDX-License-Identifier: AGPL-3.0-or-later
// Copyright (C) 2026 Tsung-han Yang
//
// Turns vitest's JSON report into the report the other CI jobs write
// (pytest_report.py): each test's outcome and seconds, each file's seconds, no
// message. The held-out scenarios' tests are named by their place in the file,
// without a time each.
//
//   node scripts/ci/vitest-report.mjs <vitest's json> <report to write>
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

const OUTCOME = { passed: "passed", failed: "failed", pending: "skipped", skipped: "skipped", todo: "skipped", disabled: "skipped" };

const [from, to] = process.argv.slice(2);
const vitest = JSON.parse(readFileSync(from, "utf8"));
const report = { runtime: "Node", exit: vitest.success ? 0 : 1, files: {}, tests: {}, deselected: [], skipped_files: [], collection_errors: [] };
for (const file of vitest.testResults) {
  const path = file.name.slice(file.name.lastIndexOf("/web/src/") + 1);
  report.files[path] = (report.files[path] ?? 0) + Math.round(Math.max(0, file.endTime - file.startTime) / 100) / 10;
  if (file.status === "failed" && file.assertionResults.length === 0) report.collection_errors.push(path);
  const masked = /heldout/i.test(path);
  file.assertionResults.forEach((test, i) => {
    let name = `${path}::${masked ? `held-out-test-${i}` : test.fullName}`;
    // Two tests may share a full name: number the later ones.
    for (let n = 2, first = name; name in report.tests; n++) name = `${first} (${n})`;
    report.tests[name] = { outcome: OUTCOME[test.status] ?? test.status };
    if (!masked) report.tests[name].seconds = Math.round((test.duration ?? 0) / 10) / 100;
  });
}
mkdirSync(dirname(to), { recursive: true });
writeFileSync(to, `${JSON.stringify(report, null, 1)}\n`);
