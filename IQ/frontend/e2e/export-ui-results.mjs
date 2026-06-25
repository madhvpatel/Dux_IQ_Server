import fs from 'node:fs';
import path from 'node:path';

const rawPath = path.resolve(process.cwd(), '../../output/playwright/ui-raw-results.json');
const outputPath = path.resolve(process.cwd(), '../../output/playwright/ui_results.json');

if (!fs.existsSync(rawPath)) {
  console.error(`Raw Playwright results not found at ${rawPath}`);
  process.exit(1);
}

const raw = JSON.parse(fs.readFileSync(rawPath, 'utf-8'));
const specs = [];

function collectSuites(suites = [], fallbackFile = '') {
  for (const suite of suites) {
    const suiteFile = suite.file || fallbackFile;
    for (const child of suite.specs || []) {
      const firstTest = (child.tests || [])[0] || {};
      const firstResult = (firstTest.results || [])[0] || {};
      specs.push({
        title: child.title,
        status: firstResult.status || firstTest.outcome || 'unknown',
        duration_ms: firstResult.duration || 0,
        file: suiteFile,
      });
    }
    collectSuites(suite.suites || [], suiteFile);
  }
}

collectSuites(raw.suites || []);

const summary = {
  total: specs.length,
  passed: specs.filter(spec => spec.status === 'passed').length,
  failed: specs.filter(spec => spec.status !== 'passed').length,
  specs,
};

fs.mkdirSync(path.dirname(outputPath), { recursive: true });
fs.writeFileSync(outputPath, JSON.stringify(summary, null, 2) + '\n');
console.log(JSON.stringify({ output: outputPath, total: summary.total, failed: summary.failed }));
