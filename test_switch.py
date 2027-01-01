import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json
import os
import subprocess
import hashlib

def load(name,file):
    s=importlib.util.spec_from_file_location(name,Path(__file__).with_name(file))
    m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
m=load("lsm","Lightweight-Session-Manager-v1.1.0.py")
sw=load("switch","switch_version.py")
BASE="""0x02a00003  0 0    0    1440 860  nemo-desktop.Nemo-desktop  host Desktop
0x03e0000c -1 2066 288  302  298  sticky.py.Sticky.py   host sticky.py
0x04000003  0 0    64   1440 828  Navigator.firefox     host PRIVATE URL
0x04000033  0 0    64   1440 828  Navigator.firefox     host PRIVATE Citrix
0x04800006  1 60   122  654  410  gnome-terminal-server.Gnome-terminal  host secret password
"""
MON="""Monitors: 2
 0: +*eDP-1 1440/300x900/190+0+0 eDP-1
 1: +HDMI-1 1920/500x1080/280+1440+0 HDMI-1
"""
DESK="""0  * DG: 3360x1080  VP: 0,0  WA: 0,28 3360x1052  Workspace 1
1  - DG: 3360x1080  VP: 0,0  WA: 0,28 3360x1052  Workspace 2
"""
A=[0,0,1440,900]
B=[1440,0,1920,1080]
W={0:[0,28,1440,872],1:[0,28,1440,872]}
def record(app="terminal",desk=1,rect=None,monitor=None,state=None):
    return {"app":app,"desk":desk,"rect":rect or [60,122,654,410],
            "monitor":monitor or A,"state":state or []}
def data(records):
    return {"schema":1,"apps":sorted({w["app"] for w in records}),"active":0,"windows":records}
class Switch(unittest.TestCase):
    def test_hashes(self):
        sources=sw.verified_sources()
        self.assertEqual(set(sources),{"1.0.0","1.1.0"})
    def test_switch_upgrade_and_rollback_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            sources=sw.verified_sources()
            # Use actual on-disk source replacement and snapshot, mock only daemon/X11.
            testm=load("switch_model","Lightweight-Session-Manager-v1.1.0.py")
            testm.APPDIR=root/"app";testm.APPDIR.mkdir()
            testm.STATE=root/"state";testm.STATE.mkdir()
            testm.PROGRAM=testm.APPDIR/"session_manager.py"
            testm.MARKER=testm.APPDIR/"marker"
            testm.AUTOSTART=root/"autostart.desktop"
            testm.LOCK=testm.STATE/"daemon.lock";testm.DATA_LOCK=testm.STATE/"data.lock"
            testm.STOP=testm.STATE/"stop";testm.FREEZE=testm.STATE/"freeze"
            testm.SNAP=testm.STATE/"snapshot.json"
            uat=sources["1.1.0"].replace(b"1.1.0",b"1.1.0-uat.3")
            self.assertEqual(sw.digest(uat),sw.UAT_HASHES["1.1.0-uat.3"])
            testm.PROGRAM.write_bytes(uat)
            testm.MARKER.write_text(testm.NAME+"\n")
            testm.AUTOSTART.write_bytes(testm.desktop_bytes())
            snapshot=b'{"schema":1,"saved_at":1,"apps":["terminal"]}'
            testm.SNAP.write_bytes(snapshot)
            for flag in ("paused","normal-shell"):
                testm.write_atomic(testm.STATE/flag,b"enabled\n")
            autostart=testm.AUTOSTART.read_bytes()
            layout=b"layout baseline"
            testm.layout_path().write_bytes(layout)
            with patch.object(sw,"m",testm),patch.object(sw.spec.loader,"exec_module"),patch.object(testm,"observe"),patch.object(testm,"query_layout"),patch.object(testm.os,"access",return_value=True),patch.object(sw,"wait_stopped"),patch.object(sw,"launch_daemon"),patch.object(sw,"wait_started",return_value=True):
                with patch.object(sw,"wait_started",side_effect=[False,True]):
                    with self.assertRaisesRegex(RuntimeError,"prior source and daemon restored"):
                        sw.switch("1.1.0")
                self.assertEqual(testm.PROGRAM.read_bytes(),uat)
                sw.switch("1.1.0")
                self.assertEqual(testm.PROGRAM.read_bytes(),sources["1.1.0"])
                for flag in ("paused","normal-shell"):
                    self.assertEqual((testm.STATE/flag).read_bytes(),b"enabled\n")
                testm.write_atomic(testm.context_path(),b"private context")
                testm.write_atomic(testm.pins_path(),b"private pins")
                testm.write_atomic(testm.title_enabled_path(),b"enabled\n")
                sw.switch("1.0.0")
                self.assertTrue(testm.context_path().exists())
                self.assertEqual(testm.pins_path().read_bytes(),b"private pins")
                self.assertTrue(testm.title_enabled_path().exists())
                self.assertEqual(testm.PROGRAM.read_bytes(),sources["1.0.0"])
                # Simulate new daemon startup failure; previous source and settings must survive.
                with patch.object(sw,"wait_started",side_effect=[False,True]):
                    with self.assertRaisesRegex(RuntimeError,"prior source and daemon restored"):
                        sw.switch("1.1.0")
                self.assertEqual(testm.PROGRAM.read_bytes(),sources["1.0.0"])
            for flag in ("paused","normal-shell"):
                self.assertEqual((testm.STATE/flag).read_bytes(),b"enabled\n")
            self.assertEqual(testm.SNAP.read_bytes(),snapshot)
            self.assertEqual(testm.AUTOSTART.read_bytes(),autostart)
            self.assertFalse(testm.STOP.exists())
            self.assertEqual(testm.layout_path().read_bytes(),layout)
    def test_switch_refuses_modified_source(self):
        with tempfile.TemporaryDirectory() as directory:
            testm=load("switch_modified","Lightweight-Session-Manager-v1.1.0.py")
            root=Path(directory);testm.STATE=root
            testm.PROGRAM=root/"program";testm.PROGRAM.write_bytes(b"modified")
            testm.AUTOSTART=root/"autostart";testm.AUTOSTART.write_bytes(testm.desktop_bytes())
            testm.STOP=root/"stop"
            with patch.object(sw,"m",testm),patch.object(sw.spec.loader,"exec_module"),patch.object(testm,"check_installed"),patch.object(sw,"wait_stopped") as stop:
                with self.assertRaises(RuntimeError):sw.switch("1.1.0")
                stop.assert_not_called()
            self.assertFalse(testm.STOP.exists())
    def test_bad_hash_rejected(self):
        with patch.object(sw,"HASHES",{"1.0.0":"bad","1.1.0":"bad"}):
            with self.assertRaises(RuntimeError):sw.verified_sources()

if __name__=="__main__":unittest.main(verbosity=2)
