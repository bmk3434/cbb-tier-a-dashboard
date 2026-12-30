function decodeContent(data) {
  if (data == null) return '';
  if (typeof data === 'string') return data;
  if (Buffer.isBuffer(data)) return data.toString('utf8');
  if (data instanceof ArrayBuffer) return Buffer.from(data).toString('utf8');
  if (ArrayBuffer.isView(data)) return Buffer.from(data.buffer, data.byteOffset, data.byteLength).toString('utf8');
  if (typeof data.content === 'string' && data.content) {
    const encoding = data.encoding || 'base64';
    return encoding === 'base64' ? Buffer.from(data.content, 'base64').toString('utf8') : data.content;
  }
  return '';
}

async function readRepoJson({ github, owner, repo, path, ref }) {
  const errors = [];
  try {
    const raw = await github.rest.repos.getContent({
      owner, repo, path, ref, mediaType: { format: 'raw' }
    });
    const text = decodeContent(raw.data);
    if (text) return JSON.parse(text);
    errors.push(path + ' raw read was empty');
  } catch (e) {
    errors.push(path + ' raw read failed: ' + String(e.message || e).slice(0, 120));
  }
  try {
    const meta = await github.rest.repos.getContent({ owner, repo, path, ref });
    const encoded = decodeContent(meta.data);
    if (encoded) return JSON.parse(encoded);
    if (meta.data && meta.data.sha && github.rest.git && github.rest.git.getBlob) {
      const blob = await github.rest.git.getBlob({ owner, repo, file_sha: meta.data.sha });
      const text = decodeContent(blob.data);
      if (text) return JSON.parse(text);
      errors.push(path + ' blob had no content');
    } else {
      errors.push(path + ' has no content');
    }
  } catch (e) {
    errors.push(path + ' metadata/blob read failed: ' + String(e.message || e).slice(0, 120));
  }
  throw new Error(errors.join('; ').slice(0, 180));
}

function evidenceFromStatus(status) {
  if (!status || typeof status !== 'object') return null;
  if (!status.last_updated_pt || !status.workflow_run_id || !status.date) return null;
  return {
    status: status.status,
    last_updated_pt: status.last_updated_pt,
    runs: [{
      date: status.date,
      timestamp_pt: status.timestamp_pt || status.last_updated_pt,
      workflow_run_id: status.workflow_run_id,
      workflow_run_attempt: status.workflow_run_attempt
    }]
  };
}

module.exports = async ({ github, context, core }) => {
  const { owner, repo } = context.repo;
  const issue_number = 4; // Dedicated draft PR: automation event feed
  const scanStatus = process.env.CBB_JOB_STATUS || 'unknown';
  const skipped = process.env.CBB_SKIPPED === 'true';
  const saved = process.env.CBB_SCANNER_OUTCOME === 'success' &&
    process.env.CBB_SYNC_OUTCOME === 'success' && process.env.CBB_COMMIT_OUTCOME === 'success';
  const result = skipped ? 'SKIPPED_KENPOM_ARCHIVE' :
    saved ? 'SUCCESS' :
    scanStatus === 'failure' ? 'FAILURE' : scanStatus.toUpperCase();
  let state = null;
  let readError = '';
  try {
    try {
      state = evidenceFromStatus(await readRepoJson({
        github, owner, repo, path: 'site/data/scan-status.json', ref: 'main'
      }));
    } catch (statusError) {
      core.warning('Scan status file unavailable, falling back to state.json: ' + String(statusError.message || statusError));
    }
    if (!state) {
      state = await readRepoJson({
        github, owner, repo, path: 'site/data/state.json', ref: 'main'
      });
    }
    if (!state) throw new Error('scan status has no content');
  } catch (e) { readError = String(e.message || e).slice(0, 180); }
  let sourceRun = {};
  try {
    sourceRun = (await github.rest.actions.getWorkflowRun({
      owner, repo, run_id: context.runId
    })).data;
  } catch (e) { core.warning('Run timing unavailable: ' + String(e.message || e)); }
  const updated = state?.last_updated_pt || 'unavailable';
  const dataMs = Date.parse(updated);
  const startedMs = Date.parse(sourceRun.run_started_at || sourceRun.created_at || '');
  const last = state?.runs?.at(-1);
  const attempt = String(process.env.GITHUB_RUN_ATTEMPT || '');
  const provenance = !!attempt && String(last?.workflow_run_id) === String(context.runId) &&
    String(last?.workflow_run_attempt) === attempt && last?.timestamp_pt === updated &&
    last?.date === process.env.CBB_TARGET_DATE;
  const fresh = result === 'SUCCESS' && state?.status === 'OK' && provenance &&
    Number.isFinite(dataMs) && Number.isFinite(startedMs) &&
    dataMs >= startedMs - 3 * 60000 && dataMs <= Date.now() + 60000 &&
    updated.slice(0, 10) === process.env.CBB_TARGET_DATE;
  const dataCheck = fresh ? 'FRESH_COMMITTED_STATE' : 'STALE_OR_UNVERIFIED';
  const runUrl = `https://github.com/${owner}/${repo}/actions/runs/${context.runId}`;
  const lines = [
    '## CBB_SCAN_COMPLETED',
    `**Result:** ${result}`,
    `**Data check:** ${dataCheck}`,
    `**Scanner outcome:** ${process.env.CBB_SCANNER_OUTCOME || 'unknown'}`,
    `**Save outcome:** ${process.env.CBB_COMMIT_OUTCOME || 'unknown'}`,
    `**Dashboard publishing:** ${saved ? 'PENDING_SEPARATE_JOB' : 'NOT_REQUESTED'}`,
    `**Run attempt:** ${process.env.GITHUB_RUN_ATTEMPT || 'unknown'}`,
    `**Target date:** ${process.env.CBB_TARGET_DATE || 'unknown'}`,
    `**Workflow URL:** ${runUrl}`,
    `**Workflow run number:** ${context.runNumber}`,
    `**Source trigger:** ${context.eventName}`,
    `**Scan slot (PT):** ${process.env.CBB_SCAN_SLOT || "manual or code change"}`,
    `**Committed state updated (PT):** ${updated}`,
    `**State status:** ${state?.status || 'unavailable'}`,
    `**Last committed scan date:** ${state?.runs?.at(-1)?.date || 'unavailable'}`,
    readError ? `**Data read error:** ${readError}` : '',
    '',
    '**For ChatGPT Work:** This comment is an event signal, NOT a betting recommendation.',
    'Independently fetch the latest committed state and verify ATS v4 and Totals v1.',
    'Honor KenPom location/venue QC, neutral spreads, current line freshness, tip time,',
    'and frozen qualification thresholds. Exclude stale or already-started plays.',
    'If failed/skipped, report the failure or PASS; never invent prices or bets.',
    '',
    `<!-- cbb-bridge-run-${context.runId} -->`
  ].filter(Boolean);
  try {
    await github.rest.issues.createComment({
      owner, repo, issue_number, body: lines.join('\n')
    });
    core.info(`CBB scan ${result}; data ${dataCheck}; notified PR #${issue_number}`);
  } catch (err) {
    const accepted = err.response?.headers?.['x-accepted-github-permissions'] || 'not provided';
    core.error(`CBB_BRIDGE_POST_FAILED: HTTP ${err.status || 'unknown'}; ${err.message}; accepted permissions: ${accepted}`);
    core.error('Inspect Set up job > GITHUB_TOKEN Permissions and Settings > Actions > General > Workflow permissions.');
    throw err;
  }
};

module.exports.readRepoJson = readRepoJson;
