"""CA360 local preview for Windows. Python 3.11+.
Default starts the preview and sets up local chat. --offline skips all installs.
--dev also checks and installs missing development tools. --check is read-only.
"""
import threading
from preview import preview as web
import argparse
import http.client
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time
import webbrowser

MODEL = "qwen2.5:1.5b"
HOST = "127.0.0.1"
APP = "http://127.0.0.1:43168"
PACKAGES = {"Ollama":"Ollama.Ollama", "Git":"Git.Git",
            "Node":"OpenJS.NodeJS.LTS", "Python 3.12":"Python.Python.3.12"}
PROBES = {"Git":("git.exe","--version"),"Node":("node.exe","--version"),
          "Python 3.12":("py.exe","-3.12","--version"),"Ollama":("ollama.exe","--version")}
LOCAL = Path(os.environ.get("LOCALAPPDATA",str(Path.home()/"AppData"/"Local")))
PF = Path(os.environ.get("ProgramFiles",r"C:\Program Files"))
PATHS = [LOCAL/"Microsoft"/"WindowsApps", LOCAL/"Programs"/"Ollama",
         LOCAL/"Programs"/"Git"/"cmd", PF/"Git"/"cmd",PF/"nodejs",
         LOCAL/"Programs"/"Python"/"Launcher",Path(os.environ.get("SystemRoot",r"C:\Windows"))]
def locate(name):
    for folder in PATHS:
        if (folder/name).is_file():
            return str(folder/name)
    # Never resolve executables in Downloads or the current working directory.
    for part in os.environ.get("PATH","").split(os.pathsep):
        folder=Path(part.strip('"'))
        if not folder.is_absolute() or folder.resolve() in (Path.cwd().resolve(),Path(__file__).resolve().parent, Path(sys.argv[0]).resolve().parent, Path.home()/"Downloads"):
            continue
        if (folder/name).is_file():
            return str(folder/name)
    return None

def probe(tool):
    name,*args=PROBES[tool]
    exe=locate(name)
    if tool=="Python 3.12":
        for p in (LOCAL/"Programs"/"Python"/"Python312"/"python.exe",PF/"Python312"/"python.exe"):
            if p.is_file():
                exe,args=str(p),["--version"]
                break
    if not exe: return None
    if tool=="Ollama": return exe
    try:
        p=sp.run([exe,*args],capture_output=True,timeout=15,text=True,errors="replace")
    except (OSError,sp.TimeoutExpired):
        raise RuntimeError(tool+" could not be checked. Inspect its installation.")
    if p.returncode:
        if tool=="Python 3.12": return None
        raise RuntimeError(tool+" exists but its version check failed.")
    version=p.stdout.strip() or p.stderr.strip()
    if tool=="Python 3.12" and not version.startswith("Python 3.12."):return None
    if tool=="Node":
        m=re.search(r'v(\d+)\.(\d+)',version)
        if not m or tuple(map(int,m.groups()))<(22,12):
            raise RuntimeError("Existing Node is below the project target of 22.12. No replacement made.")
        if not (Path(exe).parent/"npm.cmd").is_file() and not locate("npm.cmd"):
            raise RuntimeError("Node is present but npm was not detected.")
    print("  "+version[:60])
    return exe

def ensure(tool,check):
    exe=probe(tool)
    if exe:
        print("[FOUND]",tool)
        return exe
    if check:
        print("[MISSING]",tool)
        return None
    winget=locate("winget.exe")
    if not winget:
        raise RuntimeError("Windows Package Manager is missing. Check Microsoft App Installer.")
    print("[INSTALL]",PACKAGES[tool],flush=True)
    result=sp.run([winget,"install","--id",PACKAGES[tool],"--exact","--source","winget","--no-upgrade"])
    if result.returncode:
        raise RuntimeError("WinGet did not finish "+tool+" (code "+str(result.returncode)+"). Check the message above.")
    exe=probe(tool)
    if not exe:raise RuntimeError(tool+" could not be verified. Reopen PowerShell and rerun the check.")
    print("[READY]",tool)
    return exe

def request(port,path,body=None):
    conn=http.client.HTTPConnection(HOST,port,timeout=125 if body else 3)
    try:
        headers={"Content-Type":"application/json"}
        if port==43168:headers["Origin"]=APP
        conn.request("POST" if body else "GET",path,json.dumps(body) if body else None,headers)
        r=conn.getresponse()
        if r.status!=200:raise RuntimeError("Local port "+str(port)+" returned HTTP "+str(r.status))
        data=json.loads(r.read(262144))
        if not isinstance(data,dict):raise RuntimeError("Unexpected local response.")
        return data
    finally:conn.close()

def models():
    data=request(11434,"/api/tags")
    if not isinstance(data.get("models"),list) or any(not isinstance(i,dict) or not isinstance(i.get("name"),str) for i in data["models"]):
        raise RuntimeError("Port 11434 did not identify a model list.")
    return [i.get("name") for i in data["models"] if isinstance(i,dict)]

def setup_ai(check):
    # A working local service may exist even when its CLI is absent from PATH.
    try:
        present = MODEL in models()
    except ConnectionRefusedError:
        present = False
    exe = None if present else ensure("Ollama",check)
    if not present and not exe:return False
    env=dict(os.environ,OLLAMA_HOST=HOST+":11434",OLLAMA_NO_CLOUD="1")
    try: names=models()
    except ConnectionRefusedError:
        if check:print("[OFFLINE] Ollama is installed but not running.");return False
        if not exe:raise RuntimeError("Ollama stopped during the check. Restart the launcher.")
        print("Starting local Ollama. Keep its window open.")
        sp.Popen([exe,"serve"],env=env,creationflags=sp.CREATE_NEW_CONSOLE)
        for _ in range(30):
            time.sleep(1)
            try:names=models();break
            except ConnectionRefusedError:continue
        else:raise RuntimeError("Ollama did not start. Check the Ollama window.")
    if MODEL not in names:
        if check:print("[MISSING]",MODEL);return False
        if not exe:raise RuntimeError("The model disappeared during setup. Restart the launcher.")
        web.setup_state="downloading"
        print("Downloading",MODEL,"(about 986 MB).",flush=True)
        if sp.run([exe,"pull",MODEL],env=env).returncode or MODEL not in models():
            raise RuntimeError("Model download was not verified.")
    print("[FOUND]",MODEL)
    if check:return True
    web.setup_state="testing"
    prompt={"messages":[{"role":"user","content":"Hello! Please reply with a short greeting."}]}
    print("Testing local inference. The first answer can take a minute.",flush=True)
    try:
        response=request(43168,"/api/local-conversation",prompt)
    except ConnectionRefusedError:
        raise RuntimeError("The model is installed. Start the CA360 preview on port 43168 and run setup again.")
    answer=response.get("answer")
    if not isinstance(answer,str) or not answer.strip() or answer.startswith("TRANSPORT TEST"):
        raise RuntimeError("CA360 did not return a usable model response.")
    print("[CHAT READY] CA360 returned a reply to a sample greeting.")
    return True

FAILURES = (OSError,ValueError,RuntimeError,http.client.HTTPException,sp.SubprocessError)
def configure(check, dev):
    failures=[]
    for item in (["Chat","Git","Node","Python 3.12"] if dev else ["Chat"]):
        try:
            ok=setup_ai(check) if item=="Chat" else ensure(item,check)
            if not ok:failures.append(item)
        except FAILURES as e:
            print("[CHECK]",item,str(e),flush=True)
            failures.append(item)
        if item=="Chat" and not check:
            web.setup_state="failed" if failures else "done"
    if failures:print("Needs attention:",", ".join(failures),flush=True)
    return int(bool(failures))

def show(browser):
    print("CA360   "+APP+"/app/gst",flush=True)
    if browser:
        try:webbrowser.open(APP+"/app/gst")
        except (OSError,webbrowser.Error):print("Open the local address above in your browser.")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--check",action="store_true",help="Check AI dependencies without installing or starting anything")
    modes.add_argument("--offline",action="store_true",help="Skip setup. Already running local models remain usable")
    parser.add_argument("--dev",action="store_true",help="Include Git, Node and Python 3.12 in setup or checks")
    parser.add_argument("--no-browser",action="store_true",help="Only print the address")
    args=parser.parse_args()
    if args.dev and args.offline:parser.error("Use --dev separately from --offline.")
    if sys.platform!="win32" and not args.offline:
        print("Automatic setup is for Windows. Use --offline to start without installing anything.")
        return 2
    if args.check:return configure(True,args.dev)
    print("CA360 | Synthetic data only. Leave Windows protections enabled.")
    try:
        server=web.ThreadingHTTPServer((HOST,web.PORT),web.Handler)
    except OSError:
        try:
            if request(web.PORT,"/api/local-status").get("app")==web.APP_ID:
                print("The preview is already running. To change setup options, stop it first with Ctrl+C.")
                show(not args.no_browser)
                return 0
        except FAILURES:pass
        print("Cannot open local port 43168. No process was stopped or changed.")
        return 1
    with server:
        web.setup_state="idle" if args.offline else "installing"
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            show(not args.no_browser)
            if not args.offline:
                print("Checking Ollama and Qwen. A missing model needs about 986 MB of downloads.",flush=True)
                configure(False,args.dev)
            print("Keep PowerShell open. Press Ctrl+C to stop this preview.",flush=True)
            while worker.is_alive():worker.join(0.5)
        finally:server.shutdown()
    return 0

if __name__=="__main__":
    try:sys.exit(main())
    except KeyboardInterrupt:print("\nCA360 preview stopped. Ollama may still be running.")
