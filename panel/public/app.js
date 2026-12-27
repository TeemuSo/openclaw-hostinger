const $ = selector => document.querySelector(selector);
const picker = $('#picker');
const search = $('#search');
const result = $('#result');
let state, account, poll, debounce, listing, authBusy, statusBusy;
const jobs = new Map();
let jobsTimer, revision = 0;
const pending = job => ['submitting', 'queued', 'running'].includes(job?.state);
const activeJobs = () => [...jobs.values()].some(pending);
const folderFor = name => name.toLowerCase().replace('/', '--');

async function request(path, body) {
  const response = await fetch('/api/' + path, {
    method: body ? 'POST' : 'GET',
    headers: { 'X-Vuoro-Request': '1', ...(body && { 'Content-Type': 'application/json' }) },
    body: body && JSON.stringify(body),
    // WebKit sends Origin: null on same-origin POSTs under the page's no-referrer policy.
    referrerPolicy: 'same-origin', redirect: 'error', mode: 'same-origin', cache: 'no-store',
    signal: AbortSignal.timeout(body ? 360000 : 240000),
  });
  if (response.status === 401) {
    clearTimeout(poll);
    clearCode();
    listing = null;
    account = null;
    search.value = result.textContent = $('#identity').textContent = '';
    $('#repos').replaceChildren();
    $('#options').replaceChildren();
    $('header').hidden = $('main').hidden = true;
    $('#denied').hidden = false;
    throw new Error();
  }
  if (!$('#denied').hidden) throw new Error();
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(), { detail: data.error });
  return data;
}

function row(list, name, detail, action) {
  const item = document.createElement('li');
  const label = document.createElement('div');
  label.textContent = name;
  const meta = document.createElement('small');
  meta.textContent = detail;
  label.append(meta);
  item.append(label);
  if (action) {
    const button = document.createElement('button');
    item.dataset.folder = folderFor(name);
    item.dataset.operation = action;
    const error = document.createElement('small');
    error.className = 'rowError';
    error.setAttribute('role', 'status');
    label.append(error);
    button.onclick = () => connect(name, action);
    item.append(button);
    paint(item);
  }
  list.append(item);
}

function workspace() {
  const available = state?.workspaceReady && state.canConnect;
  picker.hidden = !account || !available;
  $('#workspace').textContent = !state ? 'Checking workspace…'
    : !available ? 'Workspace unavailable. Refresh to check again.'
    : state.repositories.length ? 'In your workspace · Update manually to get the latest changes.' : '';
  const list = $('#repos');
  list.replaceChildren();
  for (const folder of state?.repositories || []) {
    const name = folder.replace('--', '/');
    row(list, name, state.repositoryBranches?.[folder] || '', account && available ? 'refresh' : '');
  }
}

async function check() {
  if (statusBusy) return;
  statusBusy = $('#refresh').disabled = true;
  $('#refresh').textContent = 'Checking…';
  try {
    state = await request('status');
    const target = state.openclawUrl && new URL(state.openclawUrl);
    const valid = target && target.protocol === 'https:' && target.href === target.origin + '/';
    for (const link of [$('#open'), $('#connect')]) {
      if (valid) link.href = target.href;
      else link.removeAttribute('href');
      link.hidden = !valid;
    }
    const online = state.gateway === 'ready';
    $('#gateway').classList.toggle('online', online);
    $('#gateway').textContent = online ? 'OpenClaw online' + (state.version ? ' · ' + state.version : '')
      : state.gateway === 'incompatible' ? 'OpenClaw version unsupported' : 'OpenClaw unavailable';
    const describe = value => value === 'ready' ? 'signed in' : value === 'login-required' ? 'sign-in needed' : 'status unknown';
    $('#provider').textContent = 'OpenAI (Codex) · ' + describe(state.codex) + '\nClaude Code · ' + describe(state.provider);
    const ready = [state.codex, state.provider].includes('ready');
    $('#hint').hidden = ready || !online;
    $('#connect').textContent = ready ? 'Manage AI in OpenClaw ↗' : 'Connect AI in OpenClaw ↗';
    workspace();
  } catch {
    state = null;
    $('#gateway').classList.remove('online');
    $('#gateway').textContent = 'Could not check OpenClaw. Refresh to retry.';
    $('#provider').textContent = 'Sign-in status unknown.';
    $('#hint').hidden = $('#connect').hidden = picker.hidden = true;
    $('#repos').replaceChildren();
    $('#workspace').textContent = 'Workspace status unknown.';
  } finally {
    statusBusy = $('#refresh').disabled = false;
    $('#refresh').textContent = 'Refresh';
    paintRows();
  }
}

function clearCode() {
  $('#code').textContent = '';
  $('#copy').textContent = 'Copy code';
  $('#device').hidden = true;
}

async function github(action = '') {
  if (authBusy) return;
  clearTimeout(poll);
  authBusy = $('#cancel').disabled = $('#login').disabled = $('#logout').disabled = true;
  $('#authError').textContent = '';
  try {
    const info = await request('github' + action, action ? {} : undefined);
    const changed = account !== info.login;
    account = info.login;
    if (changed) {
      listing = null;
      clearTimeout(debounce);
      search.value = result.textContent = '';
      $('#options').replaceChildren();
      picker.open = !!account && !state?.repositories.length;
    }
    $('#identity').textContent = account ? 'Signed in as @' + account : info.pending
      ? 'Waiting for GitHub approval…' : 'Sign in to browse personal and organization repositories.';
    $('#consent').hidden = $('#login').hidden = !!account || info.pending;
    $('#logout').hidden = !account;
    $('#cancel').hidden = !info.pending || !!account;
    if (info.pending && !account && !document.hidden) {
      if (info.code && info.verificationUrl === 'https://github.com/login/device' && /^[A-Z0-9]{4}-[A-Z0-9]{4}$/.test(info.code)) {
        $('#code').textContent = info.code;
        $('#device').hidden = false;
      } else clearCode();
      poll = setTimeout(() => github(), 4000);
    } else clearCode();
    $('#authError').textContent = info.error || '';
    workspace();
  } catch {
    clearCode();
    $('#authError').textContent = 'Could not check GitHub. Refresh to reconnect.';
    if (!account) $('#identity').textContent = 'Sign-in status unknown.';
  } finally {
    authBusy = $('#cancel').disabled = $('#login').disabled = $('#logout').disabled = false;
    paintRows();
  }
}

$('#copy').onclick = async () => {
  const code = $('#code').textContent;
  if (!code) return;
  try {
    await navigator.clipboard.writeText(code);
    $('#copy').textContent = 'Copied';
  } catch { $('#copy').textContent = 'Select the code to copy'; }
};
$('#login').onclick = () => github('/login');
$('#cancel').onclick = () => github('/cancel');
$('#logout').onclick = () => {
  if (confirm('Disconnect GitHub? Repositories stay in your OpenClaw workspace. To revoke GitHub CLI access, use GitHub settings.')) github('/logout');
};

async function load(page = 1) {
  if (!account || !picker.open) return;
  const current = listing = {};
  if (page === 1) $('#options').replaceChildren();
  $('#more').hidden = true;
  $('#listStatus').textContent = 'Finding repositories…';
  try {
    const params = new URLSearchParams({ page, q: search.value.trim() });
    const data = await request('github/repos?' + params);
    if (current !== listing) return;
    for (const repo of data.repositories) {
      const detail = [repo.private ? 'Private' : 'Public', repo.branch].filter(Boolean).join(' · ');
      row($('#options'), repo.name, detail, 'connect');
    }
    $('#listStatus').textContent = $('#options').children.length ? '' : 'No matching repositories.';
    $('#more').hidden = !data.hasMore;
    $('#more').onclick = () => load(page + 1);
  } catch (error) {
    if (current === listing) $('#listStatus').textContent = error.detail || 'Could not list repositories. Close and reopen to retry.';
  }
}
picker.ontoggle = () => { if (picker.open) load(); };
search.oninput = () => {
  listing = null;
  $('#options').replaceChildren();
  $('#more').hidden = true;
  clearTimeout(debounce);
  debounce = setTimeout(() => load(), 300);
};

function paint(item) {
  const { folder, operation } = item.dataset;
  const job = jobs.get(folder);
  const own = job?.operation === operation;
  const running = own && pending(job);
  const linked = operation === 'connect' && (state?.repositories.includes(folder) || (own && job.state === 'done'));
  const failed = own && job.state === 'failed' && !linked;
  const button = item.querySelector('button');
  button.disabled = !!linked || pending(job) || !account;
  button.setAttribute('aria-busy', String(running));
  button.textContent = running ? (operation === 'connect' ? 'Connecting…' : 'Updating…')
    : linked ? 'Connected' : failed ? 'Retry' : operation === 'connect' ? 'Connect' : 'Update';
  item.querySelector('.rowError').textContent = failed ? job.error || 'Could not finish.' : '';
}

function paintRows() {
  $('#logout').disabled = !!authBusy || activeJobs();
  document.querySelectorAll('li[data-folder]').forEach(paint);
}

async function syncJobs() {
  clearTimeout(jobsTimer);
  const snapshot = ++revision;
  const wasBusy = activeJobs();
  try {
    const data = await request('jobs');
    if (revision !== snapshot) return;
    for (const job of data.jobs) {
      const current = jobs.get(job.folder);
      if (current?.state !== 'submitting' && !current?.local) jobs.set(job.folder, job);
    }
    result.textContent = '';
    paintRows();
    if (wasBusy && !activeJobs()) check();
  } catch {
    if (revision !== snapshot) return;
    result.textContent = 'Could not check progress. Refresh to check again.';
  }
  if (activeJobs() && !document.hidden) jobsTimer = setTimeout(syncJobs, 2000);
}

async function connect(name, operation) {
  const folder = folderFor(name);
  if (!account || pending(jobs.get(folder))) return;
  ++revision;
  jobs.set(folder, { operation, state: 'submitting' });
  paintRows();
  try {
    const data = await request(operation === 'refresh' ? 'repositories/refresh' : 'repositories',
      { url: 'https://github.com/' + name, useGitHubLogin: true });
    if (data.job?.folder !== folder || data.job.operation !== operation) throw new Error();
    jobs.set(folder, data.job);
  } catch (error) {
    jobs.set(folder, { operation, state: 'failed', local: !!error.detail,
      error: error.detail || 'Connection lost. Check the workspace before retrying.' });
  } finally {
    ++revision;
    paintRows();
    clearTimeout(jobsTimer);
    jobsTimer = setTimeout(syncJobs, 2000);
  }
}

function refresh() { github(); check(); syncJobs(); }
$('#refresh').onclick = refresh;
document.onvisibilitychange = () => {
  if (document.hidden) { clearTimeout(poll); clearCode(); }
  else refresh();
};
window.addEventListener('pageshow', event => { if (event.persisted) refresh(); });
refresh();
