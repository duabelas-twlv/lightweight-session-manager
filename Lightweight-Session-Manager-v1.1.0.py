#!/usr/bin/python3
"""Lightweight Session Manager 1.1.0 — Cinnamon X11, local/user only."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

VERSION = "1.1.0"
NAME = "lightweight-session-manager"
HOME = Path.home()
APPDIR = HOME / ".local/share" / NAME
STATE = HOME / ".local/state" / NAME
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
AUTOSTART = CONFIG / "autostart" / (NAME + ".desktop")
PROGRAM = APPDIR / "session_manager.py"
MARKER = APPDIR / "owned-by-lsm-v1"
SNAP = STATE / "snapshot.json"
LOCK = STATE / "daemon.lock"
DATA_LOCK = STATE / "data.lock"
STOP = STATE / "stop"
SKIP = STATE / "skip-next"
FREEZE = STATE / "freeze"
INTERVAL = 30
START_DELAY = 15
MAX_BYTES = 8192
WMCTRL = "/usr/bin/wmctrl"
PYTHON = "/usr/bin/python3"

# Exact normalized WM_CLASS values; only preselected absolute executables.
# The window title, process command line, URI and arguments are never restored.
APPS = {
    "firefox": (("navigator.firefox", "navigator.firefox-esr"), ("/usr/bin/firefox", "/usr/bin/firefox-esr")),
    "terminal": (("gnome-terminal-server.gnome-terminal", "gnome-terminal.gnome-terminal"), ("/usr/bin/gnome-terminal",)),
    "nemo": (("nemo.nemo",), ("/usr/bin/nemo",)),
    "xed": (("xed.xed",), ("/usr/bin/xed",)),
    "libreoffice": (("libreoffice.libreoffice", "libreoffice.libreoffice-writer", "libreoffice.libreoffice-calc", "libreoffice.libreoffice-impress", "libreoffice.libreoffice-draw", "libreoffice.libreoffice-startcenter", "soffice.libreoffice"), ("/usr/bin/libreoffice",)),
    "thunderbird": (("mail.thunderbird", "thunderbird.thunderbird"), ("/usr/bin/thunderbird",)),
    "chromium": (("chromium.chromium", "chromium-browser.chromium-browser"), ("/usr/bin/chromium", "/usr/bin/chromium-browser")),
    "chrome": (("google-chrome.google-chrome",), ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable")),
    "vlc": (("vlc.vlc",), ("/usr/bin/vlc",)),
    "atril": (("atril.atril",), ("/usr/bin/atril",)),
    "evince": (("evince.evince",), ("/usr/bin/evince",)),
    "xviewer": (("xviewer.xviewer",), ("/usr/bin/xviewer",)),
    "pix": (("pix.pix",), ("/usr/bin/pix",)),
    "calculator": (("gnome-calculator.gnome-calculator", "galculator.galculator"), ("/usr/bin/gnome-calculator", "/usr/bin/galculator")),
}
CLASS_MAP = {cls: app for app, (classes, _) in APPS.items() for cls in classes}
IGNORED = {"nemo-desktop.nemo-desktop", "sticky.py.sticky.py", "mintwelcome.py.mintwelcome.py"}

def fail(message):
    raise RuntimeError(message)

def safe_dir(path):
    if path.is_symlink():
        fail("Refusing symlink directory: " + str(path))
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.is_dir() or path.stat().st_uid != os.getuid():
        fail("Unsafe directory: " + str(path))
    path.chmod(0o700)

def check_private_file(path):
    if path.is_symlink() or (path.exists() and
        (not path.is_file() or path.stat().st_uid != os.getuid())):
        fail("Unsafe file: " + str(path))

def write_atomic(path, data, mode=0o600):
    check_private_file(path)
    fd, tmp = tempfile.mkstemp(prefix=".lsm-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

@contextlib.contextmanager
def locked(path, nonblocking=False):
    check_private_file(path)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        yield
    finally:
        os.close(fd)

def ensure_state():
    safe_dir(STATE)

def executable(app):
    for cmd in APPS[app][1]:
        if os.path.isfile(cmd) and os.access(cmd, os.X_OK):
            return cmd
    return None

def parse_windows(output):
    seen, unknown = set(), 0
    valid = 0
    for line in output.splitlines():
        fields = line.split(maxsplit=4)
        if len(fields) < 4 or not fields[0].startswith("0x"):
            continue
        try:
            int(fields[0], 16)
            int(fields[1])
        except ValueError:
            continue
        valid += 1
        cls = fields[2].lower()
        if cls in CLASS_MAP:
            seen.add(CLASS_MAP[cls])
        elif cls not in IGNORED:
            unknown += 1
    if not valid:
        fail("No valid X11 window records; previous snapshot retained.")
    return sorted(seen), unknown

def observe():
    if not os.environ.get("DISPLAY") or os.environ.get("XDG_SESSION_TYPE", "x11") != "x11":
        fail("An active X11 desktop is required.")
    result = subprocess.run([WMCTRL, "-lx"], capture_output=True, text=True,
                            errors="replace", timeout=5, check=True)
    return parse_windows(result.stdout)

# Phase 3: deliberately separate layout snapshot; v0.2 app snapshot stays compatible.
import re

XRANDR = "/usr/bin/xrandr"
XPROP = "/usr/bin/xprop"
XDOTOOL = "/usr/bin/xdotool"
LAYOUT_MAX = 32768
WINDOW_LIMIT = 24
STATES = ("max_h", "max_v", "fullscreen", "hidden")

def layout_path():
    return STATE / "layout-v1.json"

def xquery(argv, timeout=3):
    return subprocess.run(argv, capture_output=True, text=True, errors="replace",
                          timeout=timeout, check=True).stdout

def parse_geometry(output):
    rows = []
    valid = 0
    for line in output.splitlines():
        f = line.split(maxsplit=8)
        if len(f) < 8 or not re.fullmatch(r"0x[0-9a-fA-F]{1,8}", f[0]):
            continue
        try:
            desk, x, y, w, h = map(int, f[1:6])
        except ValueError:
            continue
        valid += 1
        app = CLASS_MAP.get(f[6].lower())
        if app and desk >= -1 and w > 1 and h > 1:
            rows.append({"id": f[0], "app": app, "desk": desk, "rect": [x,y,w,h]})
    if not valid:
        fail("No valid geometry records.")
    if len(rows) > WINDOW_LIMIT:
        fail("Too many supported windows for safe layout capture.")
    return rows

def valid_rect(r):
    return (isinstance(r,list) and len(r)==4 and
            all(type(v) is int and abs(v)<=100000 for v in r) and
            r[2]>0 and r[3]>0)

def parse_monitors(output):
    monitors = []
    primary = None
    for line in output.splitlines():
        match = re.search(r"^\s*\d+:\s+(\S+)\s+(\d+)/\d+x(\d+)/\d+([+-]\d+)([+-]\d+)", line)
        if match:
            flags,w,h,x,y = match.groups()
            rect = [int(x),int(y),int(w),int(h)]
            if not valid_rect(rect):
                continue
            if rect not in monitors:
                monitors.append(rect)
            if "*" in flags:
                primary = rect
    if not monitors:
        fail("No active monitor geometry.")
    return monitors, primary or monitors[0]

def parse_workspaces(output):
    desks = {}
    active = None
    for line in output.splitlines():
        m = re.match(r"^\s*(\d+)\s+([*-])\s+DG:\s*\d+x\d+\s+VP:\s*-?\d+,-?\d+\s+WA:\s*(-?\d+),(-?\d+)\s+(\d+)x(\d+)", line)
        if m:
            i,flag,x,y,w,h = m.groups()
            r=[int(x),int(y),int(w),int(h)]
            if valid_rect(r):
                desks[int(i)] = r
                if flag == "*":
                    active = int(i)
    if not desks or active not in desks:
        fail("Workspaces unavailable.")
    return desks, active

def overlap(a,b):
    x=max(a[0],b[0]); y=max(a[1],b[1])
    w=min(a[0]+a[2],b[0]+b[2])-x
    h=min(a[1]+a[3],b[1]+b[3])-y
    return [x,y,w,h] if w>0 and h>0 else None

def area(r):
    return r[2]*r[3] if r else 0

def choose_monitor(rect, monitors, primary):
    best=max(monitors,key=lambda m: area(overlap(m,rect)))
    return best if overlap(best,rect) else primary

def map_rect(rect, old_mon, monitors, primary, workarea):
    if old_mon in monitors:
        target=old_mon
    else:
        target=choose_monitor(old_mon,monitors,primary)
    safe=overlap(target,workarea)
    if not safe:
        safe=overlap(primary,workarea)
        if not safe:
            safe=next((r for m in monitors if (r:=overlap(m,workarea))),None)
        if not safe:
            fail("No visible monitor work area.")
    if target==old_mon and overlap(target,workarea):
        x,y,w,h=rect
    else:
        x=target[0]+round((rect[0]-old_mon[0])*target[2]/old_mon[2])
        y=target[1]+round((rect[1]-old_mon[1])*target[3]/old_mon[3])
        w=round(rect[2]*target[2]/old_mon[2])
        h=round(rect[3]*target[3]/old_mon[3])
    # Leave a small border for window decorations; never send negative/sentinel sizes.
    w=max(1,min(w,max(1,safe[2]-16)))
    h=max(1,min(h,max(1,safe[3]-32)))
    x=max(safe[0],min(x,safe[0]+safe[2]-w))
    y=max(safe[1],min(y,safe[1]+safe[3]-h))
    # wmctrl treats -1 as "leave unchanged" rather than a coordinate.
    if x == -1 and safe[2] > w:
        x = 0 if safe[0]+safe[2]-w >= 0 else -2
    if y == -1 and safe[3] > h:
        y = 0 if safe[1]+safe[3]-h >= 0 else -2
    return [x,y,w,h]

def window_state(wid):
    out=xquery([XPROP,"-id",wid,"_NET_WM_STATE"],timeout=1)
    if "_NET_WM_STATE(ATOM)" not in out:
        if "not found" in out or "no such atom" in out:
            return []
        fail("Window state unavailable.")
    atoms=set(re.findall(r"_NET_WM_STATE_[A-Z_]+",out))
    return [s for s,a in zip(STATES,("_NET_WM_STATE_MAXIMIZED_HORZ","_NET_WM_STATE_MAXIMIZED_VERT","_NET_WM_STATE_FULLSCREEN","_NET_WM_STATE_HIDDEN")) if a in atoms]

def query_layout():
    if not os.environ.get("DISPLAY") or os.environ.get("XDG_SESSION_TYPE","x11")!="x11":
        fail("X11 desktop required.")
    windows=parse_geometry(xquery([WMCTRL,"-lGx"]))
    monitors,primary=parse_monitors(xquery([XRANDR,"--listactivemonitors"]))
    desks,active=parse_workspaces(xquery([WMCTRL,"-d"]))
    return windows,monitors,primary,desks,active

def capture_layout(apps):
    windows,monitors,primary,desks,active=query_layout()
    if sorted({w["app"] for w in windows})!=sorted(apps):
        fail("Window set changed during snapshot.")
    records=[]
    for w in windows:
        if STOP.exists():
            fail("Stop requested.")
        flags=window_state(w["id"])
        records.append({"app":w["app"],"desk":w["desk"],"rect":w["rect"],
                        "monitor":choose_monitor(w["rect"],monitors,primary),"state":flags})
    return {"schema":1,"apps":sorted(apps),"active":active,"windows":records}

def validate_layout(d):
    if not isinstance(d,dict) or set(d)!={"schema","apps","active","windows"} or type(d["schema"]) is not int or d["schema"]!=1:
        fail("Invalid layout schema.")
    apps=d["apps"]
    ws=d["windows"]
    if not isinstance(apps,list) or any(not isinstance(a,str) or a not in APPS for a in apps) or len(set(apps))!=len(apps):
        fail("Invalid layout apps.")
    if type(d["active"]) is not int or not 0<=d["active"]<=1000 or not isinstance(ws,list) or len(ws)>WINDOW_LIMIT:
        fail("Invalid layout workspace or window limit.")
    for w in ws:
        if not isinstance(w,dict) or set(w)!={"app","desk","rect","monitor","state"} or w["app"] not in apps:
            fail("Invalid layout record.")
        if type(w["desk"]) is not int or not -1<=w["desk"]<=1000 or not valid_rect(w["rect"]) or not valid_rect(w["monitor"]):
            fail("Invalid window geometry.")
        states=w["state"]
        if not isinstance(states,list) or any(not isinstance(s,str) or s not in STATES for s in states) or len(set(states))!=len(states):
            fail("Invalid window state.")
    if sorted({w["app"] for w in ws})!=sorted(apps):
        fail("Layout apps mismatch.")
    return d

def read_layout():
    p=layout_path()
    check_private_file(p)
    if not p.exists():
        return None
    if p.stat().st_size>LAYOUT_MAX:
        fail("Layout exceeds size limit.")
    return validate_layout(json.loads(p.read_text()))

def save_layout(apps):
    try:
        d=validate_layout(capture_layout(apps))
        p=layout_path()
        try:
            previous=read_layout()
        except (RuntimeError,ValueError,OSError):
            previous=None
        if d!=previous:
            write_atomic(p,(json.dumps(d,separators=(",",":"))+"\n").encode())
        return True
    except (RuntimeError,ValueError,OSError,subprocess.SubprocessError):
        return False

def wm_action(*args):
    subprocess.run([WMCTRL,*args],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2,check=True)

def restore_window(wid, saved, monitors, primary, desks, active):
    if saved["desk"]==-1:
        return False  # Don't change sticky windows.
    desk=saved["desk"] if saved["desk"] in desks else active
    flags=saved["state"]
    r=map_rect(saved["rect"],saved["monitor"],monitors,primary,desks[desk])
    # Remove state constraints before applying position. No title or app arguments used.
    wm_action("-ir",wid,"-b","remove,fullscreen,maximized_vert")
    wm_action("-ir",wid,"-b","remove,maximized_horz")
    wm_action("-ir",wid,"-t",str(desk))
    time.sleep(.08)
    wm_action("-ir",wid,"-e","0,"+",".join(map(str,r)))
    if "max_h" in flags:
        wm_action("-ir",wid,"-b","add,maximized_horz")
    if "max_v" in flags:
        wm_action("-ir",wid,"-b","add,maximized_vert")
    if "fullscreen" in flags:
        wm_action("-ir",wid,"-b","add,fullscreen")
    if "hidden" in flags and os.path.isfile(XDOTOOL) and os.access(XDOTOOL,os.X_OK):
        subprocess.run([XDOTOOL,"windowminimize",wid],stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,timeout=2,check=True)
    return True

def restore_layout():
    with locked(DATA_LOCK):
        if STOP.exists():
            return 0
        data=read_snapshot()
        d=read_layout()
        if not data or not d or sorted(data["apps"])!=sorted(d["apps"]):
            return 0
        windows,monitors,primary,desks,active=query_layout()
        restored=0
        for app in d["apps"]:
            # No title/URL matching: when multiple windows are ambiguous, leave native layout alone.
            old=[w for w in d["windows"] if w["app"]==app]
            new=[w for w in windows if w["app"]==app]
            if len(old)!=1 or len(new)!=1 or new[0]["desk"]==-1 or STOP.exists():
                continue
            try:
                if restore_window(new[0]["id"],old[0],monitors,primary,desks,active):
                    restored+=1
            except (RuntimeError,ValueError,OSError,subprocess.SubprocessError):
                continue
        if restored and not STOP.exists() and d["active"] in desks:
            wm_action("-s",str(d["active"]))
        return restored


# Phase 3B — separate, local-only context store. Nothing from the previous shell
# command line, environment, history or terminal output is read.
import ast
from urllib.parse import urlsplit, unquote

GDBUS = "/usr/bin/gdbus"
CONTEXT_APPS = ("terminal", "nemo")
CONTEXT_LIMIT = 8
CONTEXT_MAX_BYTES = 65536
LOCAL_FS = {"ext2","ext3","ext4","btrfs","xfs","f2fs","zfs","jfs","reiserfs","overlay","tmpfs"}
SHELLS = {"bash","dash","sh","zsh","fish","ksh","tcsh","csh"}
SOURCES = {"auto","pinned","unavailable","absent","auto-title","auto-title-partial"}

def context_path():
    return STATE / "context-v1.json"

def pins_path():
    return STATE / "context-pins-v1.json"

def disabled_path():
    return STATE / "context-disabled"

def mount_table():
    mounts=[]
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        left,sep,right=line.partition(" - ")
        fields=left.split()
        if sep and len(fields)>=5 and right.split():
            path=re.sub(r"\\([0-7]{3})",lambda x:chr(int(x.group(1),8)),fields[4])
            mounts.append((Path(path),right.split()[0]))
    if not mounts: fail("Mount metadata unavailable.")
    return mounts

def path_shape(value):
    if (not isinstance(value,str) or not value.startswith("/") or len(value)>4096
        or any(ord(c)<32 or ord(c)==127 or 0xD800<=ord(c)<=0xDFFF for c in value)
        or value.endswith(" (deleted)")):
        return None
    if any(p in (".","..") for p in value.split("/")):
        return None
    p=Path(value)
    try: rel=p.relative_to(HOME)
    except ValueError: return None
    if any(part.startswith(".") for part in rel.parts):
        return None
    return p

def local_directory(value, mounts=None):
    """Reject hidden directories, symlinks, remote/unknown mounts, files and traversal.
    Check mount metadata before filesystem traversal; open directories without following symlinks.
    """
    p=path_shape(value)
    if p is None: return None
    try:
        mounts=mount_table() if mounts is None else mounts
        # Check all ancestors for non-local mounts so autofs/FUSE never gets walked.
        for ancestor in [*reversed(p.parents),p]:
            matches=[(m,t) for m,t in mounts if ancestor==m or m in ancestor.parents]
            if not matches or max(matches,key=lambda pair:len(pair[0].parts))[1] not in LOCAL_FS:
                return None
        fd=os.open("/",os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC)
        try:
            for part in p.parts[1:]:
                nxt=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
                os.close(fd);fd=nxt
            if not os.access(p,os.X_OK): return None
        finally:
            os.close(fd)
        return str(p)
    except (OSError,RuntimeError,ValueError):
        return None

def parse_context_windows(output):
    result={a:[] for a in CONTEXT_APPS}
    valid=0
    for line in output.splitlines():
        fields=line.split(maxsplit=5)
        if len(fields)<5 or not re.fullmatch(r"0x[0-9a-fA-F]{1,8}",fields[0]):continue
        try: desk,pid=int(fields[1]),int(fields[2])
        except ValueError:continue
        valid+=1
        app=CLASS_MAP.get(fields[3].lower())
        if app in result and pid>0:
            result[app].append(pid)
    if not valid: fail("No valid X11 process records.")
    return result

def process_exe(pid):
    p=Path("/proc")/str(pid)
    if p.stat().st_uid!=os.getuid():return None
    return os.readlink(p/"exe")

def terminal_children(pid):
    exe=process_exe(pid)
    if exe not in ("/usr/libexec/gnome-terminal-server","/usr/lib/gnome-terminal/gnome-terminal-server","/usr/bin/gnome-terminal-server"):
        return []
    children=set()
    readable=False
    tasks=Path("/proc")/str(pid)/"task"
    task_ids=list(tasks.iterdir())
    if len(task_ids)>64:return []
    for task in task_ids:
        try:
            child_ids=(task/"children").read_text().split()
            readable=True
            for child in child_ids:
                if child.isdecimal() and len(child)<12:children.add(int(child))
        except OSError:continue
    # Some kernels/sandboxes omit task/children. Bounded same-UID stat scan fallback.
    if not readable:
        count=0
        for entry in Path("/proc").iterdir():
            if not entry.name.isdecimal():continue
            count+=1
            if count>4096:return []
            try:
                if entry.stat().st_uid!=os.getuid():continue
                fields=(entry/"stat").read_text().rsplit(")",1)[1].split()
                if int(fields[1])==pid:children.add(int(entry.name))
            except (OSError,ValueError,IndexError):continue
    if len(children)>64:return []
    results=[]
    for child in sorted(children):
        p=Path("/proc")/str(child)
        try:
            exe=process_exe(child)
            if not exe or Path(exe).parent not in (Path("/usr/bin"),Path("/bin")) or Path(exe).name not in SHELLS:continue
            stat_fields=(p/"stat").read_text().rsplit(")",1)[1].split()
            # Direct child and actual terminal attachment; never traverse child commands.
            if int(stat_fields[1])!=pid or int(stat_fields[4])==0:continue
            results.append((child,os.readlink(p/"cwd")))
        except (OSError,ValueError,IndexError):continue
    return results

def terminal_locations(pids,mounts):
    shells={}
    for pid in sorted(set(pids)):
        try:shells.update(terminal_children(pid))
        except OSError:continue
    if not shells or len(shells)>CONTEXT_LIMIT:return []
    # A known shell whose directory is unsafe/missing is represented by safe home,
    # not its original path. One restored window per detected direct shell.
    home=local_directory(str(HOME),mounts)
    result=[local_directory(p,mounts) or home for p in shells.values()]
    return result if all(result) else []

def dbus_call(dest,path,method,*args):
    return xquery([GDBUS,"call","--session","--timeout","2","--dest",dest,
                   "--object-path",path,"--method",method,*args],timeout=3)

def dbus_owner_pid():
    out=dbus_call("org.freedesktop.DBus","/org/freedesktop/DBus",
                  "org.freedesktop.DBus.GetNameOwner","org.freedesktop.FileManager1")
    match=re.fullmatch(r"\(['\"](:[0-9]+\.[0-9]+)['\"],\)\s*",out)
    if not match:fail("File manager bus owner unavailable.")
    owner=match.group(1)
    out=dbus_call("org.freedesktop.DBus","/org/freedesktop/DBus",
                  "org.freedesktop.DBus.GetConnectionUnixProcessID",owner)
    match=re.fullmatch(r"\(uint32 ([0-9]+),\)\s*",out)
    if not match:fail("File manager bus PID unavailable.")
    return owner,int(match.group(1))

def parse_location_variant(output,expected_windows=None):
    if len(output)>16384:fail("File manager reply exceeds limit.")
    match=re.fullmatch(r"\(<(.*?)>,\)\s*",output,flags=re.S)
    if not match:fail("Invalid location reply.")
    payload=match.group(1)
    payload=re.sub(r"^@(?:as|a\{sas\})\s+","",payload)
    # Python literal syntax is a strict subset for the expected GVariant string arrays.
    obj=ast.literal_eval(payload)
    if isinstance(obj,dict):
        if expected_windows is not None and len(obj)!=expected_windows:fail("Location/window count mismatch.")
        if len(obj)>CONTEXT_LIMIT or any(not isinstance(k,str) or not isinstance(v,list) for k,v in obj.items()):
            fail("Invalid location map.")
        obj=[x for values in obj.values() for x in values]
    if not isinstance(obj,list) or not 1<=len(obj)<=CONTEXT_LIMIT or any(not isinstance(v,str) for v in obj):
        fail("Invalid location array.")
    return obj

def file_uri_path(uri):
    try:
        u=urlsplit(uri)
        if u.scheme!="file" or u.netloc or u.query or u.fragment or re.search(r"%(?![0-9A-Fa-f]{2})",u.path):return None
        p=unquote(u.path,encoding="utf-8",errors="strict")
        return None if p.startswith("//") else p
    except (ValueError,UnicodeError):return None

def nemo_locations(pids,mounts):
    # Query only an existing session-bus owner, never auto-start another file manager.
    owner,pid=dbus_owner_pid()
    if pid not in pids or process_exe(pid)!="/usr/bin/nemo":return []
    for prop in ("OpenWindowsWithLocations","OpenLocations"):
        try:
            out=dbus_call(owner,"/org/freedesktop/FileManager1","org.freedesktop.DBus.Properties.Get",
                          "org.freedesktop.FileManager1",prop)
            uris=parse_location_variant(out,len(pids) if prop=="OpenWindowsWithLocations" else None)
            # Unknown tab/window associations are not inferred from counts.
            if prop=="OpenLocations" and len(uris)!=len(pids):continue
            home=local_directory(str(HOME),mounts)
            paths=[local_directory(file_uri_path(u),mounts) or home for u in uris]
            return paths if all(paths) else []
        except (OSError,RuntimeError,ValueError,SyntaxError,subprocess.SubprocessError):continue
    return []

# Phase 3B: opt-in Nemo full-path title source, verified on Nemo 6.6.3.
# Only the extracted, revalidated local path is retained; no whole title is saved.
GSETTINGS="/usr/bin/gsettings"
TITLE_SOURCES={"auto-title","auto-title-partial"}

def title_enabled_path():
    return STATE / "nemo-title-opt-in"

def title_opted_in():
    try:
        p=title_enabled_path()
        check_private_file(p)
        if not p.is_file() or p.stat().st_mode & 0o077 or p.stat().st_nlink!=1 or p.stat().st_size>64:
            return False
        return p.read_bytes()==b"enabled\n"
    except (OSError,RuntimeError):
        return False

def nemo_path_title_preference():
    try:
        return xquery([GSETTINGS,"get","org.nemo.preferences","show-full-path-titles"],timeout=2).strip()=="true"
    except (OSError,RuntimeError,ValueError,subprocess.SubprocessError):
        return False

def nemo_title_ready():
    return not disabled_path().exists() and title_opted_in() and nemo_path_title_preference()

def title_candidate(title):
    """Only the observed label-space-hyphen-space-absolute-path format.
    Multiple plausible absolute suffixes are ambiguous, so reject rather than guessing.
    """
    if not isinstance(title,str) or len(title)>8192 or any(ord(c)<32 or ord(c)==127 for c in title):
        return None
    candidates=[]
    for match in re.finditer(r" - ",title):
        raw=title[match.end():]
        if match.start()>0 and raw.startswith("/") and not raw.startswith("//"):
            # Count absolute suffixes before validation, even if outside home.
            candidates.append(raw)
    if len(candidates)!=1:return None
    return candidates[0] if path_shape(candidates[0]) is not None else None

def nemo_title_locations(output,pids,mounts):
    """Return validated paths and exact count of title-derived windows.
    For an unmatched window (e.g. Home title), open local home instead.
    If no title is successfully decoded, let existing D-Bus/pinned fallback run.
    """
    if not nemo_title_ready():return [],0
    windows={}
    expected=set(pids)
    valid_pid={}
    home=local_directory(str(HOME),mounts)
    if not home or not pids or len(pids)>CONTEXT_LIMIT:return [],0
    for line in output.splitlines():
        f=line.split(maxsplit=5)
        if len(f)<4 or f[3].lower()!="nemo.nemo":continue
        if len(f)<5 or not re.fullmatch(r"0x[0-9a-fA-F]{1,8}",f[0]):return [],0
        try:
            pid=int(f[2]);desk=int(f[1])
        except ValueError:return [],0
        if pid not in expected or f[0] in windows:return [],0
        if pid not in valid_pid:
            try:valid_pid[pid]=process_exe(pid)=="/usr/bin/nemo"
            except OSError:valid_pid[pid]=False
        if not valid_pid[pid]:return [],0
        raw=title_candidate(f[5]) if len(f)==6 else None
        path=local_directory(raw,mounts) if raw is not None else None
        windows[f[0]]=(pid,path)
    # Compare multiset: distinct windows can share a PID; missing/extra records fail closed.
    if sorted(pid for pid,path in windows.values())!=sorted(pids):return [],0
    detected=sum(path is not None for pid,path in windows.values())
    if not detected:return [],0
    return [path or home for pid,path in windows.values()],detected

def nemo_title_control(action,values):
    if values:fail("Nemo title controls take no arguments.")
    with locked(DATA_LOCK):
        if action=="nemo-title-enable":
            if disabled_path().exists():fail("Context capture disabled; enable context capture first.")
            if not nemo_path_title_preference():
                fail("Nemo full-path titles are not enabled. Set the visual preference explicitly first.")
            write_atomic(title_enabled_path(),b"enabled\n")
            print("Nemo title capture enabled. Application preference unchanged.")
        elif action=="nemo-title-disable":
            check_private_file(title_enabled_path());title_enabled_path().unlink(missing_ok=True)
            check_private_file(context_path());context_path().unlink(missing_ok=True)
            print("Nemo title capture disabled; context snapshot cleared. Application preference unchanged.")
        elif action=="nemo-title-check":
            if not nemo_title_ready():
                print("Nemo title capture not ready (opt-in or visual preference missing).")
                return
            raw=xquery([WMCTRL,"-lpx"])
            pids=parse_context_windows(raw)["nemo"]
            paths,detected=nemo_title_locations(raw,pids,mount_table())
            print("Nemo windows:",len(pids))
            print("Title-derived locations:",detected)
            print("Home fallback windows:",len(paths)-detected)
            print("Title capture usable:",bool(paths))


def private_json(path):
    check_private_file(path)
    if not path.exists():return None
    st=path.stat()
    if st.st_mode & 0o077 or st.st_nlink!=1 or st.st_size>CONTEXT_MAX_BYTES:
        fail("Private context metadata invalid.")
    return json.loads(path.read_text())

def valid_paths(paths):
    return isinstance(paths,list) and len(paths)<=CONTEXT_LIMIT and all(path_shape(p) is not None for p in paths)

def read_pins():
    data=private_json(pins_path())
    if data is None:return {}
    if not isinstance(data,dict) or any(a not in CONTEXT_APPS or not valid_paths(p) or not p for a,p in data.items()):
        fail("Invalid pinned context.")
    return data

def read_context():
    data=private_json(context_path())
    if data is None:return None
    if (not isinstance(data,dict) or set(data)!={"schema","apps","locations","sources"}
        or type(data["schema"]) is not int or data["schema"]!=1):
        fail("Invalid context schema.")
    apps=data["apps"];loc=data["locations"];src=data["sources"]
    if (not isinstance(apps,list) or any(not isinstance(a,str) or a not in APPS for a in apps)
        or len(set(apps))!=len(apps) or not isinstance(loc,dict) or not isinstance(src,dict)
        or set(loc)!=set(CONTEXT_APPS) or set(src)!=set(CONTEXT_APPS)):
        fail("Invalid context application set.")
    for a in CONTEXT_APPS:
        if not valid_paths(loc[a]) or not isinstance(src[a],str) or src[a] not in SOURCES:
            fail("Invalid context locations.")
        if a not in apps and (loc[a] or src[a]!="absent"):fail("Context application absent.")
        if a!="nemo" and src[a] in TITLE_SOURCES:fail("Title source only applies to Nemo.")
        if a in apps and (src[a]=="absent" or bool(loc[a])!=(src[a] in {"auto","pinned"}|TITLE_SOURCES)):
            fail("Context source mismatch.")
    return data

def capture_context(apps):
    if disabled_path().exists():return False
    if not any(a in apps for a in CONTEXT_APPS):
        return {"schema":1,"apps":sorted(apps),"locations":{a:[] for a in CONTEXT_APPS},"sources":{a:"absent" for a in CONTEXT_APPS}}
    mounts=mount_table()
    raw_windows=xquery([WMCTRL,"-lpx"])
    windows=parse_context_windows(raw_windows)
    try:pins=read_pins()
    except (OSError,RuntimeError,ValueError):pins={}
    data={"schema":1,"apps":sorted(apps),"locations":{},"sources":{}}
    for a in CONTEXT_APPS:
        paths=[];source="absent"
        if a in apps:
            source="unavailable"
            try:
                if windows[a]:
                    if a=="nemo":
                        paths,detected=nemo_title_locations(raw_windows,windows[a],mounts)
                        if paths:source="auto-title" if detected==len(paths) else "auto-title-partial"
                    if not paths:
                        paths=(terminal_locations if a=="terminal" else nemo_locations)(windows[a],mounts)
            except (OSError,RuntimeError,ValueError,subprocess.SubprocessError):pass
            if paths:
                if source not in TITLE_SOURCES:source="auto"
            elif pins.get(a):
                paths=[local_directory(p,mounts) for p in pins[a]]
                paths=[p for p in paths if p is not None]
                if paths:source="pinned"
        data["locations"][a]=paths
        data["sources"][a]=source
    return data

def save_context(apps):
    try:
        data=capture_context(apps)
        if data is False:return False
        try:old=read_context()
        except (ValueError,OSError,RuntimeError):old=None
        if data!=old:write_atomic(context_path(),(json.dumps(data,ensure_ascii=True,separators=(",",":"))+"\n").encode())
        return True
    except (RuntimeError,ValueError,OSError,subprocess.SubprocessError):
        # Don't reuse stale context for a later unchanged application set.
        check_private_file(context_path())
        context_path().unlink(missing_ok=True)
        return False

def ux_flag(name):
    return STATE / name

def normal_shell():
    try:
        p=ux_flag("normal-shell")
        check_private_file(p)
        return p.is_file() and p.stat().st_mode & 0o077 == 0 and p.stat().st_size == 8 and p.read_bytes()==b"enabled\n"
    except (OSError,RuntimeError):
        return False

def context_argv(app,cmd,directory):
    # directory is a validated, absolute local path. Never interpolate into a shell.
    if app=="terminal":
        return [cmd,"--window","--working-directory="+directory,"--","/usr/bin/env",
                "-u","BASH_ENV","-u","ENV","-u","PROMPT_COMMAND","-u","PS1","-u","PS0",
                "-u","PS2","-u","SHELLOPTS","-u","BASHOPTS","/bin/bash"] + (["-i"] if normal_shell() else ["--noprofile","--norc","-i"])
    if app=="nemo":
        return [cmd,"--no-default-window",Path(directory).as_uri()]
    fail("Unsupported context app.")

def launch_argv(argv):
    subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL,start_new_session=True,close_fds=True)

def restore_context_app(app,cmd,data,apps):
    if disabled_path().exists():data=None
    if app=="nemo" and data and data["sources"]["nemo"] in TITLE_SOURCES and not nemo_title_ready():
        data=None
    try:mounts=mount_table()
    except (OSError,RuntimeError):return False
    home=local_directory(str(HOME),mounts)
    if not home:return False
    paths=data["locations"][app] if data and sorted(apps)==data["apps"] else []
    # Validate again at launch time; missing/changed/unsafe locations go to local home.
    paths=[local_directory(p,mounts) or home for p in paths] or [home]
    for p in paths[:CONTEXT_LIMIT]:
        if STOP.exists():break
        launch_argv(context_argv(app,cmd,p))
    return True

def context_control(action,values):
    with locked(DATA_LOCK):
        if action=="context-pin":
            if len(values)<2 or values[0] not in CONTEXT_APPS or len(values)-1>CONTEXT_LIMIT:
                fail("Use context-pin terminal|nemo /absolute/local/folder [more folders].")
            if disabled_path().exists():fail("Context capture disabled; enable it first.")
            mounts=mount_table()
            paths=[local_directory(v,mounts) for v in values[1:]]
            if not all(paths):fail("One or more folders are not permitted local directories.")
            pins=read_pins();pins[values[0]]=paths
            write_atomic(pins_path(),(json.dumps(pins,separators=(",",":"))+"\n").encode())
            print("Pinned fallback directories:",len(paths))
        elif action=="context-unpin":
            if len(values)!=1 or values[0] not in CONTEXT_APPS:fail("Use context-unpin terminal|nemo.")
            pins=read_pins();pins.pop(values[0],None)
            write_atomic(pins_path(),(json.dumps(pins,separators=(",",":"))+"\n").encode())
            check_private_file(context_path());context_path().unlink(missing_ok=True)
            print("Pinned fallback cleared.")
        elif action=="context-disable":
            write_atomic(disabled_path(),b"disabled\n")
            for p in (context_path(),pins_path(),title_enabled_path()):
                check_private_file(p);p.unlink(missing_ok=True)
            print("Context capture disabled and saved paths removed.")
        elif action=="context-enable":
            check_private_file(disabled_path());disabled_path().unlink(missing_ok=True)
            print("Context capture enabled.")


# v1.1: separate discovery state; legacy app/layout/context formats remain unchanged.
# Only installed system launchers with a simple executable and verified window PID,
# or Chrome-generated user launchers with strictly validated app ID/profile flags.
import hashlib
import configparser
import shlex

EXTRA_LIMIT = 32
SYSTEM_DESKTOP = Path("/usr/share/applications")
CINNAMON_QUIT = "/usr/bin/cinnamon-session-quit"

def extra_path():
    return STATE / "discovered-v1.json"

def trusted_path(path, uid):
    # Do not trust symlinked launchers or writable ancestors.
    try:
        s=path.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=uid or s.st_mode & 0o022 or s.st_size>65536:
            return False
        for parent in path.parents:
            p=parent.lstat()
            if not stat.S_ISDIR(p.st_mode) or p.st_uid not in (0,uid) or p.st_mode & 0o022:
                return False
        return True
    except OSError:
        return False

def trusted_executable(value):
    if re.fullmatch(r"[A-Za-z0-9_.+-]+", value):
        value="/usr/bin/"+value
    if not re.fullmatch(r"/usr/bin/[A-Za-z0-9_.+-]+|/opt/google/chrome/google-chrome",value):
        return None
    try:
        p=Path(value)
        real=p.resolve(strict=True)
        s=real.stat()
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_mode & 0o022 or not os.access(p,os.X_OK):
            return None
        for parent in (*p.parents,*real.parents):
            st=parent.stat()
            if st.st_uid!=0 or st.st_mode & 0o022:
                return None
        # Root-owned symlinks only.
        if p.lstat().st_uid!=0:
            return None
        return str(p)
    except (OSError,RuntimeError):
        return None

def read_launcher(path, user=False):
    if not trusted_path(path,os.getuid() if user else 0):
        return None
    try:
        raw=path.read_bytes()
        if len(raw)>65536:return None
        cfg=configparser.ConfigParser(interpolation=None,strict=True)
        cfg.optionxform=str
        cfg.read_string(raw.decode("utf-8"))
        d=cfg["Desktop Entry"]
        if d.get("Type")!="Application" or d.get("Hidden","false").lower()=="true" or d.get("Terminal","false").lower()=="true":
            return None
        # Never replay Desktop Actions, shell syntax, startup hooks, file names or URLs.
        if d.get("Path") or d.get("DBusActivatable","false").lower()=="true" and user:
            return None
        cmd=shlex.split(d.get("Exec",""),posix=True)
        if not cmd:return None
        exe=trusted_executable(cmd[0])
        if not exe or Path(exe).name in {"sh","bash","dash","zsh","fish","env","sudo","pkexec","su","python","python3","perl","ruby","node","flatpak","snap","xdg-open","gio","gdbus","dbus-send"}:return None
        stem=path.stem.lower()
        wc=d.get("StartupWMClass","").lower()
        if user:
            # Chrome/Chromium-created launchers, not arbitrary user .desktop scripts.
            filematch=re.fullmatch(r"(?:chrome|chromium)-([a-p]{32})-(?:default|profile[_ -][0-9]+)",stem)
            if not filematch or exe not in ("/usr/bin/google-chrome","/usr/bin/google-chrome-stable","/opt/google/chrome/google-chrome","/usr/bin/chromium","/usr/bin/chromium-browser"):
                return None
            appid=filematch[1]
            if wc not in ("crx_"+appid,stem):return None
            if stem.startswith("chromium-") != Path(exe).name.startswith("chromium"):return None
            profile=[a for a in cmd[1:] if re.fullmatch(r"--profile-directory=(Default|Profile [0-9]{1,3})",a)]
            if len(cmd)!=3 or len(profile)!=1 or "--app-id="+appid not in cmd[1:]:
                return None
            expected=profile[0].split("=",1)[1].lower().replace(" ","_")
            if stem.replace("-"+appid+"-","/"+appid+"/").split("/")[-1].replace("-","_").replace(" ","_")!=expected:
                return None
            # Chromium uses both the historical crx_ class and the
            # profile-specific desktop basename. Keep legacy hashes stable.
            classes={"crx_"+appid,stem}
            argv=[exe,profile[0],"--app-id="+appid]
            kind="webapp"
        else:
            # Conservative subset of ordinary launchers: no arguments except standard
            # file/URL placeholders, which are intentionally omitted.
            if any(a not in ("%f","%F","%u","%U") for a in cmd[1:]):
                return None
            if d.get("NoDisplay","false").lower()=="true":return None
            if not re.fullmatch(r"[a-z0-9_.+-]{1,160}",stem):return None
            classes={stem}
            if re.fullmatch(r"[a-z0-9_.+-]{1,160}",wc):classes.add(wc)
            if stem in ("org.gnome.epiphany","epiphany","epiphany-browser"):
                classes.update(("epiphany","epiphany-browser","org.gnome.epiphany"))
            # Known core apps use the legacy restoration path.
            if any(c in classes for cls in CLASS_MAP for c in cls.split(".")) or exe in {e for _,es in APPS.values() for e in es}:
                # Do not reject reverse-DNS IDs merely because they contain dots;
                # match only the exact executable or exact legacy class components.
                return None
            argv=[exe]
            kind="native"
        # Save a one-way fingerprint only. Changed launchers fail closed.
        key_classes={"crx_"+appid} if kind=="webapp" else classes
        key=hashlib.sha256((kind+"\0"+path.name+"\0"+"\0".join(argv)+"\0"+",".join(sorted(key_classes))).encode()).hexdigest()
        return {"key":key,"kind":kind,"classes":classes,"argv":argv,"desktop_id":stem}
    except (OSError,ValueError,KeyError,configparser.Error,UnicodeError):
        return None

def launcher_inventory():
    rows=[]
    for directory,user in ((SYSTEM_DESKTOP,False),(HOME/".local/share/applications",True)):
        try:
            for i,p in enumerate(directory.glob("*.desktop")):
                if i>=1024:break
                if user and not re.fullmatch(r"(?:chrome|chromium)-[a-p]{32}-(?:default|profile[_ -][0-9]+)\.desktop",p.name.lower()):continue
                r=read_launcher(p,user)
                if r:rows.append(r)
        except OSError:continue
    return rows

def class_matches(cls,classes):
    return any(cls==c or cls.startswith(c+".") or cls.endswith("."+c) for c in classes)

def gtk_application_id(wid):
    # Query only the application identity, never a title or a URL.
    if not re.fullmatch(r"0x[0-9a-fA-F]{1,8}",wid):fail("Invalid X11 window ID.")
    raw=xquery([XPROP,"-id",wid,"_GTK_APPLICATION_ID"])
    found=re.fullmatch(r'_GTK_APPLICATION_ID\((?:UTF8_STRING|STRING)\) = "([A-Za-z0-9_.+-]{1,160})"\s*',raw)
    return found[1].lower() if found else None

def window_candidates(cls,wid,inventory):
    choices=[r for r in inventory if class_matches(cls,r["classes"])]
    if choices:return choices
    # A GTK native app can have a generic/different WM_CLASS. Require exact
    # installed desktop ID and later the same-user executable identity.
    natives=[r for r in inventory if r["kind"]=="native" and r.get("desktop_id")]
    if not natives:return []
    gtk_id=gtk_application_id(wid)
    return [r for r in natives if gtk_id==r["desktop_id"]]

def window_extra_matches(output,inventory):
    # wmctrl -lpx: only XID, PID and WM_CLASS used, never titles or command lines.
    matched={}; counts={"native":0,"webapp":0}; unknown=0; valid=0
    for line in output.splitlines():
        f=line.split(maxsplit=5)
        if len(f)<5 or not re.fullmatch(r"0x[0-9a-fA-F]{1,8}",f[0]):continue
        try:pid=int(f[2]);int(f[1])
        except ValueError:continue
        valid+=1
        cls=f[3].lower()
        if cls in IGNORED or cls in CLASS_MAP:continue
        # WM_CLASS consists of instance.class. Exact match with either component
        # (including reverse-DNS names); never fuzzy substring matching.
        choices=window_candidates(cls,f[0],inventory)
        if len(choices)!=1 or pid<=0:
            unknown+=1;continue
        r=choices[0]
        try:actual=process_exe(pid)
        except (OSError,ValueError):actual=None
        if not actual:unknown+=1;continue
        try:
            if r["kind"]=="webapp":
                # Chrome's actual browser binary differs from its launcher wrapper.
                allowed=({"/usr/lib/chromium/chromium","/usr/lib/chromium-browser/chromium-browser"} if Path(r["argv"][0]).name.startswith("chromium") else {"/opt/google/chrome/chrome"})
                if str(Path(actual).resolve()) not in allowed:unknown+=1;continue
            elif Path(actual).resolve()!=Path(r["argv"][0]).resolve():
                unknown+=1;continue
        except (OSError,RuntimeError):unknown+=1;continue
        matched[r["key"]]=r
        counts[r["kind"]]+=1
    if not valid:fail("No valid X11 PID records.")
    return matched,counts,unknown

def observe_extras(inventory=None):
    if not os.environ.get("DISPLAY") or os.environ.get("XDG_SESSION_TYPE","x11")!="x11":
        fail("X11 required for discovery.")
    return window_extra_matches(xquery([WMCTRL,"-lpx"]),launcher_inventory() if inventory is None else inventory)

def read_extras():
    p=extra_path()
    check_private_file(p)
    if not p.exists():return []
    s=p.stat()
    if s.st_mode & 0o077 or s.st_nlink!=1 or s.st_size>4096:fail("Unsafe discovery snapshot.")
    data=json.loads(p.read_text())
    if not isinstance(data,dict) or set(data)!={"schema","entries"} or type(data["schema"]) is not int or data["schema"]!=1:
        fail("Invalid discovery snapshot.")
    entries=data["entries"]
    if not isinstance(entries,list) or len(entries)>EXTRA_LIMIT or any(not isinstance(x,str) or not re.fullmatch(r"[0-9a-f]{64}",x) for x in entries) or len(set(entries))!=len(entries):
        fail("Invalid discovery entries.")
    return entries

def save_extras(report=None):
    try:
        matched,counts,unknown=observe_extras()
        entries=sorted(matched)
        if len(entries)>EXTRA_LIMIT:fail("Too many discovered applications.")
        try:previous=read_extras()
        except (OSError,ValueError,RuntimeError):previous=None
        if entries!=previous:
            write_atomic(extra_path(),(json.dumps({"schema":1,"entries":entries},separators=(",",":"))+"\n").encode())
        if report is not None:
            report.update(discovered=len(entries), native_windows=counts["native"], webapp_windows=counts["webapp"], unidentified=unknown)
        return True
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
        return False

def restore_extras():
    with locked(DATA_LOCK):
        if STOP.exists():return 0
        entries=read_extras()
        if not entries:return 0
        inventory=launcher_inventory()
        # Multiple identical keys or class mappings cannot be launched safely.
        result=0
        for key in entries:
            if STOP.exists():break
            candidates=[r for r in inventory if r["key"]==key]
            if len(candidates)!=1:continue
            r=candidates[0]
            if any(other is not r and r["classes"] & other["classes"] for other in inventory):continue
            raw=xquery([WMCTRL,"-lpx"])
            current,_,_=window_extra_matches(raw,inventory)
            if key in current:continue
            # Even an unverified matching window blocks a duplicate launch.
            if any(len(f)>=5 and (class_matches(f[3].lower(),r["classes"]) or
                    (f[3].lower() not in IGNORED and f[3].lower() not in CLASS_MAP and
                     re.fullmatch(r"0x[0-9a-fA-F]{1,8}",f[0]) and r in window_candidates(f[3].lower(),f[0],inventory)))
                   for f in (line.split(maxsplit=5) for line in raw.splitlines())):continue
            # Revalidate live installed launcher before launch (not saved commands).
            refreshed=launcher_inventory()
            if sum(item==r for item in refreshed)!=1 or any(item!=r and item["classes"] & r["classes"] for item in refreshed):continue
            try:
                launch_argv(r["argv"])
                result+=1
            except (OSError,ValueError,RuntimeError):continue
        return result

def discovery_status():
    try:
        saved=len(read_extras())
        inventory=launcher_inventory()
        matched,counts,unknown=observe_extras(inventory)
        print("Eligible installed web app launchers:",sum(r["kind"]=="webapp" for r in inventory))
        print("Discovered saved applications:",saved)
        print("Discovered native windows:",counts["native"])
        print("Discovered Chrome web app windows:",counts["webapp"])
        print("Unrecognized non-core windows:",unknown)
        print("Discovery: active")
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
        print("Discovery: unavailable (no private values printed)")


def read_snapshot():
    check_private_file(SNAP)
    if not SNAP.exists():
        return None
    if SNAP.stat().st_size > MAX_BYTES:
        fail("Snapshot exceeds size limit.")
    data = json.loads(SNAP.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {"schema", "saved_at", "apps"}:
        fail("Invalid snapshot format.")
    apps = data["apps"]
    if type(data["schema"]) is not int or data["schema"] != 1 or type(data["saved_at"]) is not int:
        fail("Unsupported snapshot schema.")
    if not isinstance(apps, list) or len(apps) > len(APPS) or any(not isinstance(a, str) or a not in APPS for a in apps) or len(set(apps)) != len(apps):
        fail("Invalid application list.")
    return data

def save_snapshot(manual=False, report=None):
    with locked(DATA_LOCK):
        if FREEZE.exists() or STOP.exists() or (ux_flag("paused").exists() and not manual):
            return None
        apps, unknown = observe()
        data = {"schema": 1, "saved_at": int(time.time()), "apps": apps}
        # Only write on app-set changes; preserve storage and avoid needless I/O.
        try:
            old = read_snapshot()
        except (ValueError, RuntimeError, OSError):
            old = None
        if old is None or old["apps"] != apps:
            write_atomic(SNAP, (json.dumps(data, separators=(",", ":")) + "\n").encode())
        layout_ok=save_layout(apps)
        context_ok=save_context(apps)
        extra_ok=save_extras() if report is None else save_extras(report=report)
        if report is not None:
            report.update(apps=apps, layout_ok=bool(layout_ok), context_ok=bool(context_ok), discovery_ok=bool(extra_ok), context_disabled=disabled_path().exists())
        return apps, unknown

def launch(cmd):
    subprocess.Popen([cmd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)

def restore():
    # Failure to query the window list means no launching (fail closed).
    with locked(DATA_LOCK):
        if STOP.exists():
            return []
        data = read_snapshot()
        if not data:
            return []
        try:
            context=read_context()
        except (OSError,ValueError,RuntimeError):
            context=None
        started = []
        for app in data["apps"]:
            if STOP.exists():
                break
            current, _ = observe()
            if app in current:
                continue
            cmd = executable(app)
            if cmd:
                if app in CONTEXT_APPS:
                    try:
                        if restore_context_app(app,cmd,context,data["apps"]):
                            started.append(app)
                    except (OSError,ValueError,RuntimeError):
                        continue
                else:
                    launch(cmd)
                    started.append(app)
        return started

def stop_requested():
    return STOP.exists()

def wait_interruptible(seconds):
    deadline = time.monotonic() + seconds
    while not stop_requested() and time.monotonic() < deadline:
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    return stop_requested()

def core_daemon(no_restore=False):
    ensure_state()
    try:
        with locked(LOCK, nonblocking=True), tray_child():
            if STOP.exists():
                return
            if not no_restore:
                # A fresh login resumes automatic snapshots after a manual freeze.
                with locked(DATA_LOCK):
                    FREEZE.unlink(missing_ok=True)
                    skip = SKIP.exists()
                    SKIP.unlink(missing_ok=True)
                if wait_interruptible(START_DELAY):
                    return
                if not skip:
                    try:
                        restore()
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                        # No launch on malformed snapshot or unavailable display.
                        pass
                # Leave native applications time to finish launching before snapshot.
                if wait_interruptible(START_DELAY):
                    return
                if not skip:
                    extra_started=0
                    try:
                        extra_started=restore_extras()
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                        pass
                    try:
                        restore_layout()
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                        pass
                    # Do not overwrite discovered identities before launched windows appear.
                    if extra_started and wait_interruptible(START_DELAY):
                        return
            while not stop_requested():
                try:
                    save_snapshot()
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    pass
                if wait_interruptible(INTERVAL):
                    break
    except BlockingIOError:
        return

@contextlib.contextmanager
def tray_child():
    proc=None
    if os.environ.get("DISPLAY") and PROGRAM.is_file() and not STOP.exists():
        try:
            proc=subprocess.Popen([PYTHON,str(PROGRAM),"tray",str(os.getpid())],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,close_fds=True)
        except OSError:
            pass
    try:
        yield
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=3)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()

def daemon(no_restore=False):
    core_daemon(no_restore)

def restart_session(fresh=False):
    # Only called after explicit confirmation; never force shutdown.
    freeze_snapshot()
    try:
        with locked(DATA_LOCK):
            if fresh: write_atomic(SKIP,b"skip\n")
            else: SKIP.unlink(missing_ok=True)
        # Let Cinnamon negotiate session shutdown; no forced termination.
        if not os.access(CINNAMON_QUIT,os.X_OK):
            fail("Cinnamon restart unavailable; use prepare-restart then normal desktop restart.")
        subprocess.run([CINNAMON_QUIT,"--reboot"],check=True,timeout=20)
        print("Confirm restart in Cinnamon. If canceled, choose Resume automatic snapshots.")
    except (OSError,RuntimeError,subprocess.SubprocessError):
        with locked(DATA_LOCK):
            FREEZE.unlink(missing_ok=True)
            SKIP.unlink(missing_ok=True)
        raise

APP_LABELS = {"firefox":"Firefox","terminal":"Terminal","nemo":"Files (Nemo)","xed":"Text Editor",
    "libreoffice":"LibreOffice","thunderbird":"Thunderbird","chromium":"Chromium","chrome":"Google Chrome",
    "vlc":"VLC","atril":"Atril","evince":"Document Viewer","xviewer":"Image Viewer","pix":"Pix","calculator":"Calculator"}

def counted(n, noun):
    return f"{n} {noun}"+("" if n==1 else "s")

def friendly_snapshot():
    details={}
    result=save_snapshot(manual=True,report=details)
    if result is None:
        return "Session not saved","A restart may be pending or Session Manager is stopping. If you canceled the restart, choose Resume automatic snapshots.",True
    labels=", ".join(APP_LABELS.get(a,"Supported app") for a in details["apps"]) or "None"
    lines=[f'{counted(len(details["apps"]), "standard app")} saved: {labels}.']
    if details["discovery_ok"]:
        lines.append(f'{counted(details["discovered"], "additional app")} saved automatically.')
        lines.append(f'Web apps recognized: {counted(details["webapp_windows"], "window")}.')
        if details["unidentified"]:
            lines.append(f'{counted(details["unidentified"], "other window")} not identified safely (may include system dialogs).')
    else:
        lines.append("Additional application discovery could not be updated.")
    lines.append("Window layout: "+("saved" if details["layout_ok"] else "not updated")+".")
    lines.append("Folder and terminal context: "+("disabled" if details["context_disabled"] else "saved where supported" if details["context_ok"] else "not updated")+".")
    warning=not details["discovery_ok"] or not details["layout_ok"] or (not details["context_disabled"] and not details["context_ok"]) or details.get("unidentified",0)>0
    return ("Session saved with limitations" if warning else "Session saved"),"\n".join(lines),warning

def friendly_status():
    data=read_snapshot()
    lines=["Automatic saving is "+("paused." if ux_flag("paused").exists() or FREEZE.exists() else "on."),
        "Next login: "+("start fresh." if SKIP.exists() else "restore saved apps."),
        "Saved standard apps: "+(", ".join(APP_LABELS.get(a,"Supported app") for a in data["apps"]) if data and data["apps"] else "None")+".",
        "Additional saved apps: "+str(len(read_extras()))+".",
        "Terminal mode: "+("normal Bash" if normal_shell() else "safe shell")+".",
        "Version "+VERSION+"."]
    try:
        _,counts,unknown=observe_extras()
        lines.append(f'Additional apps open: {counted(counts["native"], "native window")}, {counted(counts["webapp"], "web app window")}.')
        if unknown:lines.append(f'{counted(unknown, "other window")} not identified safely.')
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
        lines.append("Additional app detection is temporarily unavailable.")
    return "Session status","\n".join(lines),False

def tray(parent):
    import gi
    gi.require_version("Gtk","3.0")
    from gi.repository import Gtk, GLib
    icon=Gtk.StatusIcon.new_from_icon_name("document-save")
    icon.set_tooltip_text("Lightweight Session Manager")
    icon.set_visible(True)
    busy=[False]
    def dialog(title, message, question=False, warning=False):
        kind=Gtk.MessageType.QUESTION if question else Gtk.MessageType.WARNING if warning else Gtk.MessageType.INFO
        d=Gtk.MessageDialog(message_type=kind,buttons=Gtk.ButtonsType.YES_NO if question else Gtk.ButtonsType.OK,text=title)
        d.set_title("Lightweight Session Manager")
        d.format_secondary_text(message)
        result=d.run();d.destroy();return result==Gtk.ResponseType.YES
    def notification(title,message,warning=False):
        # Cinnamon native notification; no extra daemon required, no shell or markup.
        if os.access("/usr/bin/notify-send",os.X_OK):
            try:
                r=subprocess.run(["/usr/bin/notify-send","--app-name=Lightweight Session Manager","--icon="+("dialog-warning" if warning else "document-save"),title,message],
                                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=3)
                if r.returncode==0:return
            except (OSError,subprocess.SubprocessError):pass
        dialog(title,message,warning=warning)
    messages={
        "pause":("Automatic saving paused","Existing saved session is retained. Use Resume automatic snapshots to continue."),
        "resume":("Automatic saving resumed","Your open apps will be captured automatically again."),
        "shell-safe":("Safe shell enabled","Future restored terminals will start without your shell startup files."),
        "shell-normal":("Normal Bash enabled","Future restored terminals will use your own Bash startup settings."),
        "restart-restore":("Restart requested","Confirm the Cinnamon restart dialog. If canceled, choose Resume automatic snapshots."),
        "restart-fresh":("Fresh restart requested","Confirm the Cinnamon restart dialog. If canceled, choose Resume automatic snapshots.")
    }
    def run(action, confirm=None):
        if busy[0] or (confirm and not dialog(confirm[0],confirm[1],True)): return
        busy[0]=True
        icon.set_tooltip_text("Lightweight Session Manager — working…")
        import threading
        def worker():
            try:
                if action=="snapshot":
                    title,msg,warning=friendly_snapshot()
                elif action=="status":
                    title,msg,warning=friendly_status()
                else:
                    r=subprocess.run([PYTHON,str(PROGRAM),action],capture_output=True,text=True,timeout=120)
                    if r.returncode!=0:raise RuntimeError("Action failed")
                    title,msg=messages[action];warning=False
            except (OSError,RuntimeError,ValueError,subprocess.SubprocessError):
                title,msg,warning="Could not complete the action","Check Session Manager status in Terminal. Existing session data may be unchanged or partially updated.",True
            def finish():
                busy[0]=False
                icon.set_tooltip_text("Lightweight Session Manager")
                if action=="status":
                    dialog(title,msg,warning=warning)
                else:
                    notification(title,msg,warning)
                return False
            GLib.idle_add(finish)
        threading.Thread(target=worker,daemon=True).start()
    def menu(*args):
        m=Gtk.Menu()
        entries=[("Save Session Now","snapshot",None),
                 ("Restart & Restore","restart-restore",("Restart and restore apps?","Save your open documents first. Supported apps will reopen after login.")),
                 ("Restart Fresh","restart-fresh",("Restart without reopening apps?","Save your documents first. Session Manager will skip app restore on the next login.")),
                 ("Resume automatic snapshots" if ux_flag("paused").exists() or FREEZE.exists() else "Pause automatic snapshots","resume" if ux_flag("paused").exists() or FREEZE.exists() else "pause",None),
                 ("Session Status","status",None),
                 ("Use safe shell" if normal_shell() else "Use normal Bash","shell-safe" if normal_shell() else "shell-normal",None if normal_shell() else ("Use normal Bash?","Your own Bash startup settings will run when terminals are restored."))]
        for label,action,confirm in entries:
            item=Gtk.MenuItem(label=label);item.set_sensitive(not busy[0]);item.connect("activate",lambda _,a=action,c=confirm:run(a,c));m.append(item)
        m.show_all();m.popup(None,None,Gtk.StatusIcon.position_menu,icon,0,Gtk.get_current_event_time())
    icon.connect("popup-menu",menu);icon.connect("activate",menu)
    def alive():
        if os.getppid()!=parent or STOP.exists(): Gtk.main_quit();return False
        return True
    GLib.timeout_add_seconds(5,alive)
    Gtk.main()

def desktop_quote(s):
    # Desktop Entry Exec quoting (not shell quoting). Reject tricky paths.
    if any(ch in s for ch in '\\`$"\n\r%'):
        fail("Unsupported path characters for safe autostart.")
    return '"' + s + '"'

def desktop_bytes():
    return ("[Desktop Entry]\nType=Application\nName=Lightweight Session Manager\n"
            "Comment=Restore supported applications from local snapshot\n"
            "Exec=" + desktop_quote(PYTHON) + " " + desktop_quote(str(PROGRAM)) + " daemon\n"
            "Terminal=false\nX-GNOME-Autostart-enabled=true\n"
            "OnlyShowIn=X-Cinnamon;Cinnamon;\n").encode()

def ownership():
    check_private_file(MARKER)
    return MARKER.is_file() and MARKER.read_text() == NAME + "\n"

def check_installed():
    if not ownership():
        fail("No owned installation found.")

def install():
    if not os.path.isfile(WMCTRL):
        fail("wmctrl missing; install it separately if needed.")
    observe()
    if APPDIR.exists() or APPDIR.is_symlink() or AUTOSTART.exists() or AUTOSTART.is_symlink():
        fail("Installation path already exists. Uninstall the existing owned version first.")
    content = desktop_bytes()
    ensure_state()
    safe_dir(APPDIR)
    write_atomic(MARKER, (NAME + "\n").encode())
    try:
        write_atomic(PROGRAM, Path(__file__).read_bytes(), 0o700)
        AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(AUTOSTART, content)
        with locked(DATA_LOCK):
            STOP.unlink(missing_ok=True)
            FREEZE.unlink(missing_ok=True)
            SKIP.unlink(missing_ok=True)
        result = save_snapshot()
        if result is None:
            fail("Initial snapshot not created.")
        subprocess.Popen([PYTHON, str(PROGRAM), "daemon", "--no-restore"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except Exception:
        # Installation is intentionally recoverable with uninstall.
        print("Partial install: run this file with uninstall to clean owned files.", file=sys.stderr)
        raise
    print("Installed. Current snapshot:", ", ".join(result[0]) or "(empty)")
    print("Unsupported window count:", result[1])
    print("Automatic restore starts on the next Cinnamon login.")

def uninstall(purge=False):
    check_installed()
    ensure_state()
    # Preserve snapshot by default; no sudo, no broad recursive deletion.
    if AUTOSTART.exists() or AUTOSTART.is_symlink():
        check_private_file(AUTOSTART)
        if AUTOSTART.read_bytes() != desktop_bytes():
            fail("Autostart file differs from owned version; inspect manually.")
    write_atomic(STOP, b"stop\n")
    deadline = time.monotonic() + 90
    while True:
        try:
            with locked(LOCK, nonblocking=True):
                if AUTOSTART.exists():
                    AUTOSTART.unlink()
                for p in (PROGRAM, MARKER):
                    check_private_file(p)
                    p.unlink(missing_ok=True)
                try:
                    APPDIR.rmdir()
                except OSError:
                    print("Extra files retained in", APPDIR)
                if purge:
                    with locked(DATA_LOCK):
                        for p in (SNAP, SKIP, FREEZE, extra_path(), layout_path(), context_path(), pins_path(), disabled_path(), title_enabled_path(), ux_flag("paused"), ux_flag("normal-shell")):
                            check_private_file(p)
                            p.unlink(missing_ok=True)
                break
        except BlockingIOError:
            if time.monotonic() > deadline:
                fail("Daemon still busy. Stop marker retained; retry uninstall.")
            time.sleep(.25)
    print("Uninstalled. Snapshot " + ("removed." if purge else "retained locally."))

def status():
    ensure_state()
    data = read_snapshot()
    print("Version:", VERSION)
    print("Automatic snapshots paused:", ux_flag("paused").exists())
    print("Terminal mode:", "normal Bash" if normal_shell() else "safe shell")
    print("Installed:", ownership())
    print("Autostart:", AUTOSTART.is_file())
    try:
        with locked(LOCK, nonblocking=True):
            running = False
    except BlockingIOError:
        running = True
    print("Daemon running:", running)
    print("Skip next login:", SKIP.exists())
    print("Snapshots frozen:", FREEZE.exists())
    try:
        layout = read_layout()
        print("Saved layout windows:", len(layout["windows"]) if layout else 0)
    except (OSError, ValueError, RuntimeError):
        print("Saved layout: invalid")
    print("Context capture:", "disabled" if disabled_path().exists() else "enabled")
    print("Nemo title opt-in:", title_opted_in())
    print("Nemo title capture ready:", nemo_title_ready())
    try:
        ctx=read_context()
        for a in CONTEXT_APPS:
            print(a+" context:", ctx["sources"][a] if ctx else "none", len(ctx["locations"][a]) if ctx else 0)
    except (RuntimeError,ValueError,OSError):
        print("Context metadata: invalid")
    print("Saved applications:", ", ".join(data["apps"]) if data and data["apps"] else "(empty/none)")
    if data:
        print("App-set last changed:", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(data["saved_at"])))
    if os.environ.get("DISPLAY"):
        apps, unknown = observe()
        print("Currently recognized:", ", ".join(apps) or "(empty)")
        print("Unsupported legacy window count:", unknown)
        discovery_status()

def freeze_snapshot():
    # Save and freeze in one lock, so logout/shutdown cannot overwrite it.
    with locked(DATA_LOCK):
        apps, _ = observe()
        data = {"schema": 1, "saved_at": int(time.time()), "apps": apps}
        write_atomic(SNAP, (json.dumps(data, separators=(",", ":")) + "\n").encode())
        context_ok = save_context(apps)
        layout_ok = save_layout(apps)
        extra_ok = save_extras()
        if not extra_ok:
            fail("Discovery snapshot failed; restart not requested. Use status to investigate.")
        if not layout_ok:
            check_private_file(layout_path())
            layout_path().unlink(missing_ok=True)
        write_atomic(FREEZE, b"freeze\n")
    print("Layout saved:", layout_ok)
    print("Context snapshot written:", context_ok)
    print("Saved and frozen:", ", ".join(apps) or "(empty)")
    print("Use Cinnamon's normal Restart or Shut Down now. If canceled, run resume.")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall", "status", "snapshot", "daemon", "skip-next", "prepare-restart", "resume", "context-pin", "context-unpin", "context-enable", "context-disable", "nemo-title-enable", "nemo-title-disable", "nemo-title-check", "tray", "pause", "shell-normal", "shell-safe", "restart-restore", "restart-fresh"))
    parser.add_argument("values",nargs="*")
    parser.add_argument("--purge", action="store_true", help="Remove saved app list on uninstall")
    parser.add_argument("--no-restore", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.getuid() == 0:
        fail("Run as your normal desktop user, not root/sudo.")
    if not CONFIG.is_absolute():
        fail("XDG_CONFIG_HOME must be absolute.")
    if args.action == "install":
        install()
    elif args.action == "uninstall":
        uninstall(args.purge)
    else:
        check_installed()
        ensure_state()
        if args.action.startswith("nemo-title-"):
            nemo_title_control(args.action,args.values)
        elif args.action.startswith("context-"):
            context_control(args.action,args.values)
        elif args.action == "tray":
            if len(args.values)!=1 or int(args.values[0])!=os.getppid(): fail("Tray requires daemon parent.")
            tray(int(args.values[0]))
        elif args.action in ("restart-restore","restart-fresh"):
            restart_session(args.action=="restart-fresh")
        elif args.action in ("pause","shell-normal","shell-safe"):
            with locked(DATA_LOCK):
                if args.action=="pause": write_atomic(ux_flag("paused"),b"enabled\n")
                elif args.action=="shell-normal": write_atomic(ux_flag("normal-shell"),b"enabled\n")
                else: ux_flag("normal-shell").unlink(missing_ok=True)
            print("Updated:",args.action)
        elif args.action == "daemon":
            daemon(args.no_restore)
        elif args.action == "status":
            status()
        elif args.action == "snapshot":
            result = save_snapshot(manual=True)
            print("Snapshot:", result if result is not None else "paused")
        elif args.action == "skip-next":
            with locked(DATA_LOCK):
                write_atomic(SKIP, b"skip\n")
            print("Next login will not restore apps. Automatic snapshots then resume.")
        elif args.action == "prepare-restart":
            freeze_snapshot()
        elif args.action == "resume":
            with locked(DATA_LOCK):
                if FREEZE.exists(): SKIP.unlink(missing_ok=True)
                FREEZE.unlink(missing_ok=True)
                ux_flag("paused").unlink(missing_ok=True)
            print("Automatic snapshots resumed.")

if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        print("LSM:", exc, file=sys.stderr)
        sys.exit(1)
