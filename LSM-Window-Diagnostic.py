#!/usr/bin/python3
"""Read-only focused-window audit; prints categories/counts only, no identities or URLs."""
import argparse
import importlib.util
from pathlib import Path
import re
import subprocess
import time

p=argparse.ArgumentParser()
p.add_argument("target",choices=("whatsapp","calendar"))
args=p.parse_args()
spec=importlib.util.spec_from_file_location("lsm_audit",Path(__file__).with_name("Lightweight-Session-Manager-v1.1.0.py"))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
print("Focus the "+args.target+" window within 5 seconds. No title or URL will be printed.",flush=True)
time.sleep(5)
try:
    active=m.xquery([m.XPROP,"-root","_NET_ACTIVE_WINDOW"])
    found=re.search(r"0x[0-9a-fA-F]+",active)
    if not found or int(found[0],16)==0:raise RuntimeError()
    wid=int(found[0],16)
    raw=m.xquery([m.WMCTRL,"-lpx"])
    windows=[f for f in (line.split(maxsplit=5) for line in raw.splitlines()) if len(f)>=5 and re.fullmatch(r"0x[0-9a-fA-F]{1,8}",f[0]) and int(f[0],16)==wid]
    print("Focused managed X11 window:",len(windows)==1)
    if len(windows)!=1:
        print("No managed window; this may be a desktop applet or popup.")
        raise SystemExit(0)
    w=windows[0];cls=w[3].lower();pid=int(w[2])
    inventory=m.launcher_inventory()
    native=[r for r in inventory if r["kind"]=="native"]
    web=[r for r in inventory if r["kind"]=="webapp"]
    actual=m.process_exe(pid) or ""
    real=str(Path(actual).resolve()) if actual else ""
    def matches(rows):
        return [r for r in rows if m.class_matches(cls,r["classes"])]
    props=m.xquery([m.XPROP,"-id",w[0],"WM_CLASS","_GTK_APPLICATION_ID"])
    # Compare locally; never print raw values, browser profiles, application IDs or fields.
    wmline=next((x for x in props.splitlines() if x.startswith("WM_CLASS(")),"")
    gtkline=next((x for x in props.splitlines() if x.startswith("_GTK_APPLICATION_ID(")),"")
    classes={x.lower() for x in re.findall(r'"([^"]*)"',wmline)}
    gtk={x.lower() for x in re.findall(r'"([^"]*)"',gtkline)}
    allowed_browser={"/opt/google/chrome/chrome","/usr/lib/chromium/chromium","/usr/lib/chromium-browser/chromium-browser"}
    matched,counts,unknown=m.window_extra_matches(" ".join(w[:5])+"\n",inventory)
    print("Recognized legacy app:",cls in m.CLASS_MAP)
    print("Ordinary Chrome/Chromium class:",m.CLASS_MAP.get(cls) in ("chrome","chromium"))
    print("Same-user process verified:",bool(actual))
    print("Known Chrome/Chromium process:",real in allowed_browser)
    print("Calendar in executable name:",bool(actual) and "calendar" in Path(actual).name.lower())
    print("Calendar in window class:","calendar" in cls)
    print("Cinnamon desktop process:",bool(actual) and Path(actual).name.lower()=="cinnamon")
    print("Eligible installed web app launchers:",len(web))
    print("Web app class matches:",len(matches(web)))
    print("Web app class has legacy ID shape:",any(re.fullmatch(r"crx_[a-p]{32}",c) for c in classes))
    print("Web app class has desktop ID shape:",any(re.fullmatch(r"(?:chrome|chromium)-[a-p]{32}-(?:default|profile[_ -][0-9]+)",c) for c in classes))
    print("Web app desktop ID exact matches:",sum(r.get("desktop_id") in classes for r in web))
    print("Native desktop ID exact GTK matches:",sum(r.get("desktop_id") in gtk for r in native))
    print("Web app exact WM_CLASS component matches:",sum(bool(classes & r["classes"]) for r in web))
    print("Web app GTK application ID matches:",sum(bool(gtk & r["classes"]) for r in web))
    print("Native launcher class matches:",len(matches(native)))
    print("Native executable matches:",sum(bool(actual) and Path(r["argv"][0]).resolve()==Path(actual).resolve() for r in native))
    print("Native GTK application ID matches:",sum(bool(gtk & r["classes"]) for r in native))
    print("Discovered as native:",bool(counts["native"]))
    print("Discovered as web app:",bool(counts["webapp"]))
    print("Privacy: no raw class, process ID, title, launcher path or URL printed.")
except (RuntimeError,OSError,ValueError,subprocess.SubprocessError):
    print("Diagnostic could not identify the focused window; retry while it is visible.")
