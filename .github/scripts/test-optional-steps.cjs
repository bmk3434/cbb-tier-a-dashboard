const assert = require('node:assert/strict');
const { test } = require('node:test');
const { parseSteps, report } = require('./record-optional-steps.cjs');

test('failed optional steps are listed without inventing success', () => {
  const steps = parseSteps(JSON.stringify([
    { name: 'Private export', outcome: 'success' },
    { name: 'Market history', outcome: 'failure' },
    { name: 'Usage archive', outcome: 'skipped' }
  ]));
  const payload = report(steps, { source: 'scan', workflow_run_id: '9' });
  assert.deepEqual(payload.failed, ['Market history']);
  assert.equal(payload.steps.length, 3);
});
