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
class Layout(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        m.STATE=Path(self.tmp.name)
        m.SNAP=m.STATE/"snapshot.json";m.DATA_LOCK=m.STATE/"data.lock";m.STOP=m.STATE/"stop";m.FREEZE=m.STATE/"freeze"
    def tearDown(self):self.tmp.cleanup()
    def write(self,d):
        m.write_atomic(m.layout_path(),json.dumps(d).encode())
        m.write_atomic(m.SNAP,json.dumps({"schema":1,"saved_at":1,"apps":d["apps"]}).encode())
    def test_geometry_privacy_and_duplicates(self):
        rows=m.parse_geometry(BASE)
        self.assertEqual([r["app"] for r in rows],["firefox","firefox","terminal"])
        self.assertEqual(rows[-1]["desk"],1)
        self.assertEqual(rows[-1]["rect"],[60,122,654,410])
        self.assertNotIn("PRIVATE",json.dumps(rows));self.assertNotIn("password",json.dumps(rows))
    def test_geometry_malformed_fails(self):
        with self.assertRaises(RuntimeError):m.parse_geometry("broken")
    def test_monitor_parser(self):
        self.assertEqual(m.parse_monitors(MON),([A,B],A))
    def test_negative_monitor_parser(self):
        self.assertEqual(m.parse_monitors("0: +*DP-1 1000/1x800/1-1000+0 DP-1"),([[-1000,0,1000,800]],[-1000,0,1000,800]))
    def test_workspace_parser(self):
        d,a=m.parse_workspaces(DESK)
        self.assertEqual(a,0);self.assertEqual(d[1],[0,28,3360,1052])
    def test_same_monitor(self):
        self.assertEqual(m.map_rect([60,122,654,410],A,[A],A,W[0]),[60,122,654,410])
    def test_monitor_removed_clamps(self):
        x,y,w,h=m.map_rect([2100,200,900,600],B,[A],A,W[0])
        self.assertTrue(0<=x and 28<=y and x+w<=1440 and y+h<=900)
    def test_monitor_unchanged(self):
        self.assertEqual(m.map_rect([1500,100,650,410],B,[A,B],A,[0,28,3360,1052]),[1500,100,650,410])
    def test_offscreen_clamp(self):
        x,y,w,h=m.map_rect([4000,-300,3000,2000],A,[A],A,W[0])
        self.assertTrue(x>=0 and y>=28 and x+w<=1440 and y+h<=900)
    def test_record_invalid(self):
        d=data([record()]);d["windows"][0]["rect"]=[0,0,-1,2]
        with self.assertRaises(RuntimeError):m.validate_layout(d)
    def test_record_injected_args(self):
        d=data([record()]);d["windows"][0]["state"]=["--exec"]
        with self.assertRaises(RuntimeError):m.validate_layout(d)
    def test_state_parsing(self):
        with patch.object(m,"xquery",return_value="_NET_WM_STATE(ATOM) = _NET_WM_STATE_MAXIMIZED_VERT, _NET_WM_STATE_HIDDEN"):
            self.assertEqual(m.window_state("0x123"),["max_v","hidden"])
    def test_capture_no_identifiers(self):
        rows=m.parse_geometry(BASE)
        with patch.object(m,"query_layout",return_value=(rows,[A,B],A,W,0)),patch.object(m,"window_state",return_value=[]):
            d=m.capture_layout(["firefox","terminal"])
        self.assertNotIn("0x",json.dumps(d));self.assertNotIn("PRIVATE",json.dumps(d))
        self.assertEqual(len(d["windows"]),3)
    def test_mismatch_capture_fails(self):
        with patch.object(m,"query_layout",return_value=(m.parse_geometry(BASE),[A,B],A,W,0)):
            with self.assertRaises(RuntimeError):m.capture_layout(["terminal"])
    def test_write_only_changed(self):
        d=data([record()])
        with patch.object(m,"capture_layout",return_value=d):
            self.assertTrue(m.save_layout(["terminal"]))
            before=m.layout_path().stat().st_mtime_ns
            self.assertTrue(m.save_layout(["terminal"]))
            self.assertEqual(before,m.layout_path().stat().st_mtime_ns)
            self.assertEqual(m.layout_path().stat().st_mode&0o777,0o600)
    def test_no_multiwindow_guessing(self):
        self.write(data([record("firefox"),record("firefox"),record()]))
        rows=m.parse_geometry(BASE)
        with patch.object(m,"query_layout",return_value=(rows,[A,B],A,W,0)),patch.object(m,"restore_window",return_value=True) as restore,patch.object(m,"wm_action"):
            self.assertEqual(m.restore_layout(),1)
            self.assertEqual(restore.call_args.args[0],"0x04800006")
    def test_mismatch_core_snapshot_no_restore(self):
        self.write(data([record()]))
        m.SNAP.write_text(json.dumps({"schema":1,"saved_at":1,"apps":["firefox"]}))
        with patch.object(m,"query_layout") as q:
            self.assertEqual(m.restore_layout(),0);q.assert_not_called()
    def test_workspace_missing_uses_active(self):
        with patch.object(m,"wm_action") as act,patch.object(m.time,"sleep"):
            self.assertTrue(m.restore_window("0x123",record(desk=99),[A],A,W,0))
            act.assert_any_call("-ir","0x123","-t","0")
    def test_max_state(self):
        with patch.object(m,"wm_action") as act,patch.object(m.time,"sleep"):
            m.restore_window("0x123",record(state=["max_h","max_v"]),[A],A,W,0)
            act.assert_any_call("-ir","0x123","-b","add,maximized_horz")
            act.assert_any_call("-ir","0x123","-b","add,maximized_vert")
    def test_sticky_skip(self):
        with patch.object(m,"wm_action") as act:
            self.assertFalse(m.restore_window("0x123",record(desk=-1),[A],A,W,0))
            act.assert_not_called()
    def test_fallback_no_xdotool(self):
        with patch.object(m,"wm_action"),patch.object(m.os.path,"isfile",return_value=False),patch.object(m.subprocess,"run") as run,patch.object(m.time,"sleep"):
            self.assertTrue(m.restore_window("0x123",record(state=["hidden"]),[A],A,W,0))
            run.assert_not_called()


if __name__=="__main__":unittest.main(verbosity=2)
