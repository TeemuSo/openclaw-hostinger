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
    clearFlow();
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
  if (connections) {
    item.dataset.repository = name.toLowerCase();
    item.dataset.public = String(detail.startsWith('Public'));
    const slot = document.createElement('div');
    slot.className = 'ciSlot';
    item.append(slot);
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
  if (connections) {
    for (const item of $('#ciExtra').children)
      item.hidden = !!state?.repositories?.includes(folderFor(item.dataset.repository));
    paintCI();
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
    renderAccounts(target, valid);
    workspace();
  } catch {
    state = null;
    renderAccounts(null, false);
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
    paintCI();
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

const connections = document.body.dataset.connections === 'enabled';
let flow = null;
let flowTimer;
let retryLink = false;
let settingDefault = false;
let tick = 0;
const isClaude = () => flow?.provider === 'claude';
const actionButton = provider => $('#' + provider + 'Start');
if (connections) {
  $('#legacyAI').hidden = true;
  $('#accounts').hidden = $('#automation').hidden = false;
}

function renderAccounts(target, valid) {
  if (!connections) return;
  const model = state?.model;
  $('#primaryModel').textContent = model?.primary ? 'Chat model · ' + model.primary
    : model ? 'No default chat model yet. Choose a signed-in account below.' : '';
  for (const name of ['claude', 'codex']) {
    const status = name === 'claude' ? state?.provider : state?.codex;
    const connected = status === 'ready';
    const label = $('#' + name + 'Status');
    label.textContent = connected ? 'Signed in' : status === 'login-required' ? 'Not connected' : 'Could not check account';
    label.classList.toggle('connected', connected);
    const btn = actionButton(name);
    const selected = connected && model?.primary === model?.choices?.[name] && !!model?.primary;
    btn.disabled = !!flow || state?.gateway !== 'ready' || selected || (connected && !!model?.override);
    if (connected && model?.choices?.[name]) {
      label.textContent = 'Signed in · ' + model.choices[name].split('/').pop();
      btn.textContent = selected ? 'Default model' : model.override ? 'Agent override' : 'Use as default';
      btn.classList.toggle('primary', !selected && !model.override);
      continue;
    }
    btn.classList.toggle('primary', !connected);
    btn.textContent = name === 'claude'
      ? retryLink || connected ? 'Link to OpenClaw' : 'Connect Claude'
      : connected ? 'Check account' : 'Connect ChatGPT';
  }
  if (valid) $('#models').href = target.href;
  $('#models').hidden = !valid;
}

function clearFlow() {
  clearTimeout(flowTimer);
  ++tick;
  flow = null;
  $('#accountFlow').hidden = $('#providerLink').hidden = $('#codexDevice').hidden = $('#claudeEntry').hidden = true;
  $('#providerLink').removeAttribute('href');
  $('#claudeCode').value = $('#codexCode').textContent = '';
  $('#copyCodex').textContent = 'Copy code';
  $('#flowMessage').textContent = '';
  renderAccounts(null, false);
  $('#models').hidden = !$('#models').hasAttribute('href');
}

function finishFlow(message) {
  clearFlow();
  $('#accountNote').textContent = message;
  if (connections) {
    let attempts = 12;
    const recheck = async () => {
      if (flow) return;
      await check();
      if (state?.gateway !== 'ready' && --attempts) setTimeout(recheck, 5000);
    };
    setTimeout(recheck, 5000);
  }
}

async function advance(action, code = '') {
  if (!flow) return;
  const current = ++tick;
  const claude = isClaude();
  clearTimeout(flowTimer);
  const link = $('#providerLink');
  if (action !== 'poll') {
    $('#claudeEntry').hidden = $('#codexDevice').hidden = link.hidden = true;
    link.removeAttribute('href');
    $('#flowMessage').textContent = action === 'submit' ? 'Verifying your code…'
      : action === 'cancel' ? 'Cancelling…' : settingDefault ? 'Saving default model…' : claude ? 'Preparing secure sign-in…' : 'Pausing chat and preparing OpenAI sign-in…';
  }
  try {
    const info = await request('account', { ...flow, action, code });
    if (current !== tick) return;
    const message = $('#flowMessage');
    if (info.phase === 'complete') {
      if (claude) retryLink = false;
      finishFlow(settingDefault ? 'Default model saved. Chat is restarting.' :
        (claude ? 'Claude Code is linked.' : 'ChatGPT is linked.') + ' Open a new chat when OpenClaw is online.');
      check();
      return;
    }
    if (info.phase === 'unlinked') {
      retryLink = true;
      finishFlow('OpenClaw could not verify Claude. Retry the link, or refresh to check the sign-in.');
      check();
      return;
    }
    if (info.phase === 'cancelled') return finishFlow('Sign-in cancelled.');
    if (info.phase === 'busy') return finishFlow('Another sign-in is open. Finish it there or wait up to 10 minutes.');
    if (info.phase === 'expired') return finishFlow('Sign-in expired. Start again for a fresh link.');
    if (info.phase === 'invalid') {
      message.textContent = 'Paste the complete code, including the # and everything after it.';
      $('#claudeEntry').hidden = false;
      return;
    }
    if (info.phase === 'authorize') {
      if (claude) {
        if (!/^https:\/\/claude\.ai\/oauth\/authorize\?[A-Za-z0-9_~.%=&+\/-]{16,4096}$/.test(info.url)) throw Error();
        message.textContent = 'Sign in with your Claude subscription, approve Claude Code, then paste the one-time code here. This links Claude models to the CLI on this server.';
        link.textContent = 'Continue to Claude ↗';
        $('#claudeEntry').hidden = false;
      } else {
        if (info.url !== 'https://auth.openai.com/codex/device' || !/^(?:[A-Z0-9]{4,5}-[A-Z0-9]{4,5}|[0-9]{9})$/.test(info.code)) throw Error();
        message.textContent = 'Enter this code on OpenAI and approve this server. Return here when done. Never share this code.';
        $('#codexCode').textContent = info.code;
        $('#codexDevice').hidden = false;
        link.textContent = 'Continue to OpenAI ↗';
      }
      link.href = info.url;
      link.hidden = false;
    } else if (info.phase === 'linking' || info.phase === 'verifying') {
      message.textContent = settingDefault ? 'Saving your default model and restarting chat…' : info.phase === 'linking' ? 'Chat paused. Linking Claude Code to OpenClaw…' : 'Verifying your code…';
      link.hidden = $('#claudeEntry').hidden = $('#codexDevice').hidden = true;
      link.removeAttribute('href');
      $('#claudeCode').value = '';
    } else if (info.phase !== 'starting') {
      return finishFlow('Sign-in did not finish. Start again with a fresh code.');
    }
    flowTimer = setTimeout(() => advance('poll'), 2000);
  } catch {
    if (current === tick) finishFlow('Could not reach sign-in. Refresh and try again.');
  }
}

function begin(provider) {
  if (flow) return;
  settingDefault = !!state?.model?.choices?.[provider] &&
    (provider === 'claude' ? state.provider : state.codex) === 'ready';
  if (!settingDefault && provider === 'codex' && state?.codex === 'ready') return check();
  const linkOnly = provider === 'claude' && (retryLink || state?.provider === 'ready');
  flow = { provider, key: crypto.randomUUID().replaceAll('-', '') };
  $('#accountNote').textContent = '';
  $('#flowTitle').textContent = provider === 'claude' ? 'Claude Code subscription' : 'ChatGPT subscription';
  $('#accountFlow').hidden = false;
  for (const p of ['claude','codex']) actionButton(p).disabled = true;
  advance(settingDefault ? 'default' : linkOnly ? 'link' : 'start');
}
$('#claudeStart').onclick = () => begin('claude');
$('#codexStart').onclick = () => begin('codex');
$('#flowCancel').onclick = () => advance('cancel');
$('#submitClaude').onclick = () => {
  const code = $('#claudeCode').value.trim();
  $('#claudeCode').value = '';
  if (!/^[A-Za-z0-9._~-]{6,320}#[A-Za-z0-9._~-]{6,320}$/.test(code)) {
    $('#flowMessage').textContent = 'Paste the full one-time code including #. Never enter a password or API key.';
    return;
  }
  advance('submit', code);
};
$('#claudeCode').onkeydown = event => { if (event.key === 'Enter') $('#submitClaude').click(); };
$('#copyCodex').onclick = async () => {
  try { await navigator.clipboard.writeText($('#codexCode').textContent); $('#copyCodex').textContent = 'Copied'; }
  catch { $('#copyCodex').textContent = 'Select the code to copy'; }
};

let ci = null;
let changingCI = false;
const checks = {node:'npm ci, typecheck, tests and build where defined',check:'check.sh',python:'locked uv install, Ruff and pytest'};
async function ciRequest(data) {
  const res = await fetch('/actions/' + (data ? 'ci' : 'status'), {
    method: data ? 'POST' : 'GET', cache:'no-store', mode:'same-origin', redirect:'error',
    referrerPolicy:'same-origin', headers:{'X-Vuoro-Request':'1','Content-Type':'application/json'},
    body:data ? JSON.stringify(data) : undefined
  });
  const info = await res.json().catch(()=>({}));
  if (!res.ok || info.error) throw Error(info.error || 'Check GitHub App access and retry.');
  return info;
}

let agentInfo, agentTimer, agentFlow, agentBusy=false;
const agentRepo=()=>$('#agentRepo').value;
async function agentRequest(body) {
  return request(body?'automation':'automation?repo='+encodeURIComponent(agentRepo()),body&&{repo:agentRepo(),...body});
}
function agentSelectRepos() {
  const box=$('#agentSetup'), select=$('#agentRepo');
  if (!box || !connections || !ci) return;
  const items=ci.repos.filter(r=>r.enabled);
  box.hidden=!items.length;
  const old=select.value;
  select.replaceChildren(...items.map(r=>{
    const option=document.createElement('option'); option.value=r.name; option.textContent=r.name; return option;
  }));
  if(items.some(r=>r.name===old)) select.value=old;
  if (!agentInfo || agentInfo.repository!==select.value) checkAgent();
}
function agentText(value) { return value==='online'?'online (login unverified)':value==='not-registered'?'not registered':value||'unknown'; }
function paintAgent(info) {
  agentInfo=info;
  const r=info.runners;
  $('#agentStatus').textContent=[
    'GitHub: owner access confirmed.',
    'Claude CI: '+(info.claudeSecret?'credential present (native test not yet verified)':'connect once'),
    'Codex CI runner: '+agentText(r['vuoro-codex-auth'])+'. Chat login above is not CI authentication.',
    'Isolated automation runner: '+agentText(r['vuoro-disposable']),
    'Publisher: '+(info.publisherConfigured?'configuration present (grant unverified)':'not configured; existing shared runner App is not a publisher credential.'),
    'Workflow: '+(info.workflows.fixture?'registered':'not registered on default branch')
  ].join('\n');
  $('#agentClaude').hidden=info.claudeSecret||!!agentFlow;
  $('#agentRunners').href=info.links.runners;
  $('#agentFixture').disabled=!info.workflows.fixture||agentBusy;
  $('#agentNative').hidden=!info.workflows['native-canary']||!info.claudeSecret||r['vuoro-codex-auth']!=='online'||r['vuoro-disposable']!=='online';
  const latest=info.runs['native-canary']||info.runs.fixture||info.runs.diagnostic;
  if(latest){
    $('#agentRun').textContent='Test: '+latest.status+(latest.conclusion?' · '+latest.conclusion:'')+'.';
    $('#agentRunLink').href=latest.url; $('#agentRunLink').hidden=false;
    if(['queued','pending','requested','waiting','in_progress','submitted-unconfirmed'].includes(latest.status)) {
      clearTimeout(agentTimer); agentTimer=setTimeout(checkAgent,10000);
    }
  }
}
async function checkAgent(){
  if(!agentRepo()||agentFlow||agentBusy)return;
  try {const repo=agentRepo(),info=await agentRequest(); if(agentRepo()===repo)paintAgent(info);}
  catch(e){$('#agentStatus').textContent=e.detail||'Connect GitHub above, then check setup.';}
}
function endAgentFlow(message){
  agentFlow=null; $('#agentClaudeFlow').hidden=true; $('#agentClaudeCode').value='';
  $('#agentClaudeLink').removeAttribute('href'); $('#agentRun').textContent=message;
  $('#agentRepo').disabled=false; checkAgent();
}
async function agentClaude(action,code=''){
  if(!agentFlow)return;
  try{
    const info=await agentRequest({action:'claude',flow:action,key:agentFlow,code});
    if(info.phase==='authorize'){
      if(!/^https:\/\/claude\.ai\/oauth\/authorize\?[A-Za-z0-9_~.%=&+\/-]{16,4096}$/.test(info.url))throw Error();
      const link=$('#agentClaudeLink');link.href=info.url;link.hidden=false;
      $('#agentClaudeCodeRow').hidden=false;
      $('#agentClaudeMessage').textContent='Authorize Claude Code CI with your subscription, then paste the one-time authorization code here.';
    }else if(info.phase==='configured')return endAgentFlow('Claude CI credential saved securely in GitHub; native inference still unverified.');
    else if(info.phase==='cancelled'||info.phase==='idle')return endAgentFlow('Sign-in cancelled.');
    else if(info.phase==='starting'||info.phase==='verifying'){
      $('#agentClaudeMessage').textContent=info.phase==='starting'?'Starting official Claude setup-token…':'Waiting for GitHub to confirm the CI credential…';
      $('#agentClaudeLink').hidden=$('#agentClaudeCodeRow').hidden=true;
    }else return endAgentFlow('Claude setup did not complete. Retry the official flow.');
    clearTimeout(agentTimer); agentTimer=setTimeout(()=>agentClaude('poll'),1500);
  }catch(e){endAgentFlow(e.detail||'Claude CI setup unavailable. Retry.');}
}
async function agentTest(mode){
  if(agentBusy)return;
  if(mode==='native-canary'&&!confirm('Run the real Claude/Codex subscription canary? This uses existing subscription allowance.'))return;
  agentBusy=true;$('#agentFixture').disabled=true;
  try{
    const data=await agentRequest({action:'test',mode});
    $('#agentRun').textContent='Test '+data.status+'. GitHub will report its actual conclusion.';
    $('#agentRunLink').href=data.url;$('#agentRunLink').hidden=false;
  }catch(e){$('#agentRun').textContent=e.detail||'Dispatch not confirmed. Inspect Actions before retrying.';}
  finally{agentBusy=false;checkAgent();}
}
if(connections){
  $('#agentRepo').onchange=()=>{agentInfo=null;clearTimeout(agentTimer);checkAgent();};
  $('#agentRefresh').onclick=checkAgent;
  $('#agentClaude').onclick=()=>{agentFlow=crypto.randomUUID().replaceAll('-','');$('#agentRepo').disabled=true;
    $('#agentClaude').hidden=true;$('#agentClaudeFlow').hidden=false;agentClaude('start');};
  $('#agentClaudeSubmit').onclick=()=>{clearTimeout(agentTimer);const code=$('#agentClaudeCode').value.trim();$('#agentClaudeCode').value='';agentClaude('submit',code);};
  $('#agentClaudeCancel').onclick=()=>{clearTimeout(agentTimer);agentClaude('cancel');};
  $('#agentFixture').onclick=()=>agentTest('fixture');
  $('#agentNative').onclick=()=>agentTest('native-canary');
}

function paintCI() {
  if (!connections || !ci) return;
  agentSelectRepos();
  const enabled = ci.repos.filter(r=>r.enabled).length;
  $('#actionsStatus').textContent = ci.installed
    ? 'VPS builds · ' + enabled + ' enabled. One isolated build runs at a time.'
    : 'Run CI on your VPS. Approve trusted private repositories once, then switch builds on individually.';
  const link = $('#ciAccess');
  link.textContent = ci.installed ? 'Manage GitHub access ↗' : 'Authorize runner ↗';
  link.href = ci.manage;
  for (const item of document.querySelectorAll('li[data-repository]')) {
    const target = item.querySelector('.ciSlot');
    target.replaceChildren();
    const repo = ci.repos.find(r=>r.name.toLowerCase()===item.dataset.repository);
    if (!repo) {
      if (item.dataset.public === 'true') continue;
      const access = document.createElement('a');
      access.href = ci.manage;
      access.target = '_blank';
      access.rel = 'noopener noreferrer';
      access.textContent = ci.installed ? 'Grant CI access ↗' : 'Set up CI ↗';
      target.append(access);
      continue;
    }
    const toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.setAttribute('role','switch');
    toggle.setAttribute('aria-label','VPS CI for '+repo.name);
    toggle.setAttribute('aria-checked', String(repo.enabled));
    toggle.textContent = repo.enabled ? 'CI on' : 'CI off';
    toggle.disabled = changingCI;
    toggle.onclick = () => toggleCI(repo);
    target.append(toggle);
    if (repo.enabled) {
      const runs = document.createElement('a');
      runs.href = 'https://github.com/'+repo.name+'/actions/workflows/vuoro-ci.yml';
      runs.textContent = 'Runs ↗';
      runs.target = '_blank';
      runs.rel = 'noopener noreferrer';
      target.append(runs);
    }
  }
}
async function toggleCI(repo) {
  if (changingCI) return;
  changingCI = true;
  const note = $('#ciNote');
  note.textContent = 'Checking '+repo.name+'…';
  paintCI();
  try {
    let action = 'disable';
    let question = 'Turn off CI for '+repo.name+'? This removes only the unchanged Vuoro workflow. A running build may finish.';
    if (!repo.enabled) {
      const review = await ciRequest({id:repo.id,action:'preview'});
      action = 'enable-'+review.checks.join('-');
      question = 'Enable VPS builds for '+review.name+'?\n\nAdd vuoro-ci.yml to '+review.branch+' and run on pushes. Existing workflows stay unchanged.\n\nChecks: '+review.checks.map(x=>checks[x]).join(', ')+'. Only enable repositories whose contributors you trust.';
    }
    if (!confirm(question)) { note.textContent = ''; return; }
    note.textContent = 'Updating '+repo.name+'…';
    const result = await ciRequest({id:repo.id,action});
    repo.enabled = result.enabled;
    note.textContent = (repo.enabled ? 'Enabled push builds for ' : 'Disabled builds for ')+repo.name+'.';
  } catch (err) { note.textContent = err.message; }
  finally { changingCI = false; paintCI(); }
}
async function checkActions() {
  if (!connections || changingCI) return;
  try {
    const data = await ciRequest();
    if (changingCI || !Array.isArray(data.repos)) return;
    ci = data;
    const extra = $('#ciExtra');
    extra.replaceChildren();
    for (const repo of ci.repos) {
      if (!state?.repositories?.includes(folderFor(repo.name))) row(extra,repo.name,'CI access · Private','');
    }
    paintCI();
  } catch { $('#actionsStatus').textContent = 'Could not check CI. Refresh to retry.'; }
}
function refresh() { github(); check(); checkActions(); syncJobs(); }
$('#refresh').onclick = refresh;
document.onvisibilitychange = () => {
  if (document.hidden) { clearTimeout(poll); clearCode(); }
  else refresh();
};
window.addEventListener('pageshow', event => { if (event.persisted) refresh(); });
refresh();

if (connections) {
  $('#telegram').hidden = false;
  let key = crypto.randomUUID().replaceAll('-', '');
  let editing = false;
  const status = $('#tgStatus');
  const error = $('#tgError');
  function resetTelegram() {
    $('#tgPair').hidden = $('#tgSetup').hidden = $('#tgCancel').hidden = true;
    $('#tgLink').removeAttribute('href');
    $('#tgToken').value = '';
    editing = false;
  }
  async function telegram(action, token = '') {
    error.textContent = '';
    const buttons = [...document.querySelectorAll('#telegram button')];
    buttons.forEach(b => b.disabled = true);
    try {
      const info = await request('telegram', {action, key, token});
      if (['verify','configured'].includes(info.phase) && !/^[A-Za-z0-9_]{5,32}$/.test(info.bot)) throw Error();
      if (info.phase === 'verify' && /^[A-Za-z0-9_-]{32}$/.test(info.nonce)) {
        $('#tgSetup').hidden = true;
        $('#tgPair').hidden = false;
        status.textContent = 'Bot verified. Link your Telegram account.';
        $('#tgLink').href = 'https://t.me/' + info.bot + '?start=' + info.nonce;
        $('#tgLink').textContent = 'Open @' + info.bot + ' ↗';
      } else if (info.phase === 'configured') {
        resetTelegram();
        $('#tgOpen').hidden = true;
        status.textContent = 'Private messages configured. Send a message to test your bot.';
        $('#tgChat').hidden = false;
        $('#tgChat').href = 'https://t.me/' + info.bot;
        $('#tgChat').textContent = 'Message @' + info.bot + ' ↗';
        if (action === 'finish') setTimeout(check, 12000);
      } else if (info.phase === 'existing') {
        resetTelegram();
        status.textContent = 'Telegram is already configured. Manage it in OpenClaw.';
        $('#tgOpen').hidden = true;
      } else if (['expired','idle'].includes(info.phase)) {
        resetTelegram();
        $('#tgOpen').hidden = false;
        status.textContent = info.phase === 'expired' ? 'Link expired. Start again.' : 'Chat with OpenClaw in a private Telegram conversation.';
      } else if (info.phase === 'waiting') error.textContent = 'No message yet. Open the link and press Start, then try again.';
      else if (info.phase === 'webhook') error.textContent = 'This bot has a webhook. Create a new bot to keep the existing one running.';
      else if (info.phase === 'invalid') error.textContent = 'Check your token and paste it again from BotFather.';
      else throw Error();
    } catch {
      if (action === 'status') status.textContent = 'Could not check Telegram.';
      error.textContent = 'Telegram setup unavailable. Reload the page to retry.';
    } finally { buttons.forEach(b => b.disabled = false); }
  }
  $('#tgOpen').onclick = () => {
    editing = true;
    $('#tgOpen').hidden = true;
    $('#tgSetup').hidden = $('#tgCancel').hidden = false;
    $('#tgToken').focus();
  };
  $('#tgStart').onclick = () => {
    const token = $('#tgToken').value.trim();
    $('#tgToken').value = '';
    telegram('start', token);
  };
  $('#tgFinish').onclick = () => telegram('finish');
  $('#tgCancel').onclick = () => telegram($('#tgPair').hidden ? 'status' : 'cancel');
  $('#refresh').addEventListener('click', () => { if (!editing) telegram('status'); });
  telegram('status');
}
