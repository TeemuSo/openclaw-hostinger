"""Private, bounded Claude setup-token browser flow for the CI credential.

Official CLI is the only OAuth implementation. Raw terminal output and minted
credentials never enter HTTP responses or logs; only the panel's private
broker takes the token and uploads it to the explicitly selected repository.
"""
import os
import pty
import re
import select
import signal
import subprocess
import tempfile
import threading
import time

from accounts import ANSI, CODE

TOKEN = re.compile(r"(?<![A-Za-z0-9_-])sk-ant-oat01-[A-Za-z0-9_-]{30,512}(?![A-Za-z0-9_-])")
URL = re.compile(r"https://claude\.ai/oauth/authorize\?[A-Za-z0-9_~.%=&+/-]{16,4096}(?=\s)")


def parse_output(output):
    text = ANSI.sub("", output)
    url = URL.search(text)
    token = TOKEN.search(text)
    return (url[0] if url and "Paste code" in text else None, token[0] if token else None)


class CIClaude:
    def __init__(self):
        self.lock = threading.RLock()
        self.key = None
        self.phase = "idle"
        self.url = None
        self.token = None
        self.process = None
        self.master = None
        self.expires = 0

    def stop(self):
        if self.process and self.process.poll() is None:
            try: os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError: pass

    def clear(self):
        self.stop()
        self.phase, self.key, self.url, self.token = "idle", None, None, None

    def expire(self, key):
        with self.lock:
            if key == self.key and self.expires <= time.monotonic():
                self.clear()

    def request(self,args):
        if len(args)!=4 or not all(isinstance(x,str) for x in args):
            return None
        _, action,key,code=args
        if not re.fullmatch(r"[a-f0-9]{32}",key):
            return None
        with self.lock:
            if self.key and time.monotonic()>=self.expires:
                self.clear()
            if action=="start" and not code:
                if self.key and self.key!=key:
                    return {"phase":"busy"}
                if not self.key:
                    self.key, self.phase, self.expires=key,"starting",time.monotonic()+600
                    threading.Thread(target=self.run,args=(key,),daemon=True).start()
                    timer=threading.Timer(601,self.expire,args=(key,))
                    timer.daemon=True
                    timer.start()
            elif self.key!=key:
                return {"phase":"expired"}
            elif action=="submit" and self.phase=="authorize" and CODE.fullmatch(code) and self.master is not None:
                self.phase,self.url="verifying",None
                try: os.write(self.master,(code+"\r").encode())
                except OSError: self.clear(); return {"phase":"failed"}
            elif action=="take" and not code and self.phase=="complete" and self.token:
                # Private broker call used only by the owner panel backend.
                return {"phase":"token","token":self.token}
            elif action=="clear" or action=="cancel":
                self.clear()
            elif action!="poll" or code:
                return {"phase":"invalid"}
            return {"phase":self.phase, **({"url":self.url} if self.phase=="authorize" and self.url else {})}

    def run(self,key):
        master=slave=child=None
        minted=None
        try:
            # Isolated temporary Claude config: never replace chat's existing login.
            with tempfile.TemporaryDirectory(prefix="ci-claude-") as home:
                master,slave=pty.openpty()
                env={k:v for k,v in os.environ.items() if not (k.startswith(("ANTHROPIC_","CLAUDE_CODE_")) or k=="CLAUDE_CONFIG_DIR")}
                env.update(CLAUDE_CONFIG_DIR=home,BROWSER="/bin/false",NO_COLOR="1")
                with self.lock:
                    if key!=self.key: return
                    child=self.process=subprocess.Popen(["claude","setup-token"],stdin=slave,stdout=slave,
                        stderr=subprocess.STDOUT,start_new_session=True,env=env,cwd=home)
                    self.master=master
                os.close(slave); slave=None
                output=""
                while child.poll() is None:
                    if time.monotonic()>=self.expires: raise TimeoutError()
                    if not select.select([master],[],[],.4)[0]: continue
                    try: chunk=os.read(master,8192)
                    except OSError: break
                    if not chunk: break
                    output=(output+chunk.decode(errors="ignore"))[-16384:]
                    url,token=parse_output(output)
                    if token: minted=token
                    if url:
                        with self.lock:
                            if self.key==key and self.phase=="starting":
                                self.phase,self.url="authorize",url
                # Drain output already buffered after process termination.
                while select.select([master],[],[],0)[0]:
                    try: chunk=os.read(master,8192)
                    except OSError: break
                    if not chunk: break
                    output=(output+chunk.decode(errors="ignore"))[-16384:]
                    _,token=parse_output(output)
                    if token: minted=token
                if child.wait(timeout=5) or not minted: raise ValueError()
                with self.lock:
                    if self.key==key:
                        self.token,self.phase,self.url=minted,"complete",None
        except (OSError,ValueError,TimeoutError,subprocess.SubprocessError):
            with self.lock:
                if self.key==key:
                    self.phase,self.url,self.token="failed",None,None
        finally:
            with self.lock:
                if child is self.process:
                    self.stop(); self.process=None; self.master=None
            if child is not None:
                try: child.wait(timeout=5)
                except subprocess.TimeoutExpired: pass
            for fd in (master,slave):
                if fd is not None: os.close(fd)
