#!/usr/bin/python3
"""Read-only LSM v1.1.0 audit. No imports from installed LSM, no commands executed.
Usage: python3 -B LSM-Phase5-Benchmark.py [--seconds 120 --interval 5]
For a longer active-use observation: --seconds 14400 --interval 30
Only aggregate metrics and fixed labels are emitted. Ctrl+C prints partial results.
"""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import re
import os
from pathlib import Path
import stat
import statistics
import time

HOME = Path.home()
NAME = "lightweight-session-manager"
APP = HOME / ".local/share" / NAME
STATE = HOME / ".local/state" / NAME
PROGRAM = APP / "session_manager.py"
EXPECTED = "f29c5aeb66b6d9fb67dbc5926c46255047d4aa6a7ce1b158ceffff520732d071"
APPS = set("firefox terminal nemo xed libreoffice thunderbird chromium chrome vlc atril evince xviewer pix calculator".split())
CONTEXT = {"terminal", "nemo"}
TITLE = {"auto-title", "auto-title-partial"}
SOURCES = {"auto", "pinned", "unavailable", "absent"} | TITLE
FILES = {"snapshot.json":8192, "layout-v1.json":32768,
         "context-v1.json":65536, "context-pins-v1.json":65536, "discovered-v1.json":4096}
TICKS = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
UID = os.getuid()
PYTHON = Path("/usr/bin/python3").resolve()
MIB = 1024**2

def private_bytes(p, limit):
    fd = os.open(p, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid != UID or s.st_mode & 0o077 or s.st_nlink != 1 or s.st_size > limit:
            raise ValueError("unsafe")
        b = f.read(limit+1)
        if len(b)>limit: raise ValueError("oversize")
        return b

def source_status():
    try:
        return "exact" if hashlib.sha256(private_bytes(PROGRAM, 262144)).hexdigest()==EXPECTED else "different"
    except FileNotFoundError: return "missing"
    except (OSError, ValueError): return "unreadable/unsafe"

def apps_ok(a):
    return isinstance(a,list) and all(isinstance(x,str) and x in APPS for x in a) and len(set(a))==len(a)

def path_shape(s):
    if not isinstance(s,str) or not s.startswith("/") or len(s)>4096 or s.endswith(" (deleted)"): return False
    if any(ord(c)<32 or ord(c)==127 or 0xD800<=ord(c)<=0xDFFF for c in s): return False
    if any(p in (".","..") for p in s.split("/")): return False
    try: return not any(p.startswith(".") for p in Path(s).relative_to(HOME).parts)
    except ValueError: return False

def paths_ok(a):
    return isinstance(a,list) and len(a)<=8 and all(path_shape(x) for x in a)

def rect(r):
    return isinstance(r,list) and len(r)==4 and all(type(x) is int and abs(x)<=100000 for x in r) and r[2]>0 and r[3]>0

def validate(name,d):
    if not isinstance(d,dict): return False
    if name=="discovered-v1.json":
        e=d.get("entries")
        return set(d)=={"schema","entries"} and type(d.get("schema")) is int and d["schema"]==1 and isinstance(e,list) and len(e)<=32 and all(isinstance(x,str) and re.fullmatch(r"[0-9a-f]{64}",x) for x in e) and len(set(e))==len(e)
    if name=="context-pins-v1.json":
        return all(a in CONTEXT and paths_ok(p) and bool(p) for a,p in d.items())
    if type(d.get("schema")) is not int or d["schema"]!=1 or not apps_ok(d.get("apps")): return False
    if name=="snapshot.json":
        return set(d)=={"schema","saved_at","apps"} and type(d["saved_at"]) is int
    if name=="layout-v1.json":
        if set(d)!={"schema","apps","active","windows"} or type(d["active"]) is not int or not 0<=d["active"]<=1000: return False
        ws=d["windows"]
        if not isinstance(ws,list) or len(ws)>24: return False
        for w in ws:
            if not isinstance(w,dict) or set(w)!={"app","desk","rect","monitor","state"} or w["app"] not in d["apps"]: return False
            if type(w["desk"]) is not int or not -1<=w["desk"]<=1000 or not rect(w["rect"]) or not rect(w["monitor"]): return False
            st=w["state"]
            if not isinstance(st,list) or any(not isinstance(x,str) or x not in {"max_h","max_v","fullscreen","hidden"} for x in st) or len(set(st))!=len(st): return False
        return {w["app"] for w in ws}==set(d["apps"])
    if name=="context-v1.json":
        if set(d)!={"schema","apps","locations","sources"}: return False
        loc,src=d["locations"],d["sources"]
        if not isinstance(loc,dict) or not isinstance(src,dict) or set(loc)!=CONTEXT or set(src)!=CONTEXT: return False
        for a in CONTEXT:
            if not paths_ok(loc[a]) or not isinstance(src[a],str) or src[a] not in SOURCES: return False
            if a not in d["apps"] and (loc[a] or src[a]!="absent"): return False
            if a!="nemo" and src[a] in TITLE: return False
            if a in d["apps"] and (src[a]=="absent" or bool(loc[a])!=(src[a] in {"auto","pinned"}|TITLE)): return False
        return True
    return False

def no_duplicates(pairs):
    d={}
    for k,v in pairs:
        if k in d: raise ValueError("duplicate")
        d[k]=v
    return d

def inspect_state():
    result={}; apps={}; signatures={}
    for name,limit in FILES.items():
        p=STATE/name
        try:
            b=private_bytes(p,limit)
            d=json.loads(b,object_pairs_hook=no_duplicates)
            ok=validate(name,d)
            result[name]="valid" if ok else "invalid"
            signatures[name]=hashlib.sha256(b).digest()
            if ok and name not in ("context-pins-v1.json","discovered-v1.json"): apps[name]=set(d["apps"])
        except FileNotFoundError: result[name]="missing"
        except (OSError,ValueError,TypeError,KeyError,UnicodeError,RecursionError): result[name]="invalid/unsafe"
    core=apps.get("snapshot.json")
    for name in ("layout-v1.json","context-v1.json"):
        if core is not None and name in apps and core!=apps[name]:
            result[name]="app-set mismatch"
    return result,signatures

def disk(root):
    # Direct owned files only. No symlinks followed; no recursive scan of unrelated data.
    try:
        r=root.lstat()
        if not stat.S_ISDIR(r.st_mode) or r.st_uid!=UID: return None
        total=blocks=count=extra=0
        for p in root.iterdir():
            s=p.lstat()
            if stat.S_ISREG(s.st_mode) and s.st_uid==UID:
                total+=s.st_size; blocks+=s.st_blocks*512; count+=1
            else: extra+=1
        return total,blocks,count,extra
    except OSError: return None

def proc_stat(p):
    # comm may contain spaces or parentheses; only numerical fields escape this function.
    fields=(p/"stat").read_text().rsplit(")",1)[1].split()
    if fields[0] in ("Z","X"): raise ValueError("not live")
    return int(fields[1]),int(fields[19]),sum(int(fields[i]) for i in (11,12,13,14)),int(fields[21])*PAGE

def pss(p):
    try:
        with (p/"smaps_rollup").open() as f:
            for line in f:
                if line.startswith("Pss:"): return int(line.split()[1])*1024
    except (OSError,ValueError,IndexError): pass
    return None

def processes():
    roles={"daemon":{}, "tray":{}}
    for p in Path("/proc").iterdir():
        if not p.name.isdecimal(): continue
        try:
            if p.stat().st_uid!=UID or (p/"exe").resolve(strict=True)!=PYTHON: continue
            # Read only same-user Python cmdlines, compare exact script+role; never print or retain them.
            with (p/"cmdline").open("rb") as f: args=f.read(8192).split(b"\0")
            if len(args)<4 or args[1]!=os.fsencode(PROGRAM): continue
            role=args[2].decode("ascii",errors="ignore")
            if role not in roles: continue
            parent,start,cpu,rss=proc_stat(p)
            memory=pss(p)
            # Recheck process identity to reject exiting/reused PIDs.
            if proc_stat(p)[1]!=start: continue
            roles[role][(int(p.name),start)]=(parent,cpu,rss,memory)
        except (OSError,ValueError,IndexError,RuntimeError): continue
    return roles

def flags():
    return tuple((STATE/n).exists() for n in ("paused","freeze","stop","skip-next","context-disabled"))

def show_stats(label, values, divisor=1, unit=""):
    if not values:
        print(label+": unavailable"); return
    print(f"{label}: first={values[0]/divisor:.3f} median={statistics.median(values)/divisor:.3f} max={max(values)/divisor:.3f} last={values[-1]/divisor:.3f} delta={(values[-1]-values[0])/divisor:+.3f} {unit} (n={len(values)})")

def run(seconds,interval):
    initial_source=source_status()
    print("LSM Phase 5 | read-only | expected v1.1.0",flush=True)
    print("Installed source:",initial_source,flush=True)
    print("Session X11:",os.getenv("XDG_SESSION_TYPE")=="x11",flush=True)
    print("Sampling started; keep session quiet for idle measurement. Ctrl+C for partial summary.",flush=True)
    history=defaultdict(list); roles_count=defaultdict(Counter); checks=defaultdict(Counter)
    changes=Counter(); flag_counts=Counter(); integrity_bad_streak=Counter(); integrity_max=Counter()
    prev_sig=None; prev=None; cpu_ticks=Counter(); cpu_time=Counter(); transitions=Counter()
    mismatched_parent=0; samples=0; started=time.monotonic(); interrupted=False
    try:
        while True:
            roles=processes(); now=time.monotonic()
            checks_now,sig=inspect_state(); f=flags(); flag_counts[f]+=1
            for name,status in checks_now.items():
                checks[name][status]+=1
                bad=status not in ("valid","missing")
                integrity_bad_streak[name]=integrity_bad_streak[name]+1 if bad else 0
                integrity_max[name]=max(integrity_max[name],integrity_bad_streak[name])
            if prev_sig is not None:
                for name in FILES:
                    if sig.get(name)!=prev_sig.get(name): changes[name]+=1
            prev_sig=sig
            combined={k:v for group in roles.values() for k,v in group.items()}
            groups={**roles,"combined":combined}
            daemon_pids={k[0] for k in roles["daemon"]}
            if any(v[0] not in daemon_pids for v in roles["tray"].values()): mismatched_parent+=1
            for label,g in groups.items():
                roles_count[label][len(g)]+=1
                if g:
                    history[label+" RSS"].append(sum(v[2] for v in g.values()))
                    if all(v[3] is not None for v in g.values()): history[label+" PSS"].append(sum(v[3] for v in g.values()))
                if prev is not None:
                    last,then=prev
                    old=last[label]
                    if old.keys()!=g.keys(): transitions[label]+=1
                    if g and old.keys()==g.keys() and all(g[k][1]>=old[k][1] for k in g):
                        cpu_ticks[label]+=sum(g[k][1]-old[k][1] for k in g)
                        cpu_time[label]+=now-then
            prev=(groups,now)
            for label,root in (("state",STATE),("installed",APP)):
                sizes=disk(root)
                if sizes:
                    for key,value in zip(("logical bytes","allocated bytes","files","other entries"),sizes): history[label+" "+key].append(value)
            samples+=1
            elapsed=time.monotonic()-started
            if elapsed>=seconds: break
            if samples%12==0: print(f"Progress: {elapsed:.0f}s, {samples} samples",flush=True)
            time.sleep(min(interval,max(0,seconds-elapsed)))
    except KeyboardInterrupt: interrupted=True
    elapsed=time.monotonic()-started
    print("\n=== SUMMARY ===")
    print(f"Samples: {samples}; active elapsed seconds: {elapsed:.1f}; interrupted: {interrupted}")
    print("Installed source at end:",source_status())
    for label in ("daemon","tray","combined"):
        counts=roles_count[label]
        print(f"{label} process count histogram:",", ".join(f"{n}={c}" for n,c in sorted(counts.items())) or "unavailable")
        print(f"{label} identity changes between samples: {transitions[label]}")
        if cpu_time[label]:
            print(f"{label} CPU: {100*cpu_ticks[label]/TICKS/cpu_time[label]:.3f}% of one core; valid interval coverage {cpu_time[label]:.1f}s")
        else: print(f"{label} CPU: unavailable")
        for kind in ("RSS","PSS"): show_stats(label+" "+kind,history[label+" "+kind],MIB,"MiB")
    print("Samples with tray parent not detected as daemon:",mismatched_parent)
    for label in ("state","installed"):
        for kind in ("logical bytes","allocated bytes","files","other entries"): show_stats(label+" "+kind,history[label+" "+kind])
    for name in FILES:
        print(name+":",", ".join(f"{k}={v}" for k,v in sorted(checks[name].items())) or "unavailable",
              f"; observed content changes={changes[name]}; longest invalid/mismatch streak={integrity_max[name]}")
    for i,label in enumerate(("paused","frozen","stop","skip-next","context-disabled")):
        print(f"Samples with {label} flag: {sum(n for f,n in flag_counts.items() if f[i])}")
    print("Notes: CPU includes waited child CPU; transient/unwaited helpers and gaps may be missed. RSS sums shared pages; PSS apportions them. Snapshot data checked structurally, not path existence; cross-file mismatch may be transient. Unchanged snapshots can be normal.")
    print("No crash, reboot, suspend, or restore was triggered. Results cover sampled observations only.")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seconds",type=int,default=120)
    p.add_argument("--interval",type=int,default=5)
    a=p.parse_args()
    if not 1<=a.seconds<=259200 or not 1<=a.interval<=300: p.error("seconds: 1..259200; interval: 1..300")
    if UID==0: p.error("Run as desktop user, not sudo.")
    try: run(a.seconds,a.interval)
    except Exception: print("Audit stopped: unexpected local read/measurement error (details suppressed)."); return 1
    return 0

if __name__=="__main__": raise SystemExit(main())
