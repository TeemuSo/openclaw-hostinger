"""Owner panel CI onboarding: reuse the existing GitHub CLI device login.

All repository operations are constrained to personal private repositories
owned by the authenticated GitHub account. No App PEM or provider credential
is copied into browsers, logs, arbitrary repositories or account files.
"""
import json
import re
import subprocess
import time
import os
from pathlib import Path
from urllib.parse import quote

import adapter
from github_device import AuthError, device, environment

REPO=re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
TOKEN=re.compile(r"sk-ant-oat01-[A-Za-z0-9_-]{30,512}")
KEY=re.compile(r"[a-f0-9]{32}")
WORKFLOWS={"fixture":"agent-automation-check.yml","diagnostic":"agent-orchestrate.yml",
           "native-canary":"agent-orchestrate.yml"}
flows={}
JOURNAL=Path.home()/"agent-onboarding-runs.json"
try:
    runs=json.loads(JOURNAL.read_text()) if JOURNAL.exists() else {}
    if not isinstance(runs,dict): runs={}
except (OSError,ValueError):
    runs={}


def save_runs():
    temp=JOURNAL.with_suffix(".tmp")
    temp.write_text(json.dumps(runs))
    temp.chmod(0o600)
    os.replace(temp,JOURNAL)


def gh(args, body=None, raw=False):
    try:
        p=subprocess.run(["gh",*args],input=body if body is not None else "",text=True,
            capture_output=True,timeout=25,check=True,env=environment())
        return p.stdout if raw else (json.loads(p.stdout) if p.stdout.strip() else None)
    except (OSError,ValueError,subprocess.SubprocessError):
        raise AuthError("GitHub did not confirm the requested operation. Check repo access and try again.") from None


def repo_info(repo):
    login=device.login()
    if not login:
        raise AuthError("Connect your existing GitHub account above first.")
    if not isinstance(repo,str) or not REPO.fullmatch(repo) or repo.split("/")[0].lower()!=login.lower():
        raise AuthError("Choose a private repository owned by your signed-in account.")
    row=gh(["api","repos/"+repo])
    if not row or row.get("private") is not True or row.get("archived") or row["owner"]["login"].lower()!=login.lower() or row["full_name"].lower()!=repo.lower():
        raise AuthError("Expected an active private repository owned by this account.")
    return row


def names(repo, kind):
    rows=gh([kind,"list","-R",repo,"--json","name"])
    return {row["name"] for row in rows}


def status(repo):
    info=repo_info(repo)
    repo=info["full_name"]
    secrets=names(repo,"secret")
    variables=names(repo,"variable")
    workflows=gh(["api","repos/"+repo+"/actions/workflows?per_page=100"])
    active={row["path"] for row in workflows.get("workflows",[]) if row["state"]=="active"}
    available={mode:".github/workflows/"+path in active for mode,path in WORKFLOWS.items()}
    try:
        listing=gh(["api","repos/"+repo+"/actions/runners?per_page=100"])
        runner_status={}
        for label in ("vuoro-node","vuoro-fixture","vuoro-disposable","vuoro-codex-auth"):
            matches=[r for r in listing.get("runners",[]) if label in {x["name"] for x in r.get("labels",[])}]
            runner_status[label]="online" if any(r["status"]=="online" for r in matches) else ("offline" if matches else "not-registered")
    except AuthError:
        runner_status={label:"unknown" for label in ("vuoro-node","vuoro-disposable","vuoro-codex-auth")}
    tracked={}
    for mode,run_id in runs.get(repo,{}).items():
        if run_id is None:
            tracked[mode]={"status":"submitted-unconfirmed","url":"https://github.com/"+repo+"/actions/workflows/"+WORKFLOWS[mode]}
            continue
        try:
            row=gh(["api",f"repos/{repo}/actions/runs/{run_id}"])
            if row["id"]==run_id and row["path"].split("@")[0]==".github/workflows/"+WORKFLOWS[mode]:
                tracked[mode]={"id":run_id,"status":row["status"],"conclusion":row["conclusion"],
                    "url":f"https://github.com/{repo}/actions/runs/{run_id}"}
        except (AuthError,KeyError):
            tracked[mode]={"status":"unknown","url":f"https://github.com/{repo}/actions/runs/{run_id}"}
    return {"repository":repo,"branch":info["default_branch"],"claudeSecret":"CLAUDE_CODE_OAUTH_TOKEN" in secrets,
            "publisherConfigured":("VUORO_AGENT_APP_PRIVATE_KEY" in secrets and "VUORO_AGENT_APP_CLIENT_ID" in variables),
            "runners":runner_status,"workflows":available,"runs":tracked,
            "links":{"runners":f"https://github.com/{repo}/settings/actions/runners",
                     "actions":f"https://github.com/{repo}/actions",
                     "secrets":f"https://github.com/{repo}/settings/secrets/actions",
                     "codex":"https://learn.chatgpt.com/docs/auth?surface=cli"}}


def set_claude(repo,token,replace=False):
    if not isinstance(token,str) or not TOKEN.fullmatch(token):
        raise AuthError("Expected a Claude setup-token OAuth credential, not an API key.")
    if "CLAUDE_CODE_OAUTH_TOKEN" in names(repo,"secret") and not replace:
        raise AuthError("A Claude CI secret already exists. Reuse it or explicitly choose Replace.")
    # gh handles LibSodium sealed-box encryption against GitHub's public key.
    # The value is supplied by stdin, never args, environment, filesystem or response.
    gh(["secret","set","CLAUDE_CODE_OAUTH_TOKEN","-R",repo],body=token+"\n",raw=True)
    if "CLAUDE_CODE_OAUTH_TOKEN" not in names(repo,"secret"):
        raise AuthError("GitHub did not confirm the secret. Try again.")
    return {"phase":"configured","verified":False}


def claude(repo,body):
    action,key,code=body.get("action"),body.get("key"),body.get("code","")
    replace=body.get("replace",False)
    if not isinstance(key,str) or not KEY.fullmatch(key) or type(replace) is not bool or not isinstance(code,str):
        raise AuthError("Invalid sign-in request.")
    if action=="manual":
        return set_claude(repo,code,replace)
    if action=="start":
        if "CLAUDE_CODE_OAUTH_TOKEN" in names(repo,"secret") and not replace:
            return {"phase":"configured","verified":False}
        for expired in [k for k,v in flows.items() if v[2]<time.monotonic()]: flows.pop(expired,None)
        if len(flows)>=10 and key not in flows: raise AuthError("Complete or cancel the existing sign-in.")
        flows[key]=(repo,replace,time.monotonic()+600)
    elif key not in flows or flows[key][0]!=repo or flows[key][2]<time.monotonic():
        return {"phase":"expired"}
    if action not in ("start","submit","poll","cancel"):
        raise AuthError("Invalid sign-in action.")
    result=adapter.probe(["ci-account",action,key,code])
    if not isinstance(result,dict):
        raise AuthError("Claude CI sign-in unavailable. Retry.")
    if result.get("phase")=="complete":
        minted=adapter.probe(["ci-account","take",key,""])
        if not isinstance(minted,dict) or not TOKEN.fullmatch(minted.get("token","")):
            raise AuthError("Claude did not return a usable CI credential. Try again.")
        result=set_claude(repo,minted["token"],flows[key][1])
        adapter.probe(["ci-account","clear",key,""])
        flows.pop(key,None)
    elif action=="cancel":
        flows.pop(key,None)
    # Strictly project safe fields; never return token even if broker malformed.
    return {k:result[k] for k in ("phase","url","verified") if k in result}


def dispatch(repo,mode, info):
    if mode not in WORKFLOWS or not info["workflows"].get(mode):
        raise AuthError("The workflow is not registered and active on the default branch.")
    previous=info["runs"].get(mode)
    if previous and previous.get("status") in ("queued","pending","waiting","requested","in_progress","submitted-unconfirmed"):
        return previous
    if mode=="native-canary" and (not info["claudeSecret"] or info["runners"]["vuoro-codex-auth"]!="online"):
        raise AuthError("Connect Claude CI and bring the dedicated Codex runner online before native testing.")
    inputs={"mode":mode} if mode!="fixture" else {"isolated_smoke":"false"}
    body=json.dumps({"ref":info["branch"],"inputs":inputs,"return_run_details":True})
    result=gh(["api","--method","POST","-H","X-GitHub-Api-Version: 2026-03-10",
        f"repos/{repo}/actions/workflows/{WORKFLOWS[mode]}/dispatches","--input","-"],body=body)
    run_id=result.get("workflow_run_id") if isinstance(result,dict) else None
    if type(run_id) is not int:
        run_id=None
    runs.setdefault(repo,{})[mode]=run_id
    try: save_runs()
    except OSError: pass  # Dispatch already confirmed by GitHub; never repeat on storage error.
    return {"id":run_id,"status":"submitted" if run_id else "submitted-unconfirmed",
            "url":f"https://github.com/{repo}/actions/runs/{run_id}" if run_id else
                  f"https://github.com/{repo}/actions/workflows/{WORKFLOWS[mode]}"}


def change(body):
    if not isinstance(body,dict) or set(body)-{"repo","action","mode","key","code","replace","flow"}:
        raise AuthError("Unexpected onboarding input.")
    info=repo_info(body.get("repo"))
    repo=info["full_name"]
    action=body.get("action")
    if action=="test":
        return dispatch(repo,body.get("mode"),status(repo))
    if action=="claude":
        return claude(repo,{**body,"action":body.get("flow")})
    raise AuthError("Unknown onboarding action.")
