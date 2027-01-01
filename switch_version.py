#!/usr/bin/python3
"""Switch between the exact packaged versions, preserving core snapshot and autostart."""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
FILES={'1.0.0':HERE/'Lightweight-Session-Manager-v1.0.0.py','1.1.0':HERE/'Lightweight-Session-Manager-v1.1.0.py'}
HASHES={'1.0.0':'ef36115f4368ae60b8d03a563087da1d9d22820f568f6fe87c910e44d213c9e3','1.1.0':'f29c5aeb66b6d9fb67dbc5926c46255047d4aa6a7ce1b158ceffff520732d071'}
UAT_HASHES={'1.1.0-uat.1':'5e7c86c6589697afc8bc227435f45ae5aaa2eab6545d18e4606782d734e8e175','1.1.0-uat.2':'fc06a2c2cbbc7bd2c9a47a05ee719dd57a27b0f345ccb0103b81dfdcb04383ad','1.1.0-uat.3':'60c8ab2672851dc362b03f7f26a17199b305aec5c47a1d130bb2b16c65fb7b0c'}
spec=importlib.util.spec_from_file_location("lsm",FILES["1.1.0"])
m=importlib.util.module_from_spec(spec)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def verified_sources():
    data={v:p.read_bytes() for v,p in FILES.items()}
    if set(data)!=set(HASHES) or any(digest(src)!=HASHES[v] for v,src in data.items()):
        raise RuntimeError("Packaged source checksum mismatch.")
    return data

def running():
    try:
        with m.locked(m.LOCK,nonblocking=True):
            return False
    except BlockingIOError:
        return True

def wait_stopped(timeout=90):
    until=time.monotonic()+timeout
    while running():
        if time.monotonic()>until:
            raise RuntimeError("Daemon still busy; stop flag retained. Retry switch.")
        time.sleep(.25)

def launch_daemon():
    return subprocess.Popen([m.PYTHON,str(m.PROGRAM),"daemon","--no-restore"],
                            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,start_new_session=True,close_fds=True)

def wait_started(proc, timeout=8):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if proc.poll() is not None:
            return False
        if running():
            return True
        time.sleep(.2)
    return False

def switch(target):
    if os.getuid()==0:
        raise RuntimeError("Run as normal desktop user, not sudo.")
    data=verified_sources()
    spec.loader.exec_module(m)
    m.check_installed()
    m.ensure_state()
    m.check_private_file(m.PROGRAM)
    m.check_private_file(m.AUTOSTART)
    if m.AUTOSTART.read_bytes()!=m.desktop_bytes():
        raise RuntimeError("Autostart differs from expected owned file.")
    current=m.PROGRAM.read_bytes()
    origin=next((v for v,sha in {**HASHES,**UAT_HASHES}.items() if digest(current)==sha),None)
    if origin is None:
        raise RuntimeError("Installed source is not an exact supported version. Nothing changed.")
    if origin==target:
        print("Already on",target)
        return
    # Verify current X11 session before touching old daemon; no package/system changes.
    m.observe()
    if target=="1.1.0":
        if not os.access(m.XPROP,os.X_OK):
            raise RuntimeError("xprop unavailable; layout capture cannot be verified.")
        m.query_layout()
        m.check_private_file(m.context_path())
    for p in (m.extra_path(),m.context_path(),m.pins_path(),m.disabled_path(),m.title_enabled_path()):
        m.check_private_file(p)
    if m.FREEZE.exists():
        raise RuntimeError("Snapshot frozen; resume first if restart canceled.")
    # Serialize switches; keep STOP set until replacement is fully written.
    with m.locked(m.STATE/"switch.lock",nonblocking=True):
        if m.PROGRAM.read_bytes()!=current:
            raise RuntimeError("Installed source changed during preflight.")
        m.write_atomic(m.STOP,b"stop\n")
        wait_stopped()
        with m.locked(m.LOCK,nonblocking=True),m.locked(m.DATA_LOCK):
            # Same runtime and state formats: preserve every user preference and snapshot.
            m.write_atomic(m.PROGRAM,data[target],0o700)
            m.STOP.unlink(missing_ok=True)
        try:
            proc=launch_daemon()
            if not wait_started(proc):
                raise RuntimeError("New daemon failed to acquire lock.")
        except Exception:
            m.write_atomic(m.STOP,b"stop\n")
            wait_stopped()
            with m.locked(m.LOCK,nonblocking=True),m.locked(m.DATA_LOCK):
                m.write_atomic(m.PROGRAM,current,0o700)
                m.STOP.unlink(missing_ok=True)
            previous=launch_daemon()
            if not wait_started(previous):
                raise RuntimeError("Old source restored, but daemon failed to start. Log out/in.")
            raise RuntimeError("Upgrade failed; prior source and daemon restored.")
    print("Switched",origin,"->",target)
    print("Current login not restored; existing snapshot and preferences retained.")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("upgrade","rollback","rollback-production"))
    a=p.parse_args()
    try:
        switch({"upgrade":"1.1.0","rollback":"1.0.0","rollback-production":"1.0.0"}[a.action])
    except (RuntimeError,OSError,ValueError,subprocess.SubprocessError) as exc:
        print("Switch:",exc,file=sys.stderr)
        sys.exit(1)
