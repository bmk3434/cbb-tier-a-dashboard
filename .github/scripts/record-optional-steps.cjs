const fs = require('node:fs');

function parseSteps(raw) {
  const parsed = JSON.parse(raw || '[]');
  if (!Array.isArray(parsed)) throw new Error('optional step list must be an array');
  return parsed.map(step => ({
    name: String(step.name || 'unknown'),
    outcome: String(step.outcome || 'unknown'),
    conclusion: String(step.conclusion || step.outcome || 'unknown')
  }));
}

function report(steps, meta = {}) {
  const failed = steps.filter(step => step.outcome === 'failure' || step.conclusion === 'failure');
  return {
    updated_pt: meta.updated_pt || new Date().toISOString(),
    workflow_run_id: meta.workflow_run_id || null,
    workflow_run_attempt: meta.workflow_run_attempt || null,
    source: meta.source || 'unknown',
    failed: failed.map(step => step.name),
    steps
  };
}

if (require.main === module) {
  const steps = parseSteps(process.env.CBB_OPTIONAL_STEPS);
  const payload = report(steps, {
    workflow_run_id: process.env.GITHUB_RUN_ID || null,
    workflow_run_attempt: process.env.GITHUB_RUN_ATTEMPT || null,
    source: process.env.CBB_OPTIONAL_SOURCE || 'unknown'
  });
  fs.mkdirSync('data', { recursive: true });
  fs.writeFileSync('data/optional-steps.json', JSON.stringify(payload, null, 2) + '\n');
  if (payload.failed.length) {
    console.log('Optional steps failed: ' + payload.failed.join(', '));
  } else {
    console.log('Optional steps recorded: none failed');
  }
}

module.exports = { parseSteps, report };
