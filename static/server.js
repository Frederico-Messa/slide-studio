'use strict';

const serverPanel = {timer: null, update: null};

function formatBytes(value) {
  if (value === null || value === undefined) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let amount = value;
  let unit = 0;
  while (amount >= 1024 && unit < units.length - 1) { amount /= 1024; unit += 1; }
  return `${amount.toFixed(unit && amount < 10 ? 1 : 0)} ${units[unit]}`;
}

function formatDuration(seconds) {
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  if (days) return `${days} d ${hours % 24} h`;
  if (hours) return `${hours} h ${minutes % 60} min`;
  return `${minutes} min`;
}

function formatSeen(status, seen) {
  if (!seen) return 'Not since the start';
  const seconds = Math.max(0, Math.round(status.now - seen));
  return seconds < 60 ? `${seconds} s ago` : `${formatDuration(seconds)} ago`;
}

function serverStatusMarkup(status) {
  const machine = status.machine;
  const memory = machine.memory;
  const cpu = machine.cpu;
  const rows = (cells) => cells.map((cell) => `<tr>${cell.map((value) => `<td>${escapeHTML(value)}</td>`).join('')}</tr>`).join('');
  const users = rows(status.users.map((user) => [user.name + (user.admin ? ' (admin)' : ''), user.connected ? 'Connected' : formatSeen(status, user.lastSeen), user.unsaved ? 'Unsaved changes' : '—', user.aiRunning ? 'AI running' : '—']));
  const processes = rows(machine.processes.map((process) => [process.name, String(process.count), formatBytes(process.memory)]));
  const disks = rows(machine.disks.map((disk) => [disk.name, `${formatBytes(disk.free)} free of ${formatBytes(disk.total)}`, disk.path]));
  const saved = status.saved.by ? `${status.saved.by}, ${new Date(status.saved.at).toLocaleString()}` : 'No save since the start';
  const memoryText = memory ? `${formatBytes(memory.total - memory.available)} used of ${formatBytes(memory.total)}; swap ${formatBytes(memory.swapTotal - memory.swapFree)} used of ${formatBytes(memory.swapTotal)}` : '—';
  const cpuText = `${cpu.usage === null ? '—' : cpu.usage + '%'} · load ${cpu.load ? cpu.load.map((value) => value.toFixed(2)).join(' ') : '—'} · ${cpu.count} cores`;
  return `<dl class="server-facts"><dt>Version</dt><dd>${escapeHTML(status.version || '—')}</dd><dt>Running for</dt><dd>${formatDuration(status.now - status.started)}</dd><dt>Last save</dt><dd>${escapeHTML(saved)}</dd><dt>CPU</dt><dd>${escapeHTML(cpuText)}</dd><dt>Memory</dt><dd>${escapeHTML(memoryText)}</dd></dl>` +
    `<h3>Users</h3><table class="server-table"><tbody>${users}</tbody></table>` +
    `<h3>Disks</h3><table class="server-table"><tbody>${disks}</tbody></table>` +
    `<h3>Application processes</h3><table class="server-table"><tbody>${processes}</tbody></table>`;
}

async function refreshServerStatus() {
  const target = $('server-status');
  if (!target) return;
  try { target.innerHTML = serverStatusMarkup(await api('/api/admin/status')); }
  catch (error) { target.textContent = error.message; }
}

async function refreshServerLog() {
  const target = $('server-log');
  if (!target) return;
  try {
    const result = await api(`/api/admin/logs?lines=${encodeURIComponent($('server-log-lines').value)}`);
    target.textContent = result.text || 'The log is empty.';
    target.scrollTop = target.scrollHeight;
  } catch (error) { target.textContent = error.message; }
}

async function uploadServerUpdate() {
  const file = $('server-update-file').files[0];
  if (!file) { toast('Choose a .zip first'); return; }
  const report = $('server-update-report');
  $('server-update-upload').disabled = true;
  $('server-update-apply').hidden = true;
  report.hidden = false;
  report.textContent = 'Uploading and running the tests of the new version…';
  try {
    const response = await fetch('/api/admin/update', {method: 'POST', headers: {'Content-Type': 'application/zip', 'X-Studio-Token': token}, body: file, cache: 'no-store'});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Upload failed (${response.status})`);
    serverPanel.update = result;
    const unsaved = result.unsaved.length ? `\nUnsaved changes that the restart discards: ${result.unsaved.join(', ')}.` : '';
    report.textContent = (result.passed ? 'The tests passed.' : 'The tests failed; the update cannot be applied.') + unsaved + '\n\n' + result.output;
    $('server-update-apply').hidden = !result.passed;
  } catch (error) {
    report.textContent = error.message;
  } finally {
    $('server-update-upload').disabled = false;
  }
}

async function applyServerUpdate() {
  const update = serverPanel.update;
  if (!update) return;
  const unsaved = update.unsaved.length ? ` Unsaved changes of ${update.unsaved.join(', ')} will be lost.` : '';
  if (!confirm(`Replace the application with the uploaded version and restart the server?${unsaved}`)) return;
  try {
    await api('/api/admin/update/apply', 'POST', {id: update.id});
    $('server-update-apply').hidden = true;
    $('server-update-report').textContent = 'The server is restarting with the new version. Reload the page when the indicator asks.';
  } catch (error) { toast(error.message); }
}

function openServerPanel() {
  const markup = '<div class="server-panel">' +
    '<section><div id="server-status" class="server-status">Loading…</div></section>' +
    '<section><h3>Log</h3><div class="server-row"><select id="server-log-lines" aria-label="Log lines"><option value="100">Last 100 lines</option><option value="300" selected>Last 300 lines</option><option value="1000">Last 1000 lines</option></select><button type="button" id="server-log-refresh" class="button secondary">Refresh</button></div><pre id="server-log" class="server-log"></pre></section>' +
    '<section><h3>Downloads</h3><div class="server-row"><a class="button secondary" href="/api/admin/download?item=workspace" download>Workspace</a><a class="button secondary" href="/api/admin/download?item=user-data" download>User data</a><a class="button secondary" href="/api/admin/download?item=logs" download>Logs</a></div></section>' +
    '<section><h3>Update</h3><p class="modal-caption">Upload a .zip of the application, for example made with <code>git archive -o update.zip HEAD -- . \':!workspace\'</code>. The tests of the new version run before it can be applied; the workspace, user data and logs are kept.</p><div class="server-row"><input type="file" id="server-update-file" accept=".zip,application/zip"><button type="button" id="server-update-upload" class="button secondary">Upload and test</button><button type="button" id="server-update-apply" class="button primary" hidden>Apply and restart</button></div><pre id="server-update-report" class="server-log" hidden></pre></section>' +
    '</div>';
  openModal('Server', markup, 'Close', async () => {});
  $('modal-cancel').hidden = true;
  serverPanel.update = null;
  $('server-log-refresh').onclick = refreshServerLog;
  $('server-log-lines').onchange = refreshServerLog;
  $('server-update-upload').onclick = uploadServerUpdate;
  $('server-update-apply').onclick = applyServerUpdate;
  refreshServerStatus();
  refreshServerLog();
  clearInterval(serverPanel.timer);
  serverPanel.timer = setInterval(refreshServerStatus, 5000);
  $('modal').addEventListener('close', () => { clearInterval(serverPanel.timer); serverPanel.timer = null; $('modal-cancel').hidden = false; }, {once: true});
}
