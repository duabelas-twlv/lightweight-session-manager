import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os
import subprocess

SOURCE = Path(__file__).with_name("Lightweight-Session-Manager-v1.1.0.py")
spec = importlib.util.spec_from_file_location("lsm", SOURCE)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
BASELINE = """0x02a00003  0 nemo-desktop.Nemo-desktop  host Desktop
0x03e00003  0 sticky.py.Sticky.py host Notes
0x04000003  0 Navigator.firefox host secret URL token
0x04000033  0 Navigator.firefox host Citrix Workspace
0x04800006  0 gnome-terminal-server.Gnome-terminal host password in title
"""
EMPTY = "0x02a00003 0 nemo-desktop.Nemo-desktop host Desktop\n"

class Tests(unittest.TestCase):
    def setUp(self):
        extras=patch.object(m,"save_extras",return_value=True);extras.start();self.addCleanup(extras.stop)
        context_patcher=patch.object(m,"save_context",return_value=False)
        context_patcher.start();self.addCleanup(context_patcher.stop)
        patcher=patch.object(m,"save_layout",return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        m.APPDIR = root / "app"
        m.STATE = root / "state"
        m.AUTOSTART = root / "config/autostart/lsm.desktop"
        m.PROGRAM = m.APPDIR / "session_manager.py"
        m.MARKER = m.APPDIR / "owned-by-lsm-v1"
        for key, name in (("SNAP","snapshot.json"),("LOCK","daemon.lock"),("DATA_LOCK","data.lock"),("STOP","stop"),("SKIP","skip-next"),("FREEZE","freeze")):
            setattr(m,key,m.STATE/name)
        m.ensure_state()
    def tearDown(self):
        self.tmp.cleanup()
    def save(self, apps):
        with patch.object(m,"observe",return_value=(apps,0)):
            return m.save_snapshot()
    def test_baseline_privacy_dedupe(self):
        self.assertEqual(m.parse_windows(BASELINE),(["firefox","terminal"],0))
        self.save(m.parse_windows(BASELINE)[0])
        raw = m.SNAP.read_text()
        for forbidden in ("secret","password","Citrix","host","Navigator"):
            self.assertNotIn(forbidden,raw)
        self.assertEqual(m.SNAP.stat().st_mode & 0o777,0o600)
    def test_dynamic_set_and_empty(self):
        self.save(["firefox","terminal"])
        self.save(["nemo"])
        self.assertEqual(m.read_snapshot()["apps"],["nemo"])
        self.save(m.parse_windows(EMPTY)[0])
        self.assertEqual(m.read_snapshot()["apps"],[])
    def test_unknown_never_whitelisted(self):
        self.assertEqual(m.parse_windows(BASELINE+"0x123 0 foo.bar host bash -c evil\n")[1],1)
    def test_no_valid_windows_retains_snapshot(self):
        self.save(["firefox"])
        with patch.object(m,"observe",side_effect=RuntimeError("display down")):
            with self.assertRaises(RuntimeError):
                m.save_snapshot()
        self.assertEqual(m.read_snapshot()["apps"],["firefox"])
    def test_no_duplicate_or_raw_args(self):
        self.save(["firefox","terminal"])
        with patch.object(m,"observe",return_value=(["firefox"],0)),patch.object(m,"executable",return_value="/usr/bin/gnome-terminal"),patch.object(m,"restore_context_app",return_value=True) as launch:
            self.assertEqual(m.restore(),["terminal"])
            launch.assert_called_once_with("terminal","/usr/bin/gnome-terminal",None,["firefox","terminal"])
    def test_launch_no_shell(self):
        with patch.object(m.subprocess,"Popen") as p:
            m.launch("/usr/bin/firefox")
            self.assertEqual(p.call_args.args[0],["/usr/bin/firefox"])
            self.assertNotIn("shell",p.call_args.kwargs)
    def test_invalid_snapshot_fails_closed(self):
        m.SNAP.write_text(json.dumps({"schema":1,"saved_at":0,"apps":["/bin/sh"]}))
        with patch.object(m,"launch") as launch:
            with self.assertRaises(RuntimeError):
                m.restore()
            launch.assert_not_called()
    def test_missing_executable(self):
        self.save(["firefox"])
        with patch.object(m,"observe",return_value=([],0)),patch.object(m,"executable",return_value=None),patch.object(m,"launch") as launch:
            self.assertEqual(m.restore(),[])
            launch.assert_not_called()
    def test_snapshot_not_rewritten_if_unchanged(self):
        self.save(["firefox"])
        before=m.SNAP.stat().st_mtime_ns
        self.save(["firefox"])
        self.assertEqual(before,m.SNAP.stat().st_mtime_ns)
    def test_freeze(self):
        with patch.object(m,"observe",return_value=(["terminal"],0)):
            m.freeze_snapshot()
        self.assertIsNone(self.save([]))
        self.assertEqual(m.read_snapshot()["apps"],["terminal"])
        m.FREEZE.unlink()
        self.save([])
        self.assertEqual(m.read_snapshot()["apps"],[])
    def test_daemon_lock(self):
        with m.locked(m.LOCK,nonblocking=True):
            with self.assertRaises(BlockingIOError):
                with m.locked(m.LOCK,nonblocking=True):
                    pass
    def test_skip_consumed_no_restore(self):
        m.SKIP.touch()
        with patch.object(m,"wait_interruptible",side_effect=[False,True]),patch.object(m,"restore") as restore:
            m.daemon()
            restore.assert_not_called()
        self.assertFalse(m.SKIP.exists())
    def test_install_uninstall(self):
        with patch.object(m,"observe",return_value=(["firefox","terminal"],0)),patch.object(m.os.path,"isfile",return_value=True),patch.object(m.subprocess,"Popen") as p:
            m.install()
            self.assertTrue(m.ownership())
            self.assertIn("daemon",m.AUTOSTART.read_text())
            self.assertNotIn("sudo",m.AUTOSTART.read_text())
            p.assert_called_once()
        m.uninstall(purge=True)
        self.assertFalse(m.AUTOSTART.exists())
        self.assertFalse(m.PROGRAM.exists())
        self.assertFalse(m.SNAP.exists())
    def test_uninstall_preserves_snapshot_and_extras(self):
        with patch.object(m,"observe",return_value=(["firefox"],0)),patch.object(m.os.path,"isfile",return_value=True),patch.object(m.subprocess,"Popen"):
            m.install()
        extra=m.APPDIR/"unrelated"
        extra.write_text("keep")
        m.uninstall()
        self.assertTrue(extra.exists())
        self.assertEqual(m.read_snapshot()["apps"],["firefox"])
    def test_symlink_snapshot_refused(self):
        target=m.STATE/"other"
        target.write_text("keep")
        m.SNAP.symlink_to(target)
        with self.assertRaises(RuntimeError):
            self.save(["firefox"])
        self.assertEqual(target.read_text(),"keep")

if __name__ == "__main__":
    unittest.main(verbosity=2)
