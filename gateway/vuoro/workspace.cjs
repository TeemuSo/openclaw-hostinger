// Runs as node inside the gateway via a fixed broker. Receives only a Git pack on stdin.
const fs = require('node:fs');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const [workspace, slug, tip, branch, mode='connect'] = process.argv.slice(1);
const base = path.join(workspace, 'repositories');
const env = {PATH:'/usr/local/bin:/usr/bin:/bin', HOME:'/nonexistent', GIT_CONFIG_NOSYSTEM:'1',
  GIT_CONFIG_GLOBAL:'/dev/null', GIT_TERMINAL_PROMPT:'0', GIT_ALLOW_PROTOCOL:''};
function git(dir, ...args) {
  return execFileSync('git', ['-c','core.hooksPath=/dev/null', ...args], {
    cwd:dir, env, timeout:60000, maxBuffer:16*1024*1024,
    stdio:[args[0]==='index-pack' ? 0 : 'ignore','pipe','ignore']
  }).toString().trim();
}
function directory(p) {
  return fs.lstatSync(p, {throwIfNoEntry:false})?.isDirectory() === true;
}
function exists(p) {
  return Boolean(fs.lstatSync(p, {throwIfNoEntry:false}));
}
function run() {
  process.umask(0o077);
  if (!directory(workspace) || fs.realpathSync(workspace)!==workspace) throw Error();
  fs.accessSync(workspace, fs.constants.W_OK);
  if (exists(base) && !directory(base)) throw Error();
  git(workspace, '--version');
  if (!slug) {
    const directories = directory(base) ? fs.readdirSync(base).filter(n =>
      /^[a-z0-9-]{1,39}--[a-z0-9._-]{1,100}$/.test(n) && directory(path.join(base,n)) &&
      directory(path.join(base,n,'.git'))).sort() : [];
    const branches={};
    for (const name of directories) {
      try { branches[name]=git(path.join(base,name),'symbolic-ref','--short','HEAD'); } catch {}
    }
    return {directories,branches};
  }
  if (!/^[a-z0-9-]{1,39}\/[a-z0-9._-]{1,100}$/.test(slug) || !/^[0-9a-f]{40}$/.test(tip)) throw Error();
  git(workspace, 'check-ref-format', '--branch', branch);
  if (!exists(base)) fs.mkdirSync(base);
  if (!directory(base)) throw Error();
  const target = path.join(base,slug.replace('/','--'));
  const refresh=mode==='refresh';
  const url='https://github.com/'+slug+'.git';
  if (!refresh && exists(target)) return {error:'exists'};
  if (refresh) {
    if (!directory(target) || !directory(path.join(target,'.git')) ||
        exists(path.join(target,'.git','shallow')) ||
        git(target,'remote','get-url','origin')!==url ||
        git(target,'symbolic-ref','--short','HEAD')!==branch ||
        git(target,'status','--porcelain','--untracked-files=all','--ignored')!=='') return {error:'unsafe'};
  } else {
    fs.mkdirSync(target);
  }
  try {
    if (!refresh) git(target,'init','--quiet','--template=','--initial-branch='+branch);
    git(target, 'index-pack', '--stdin');
    if (git(target,'cat-file','-t',tip)!=='commit') throw Error();
    const entries = git(target,'ls-tree','-rlz',tip).split('\0').filter(Boolean);
    let bytes=0;
    for (const entry of entries) {
      const match = /^100(?:644|755) blob [0-9a-f]{40} +([0-9]+)\t/.exec(entry);
      if (!match || (bytes+=Number(match[1]))>128*1024*1024) throw Error();
    }
    if (!refresh) {
      git(target,'remote','add','origin',url);
      git(target,'remote','set-url','--push','origin','disabled://read-only');
      git(target,'reset','--hard',tip);
    } else {
      try {
        git(target,'merge-base','--is-ancestor','HEAD',tip);
        if (git(target,'status','--porcelain','--untracked-files=all','--ignored')) return {error:'unsafe'};
        git(target,'merge','--ff-only','--no-edit','--no-overwrite-ignore',tip);
      } catch { return {error:'unsafe'}; }
    }
    git(target,'update-ref','refs/remotes/origin/'+branch,tip);
    git(target,'branch','--set-upstream-to=origin/'+branch,branch);
    return {connected:true};
  } catch {
    // Only this operation's newly created directory is eligible for cleanup.
    if (!refresh) fs.rmSync(target,{recursive:true,force:true});
    return {error:'checkout'};
  }
}
try { console.log(JSON.stringify(run())); } catch { console.log('{"error":"unavailable"}'); }
