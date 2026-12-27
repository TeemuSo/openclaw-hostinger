// Project public CLI results inside the gateway. Never transport profile IDs or raw diagnostics.
const {spawnSync} = require('node:child_process');
const [kind]=process.argv.slice(1);
const commands={
  health:['node','openclaw.mjs','health','--json','--timeout','5000'],
  agents:['node','openclaw.mjs','agents','list','--json'],
  codex:['node','openclaw.mjs','models','status','--json'],
  claude:['claude','auth','status'],
};
function read() {
  const [cmd,...args]=commands[kind];
  const result=spawnSync(cmd,args,{encoding:'utf8',timeout:65000,maxBuffer:4*1024*1024});
  if (result.status!==0 && !(kind==='claude' && result.status===1)) return null;
  let obj;
  try { obj=JSON.parse(result.stdout); } catch { return {}; }
  if (kind==='health') return {ok:obj?.ok,coreReady:obj?.coreReady};
  if (kind==='agents') return Array.isArray(obj) ? obj.map(a=>({
    isDefault:a?.isDefault, workspace:a?.workspace==='/home/node/.openclaw/workspace'?a.workspace:null
  })) : null;
  if (kind==='claude') return {
    loggedIn:result.status===0 ? obj?.loggedIn : obj?.loggedIn===false ? false : null,
    authMethod:obj?.authMethod==='claude.ai'?'claude.ai':null,
    subscriptionType:['pro','max','team','enterprise'].includes(obj?.subscriptionType)?obj.subscriptionType:null
  };
  const profiles=obj?.auth?.oauth?.profiles;
  if (!Array.isArray(profiles)) return 'unknown';
  const found=profiles.filter(p=>['openai','openai-codex'].includes(p?.provider) && p?.type==='oauth');
  if (found.some(p=>p.status==='ok' && !obj.auth.unusableProfiles?.some(b=>b.profileId===p.profileId))) return 'ready';
  if (!found.length || found.every(p=>['expired','missing','refresh_failed'].includes(p.status))) return 'login-required';
  return 'unknown';
}
try { console.log(JSON.stringify(read())); } catch { console.log('null'); }
