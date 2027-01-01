import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import json, os, subprocess, io, contextlib

p=Path(__file__).with_name("Lightweight-Session-Manager-v1.1.0.py")
spec=importlib.util.spec_from_file_location("lsm032",p)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class NemoTitle(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        root=Path(self.tmp.name)
        m.HOME=root/"home";m.HOME.mkdir()
        m.STATE=root/"state";m.STATE.mkdir()
        m.DATA_LOCK=m.STATE/"data.lock";m.STOP=m.STATE/"stop";m.FREEZE=m.STATE/"freeze"
        self.one=m.HOME/"Nemo-A";self.one.mkdir()
        self.two=m.HOME/"Nemo-B";self.two.mkdir()
        self.mounts=[(Path("/"),"ext4")]
    def tearDown(self):self.tmp.cleanup()
    def rows(self,titles,pid=100):
        return "\n".join(f"0x{i+1:x} 0 {pid} nemo.Nemo host {title}" for i,title in enumerate(titles))
    def live(self,titles,pids=None):
        with patch.object(m,"nemo_title_ready",return_value=True),patch.object(m,"process_exe",return_value="/usr/bin/nemo"):
            return m.nemo_title_locations(self.rows(titles),pids if pids is not None else [100]*len(titles),self.mounts)
    def test_verified_separator(self):
        self.assertEqual(m.title_candidate("Nemo-A - "+str(self.one)),str(self.one))
    def test_bare_home_not_assumed(self):
        self.assertIsNone(m.title_candidate("Home"))
    def test_unverified_format_rejected(self):
        self.assertIsNone(m.title_candidate("Nemo-A ("+str(self.one)+")"))
    def test_ambiguous_title_rejected(self):
        self.assertIsNone(m.title_candidate("Nemo-A - "+str(self.one)+" - /else"))
    def test_home_prefix_not_ancestor_escape(self):
        self.assertIsNone(m.title_candidate("Other - "+str(m.HOME)+"-other/foo"))
    def test_remote_and_hidden_rejected(self):
        self.assertIsNone(m.title_candidate("Remote - smb://example/share"))
        self.assertIsNone(m.title_candidate("Secret - "+str(m.HOME/".ssh")))
    def test_control_and_traversal_rejected(self):
        self.assertIsNone(m.title_candidate("Nemo - "+str(self.one)+"\x01"))
        self.assertIsNone(m.title_candidate("Nemo - "+str(self.one)+"/../Nemo-B"))
    def test_paths_and_home_fallback(self):
        paths,n=self.live(["Home","Nemo-A - "+str(self.one),"Nemo-B - "+str(self.two)])
        self.assertEqual(n,2)
        self.assertEqual(paths,[str(m.HOME),str(self.one),str(self.two)])
    def test_all_verified(self):
        self.assertEqual(self.live(["Nemo-A - "+str(self.one),"Nemo-B - "+str(self.two)]),([str(self.one),str(self.two)],2))
    def test_no_match_falls_back_to_existing_provider(self):
        self.assertEqual(self.live(["Home","Other"]),([],0))
    def test_reject_pid_mismatch(self):
        self.assertEqual(self.live(["Nemo-A - "+str(self.one)],[999]),([],0))
    def test_wrong_process(self):
        with patch.object(m,"nemo_title_ready",return_value=True),patch.object(m,"process_exe",return_value="/usr/bin/nemo-desktop"):
            self.assertEqual(m.nemo_title_locations(self.rows(["A - "+str(self.one)]),[100],self.mounts),([],0))
    def test_duplicate_window_record(self):
        raw=self.rows(["A - "+str(self.one)])
        with patch.object(m,"nemo_title_ready",return_value=True),patch.object(m,"process_exe",return_value="/usr/bin/nemo"):
            self.assertEqual(m.nemo_title_locations(raw+"\n"+raw,[100,100],self.mounts),([],0))
    def test_multiple_windows_same_folder_preserved(self):
        self.assertEqual(self.live(["A - "+str(self.one),"A - "+str(self.one)]),([str(self.one)]*2,2))
    def test_limit(self):
        self.assertEqual(self.live(["A - "+str(self.one)]*9),([],0))
    def test_symlink_or_remote_mount_fallback(self):
        link=m.HOME/"link";link.symlink_to(self.one,target_is_directory=True)
        paths,n=self.live(["A - "+str(self.one),"link - "+str(link)])
        self.assertEqual((paths,n),([str(self.one),str(m.HOME)],1))
        self.mounts.append((self.two,"nfs"))
        paths,n=self.live(["A - "+str(self.one),"B - "+str(self.two)])
        self.assertEqual((paths,n),([str(self.one),str(m.HOME)],1))
    def test_no_opt_in_does_not_query_preference_or_parse(self):
        with patch.object(m,"nemo_path_title_preference") as pref,patch.object(m,"title_candidate") as title:
            self.assertEqual(m.nemo_title_locations(self.rows(["A - "+str(self.one)]),[100],self.mounts),([],0))
            pref.assert_not_called();title.assert_not_called()
    def test_opt_in_requires_preference(self):
        with patch.object(m,"nemo_path_title_preference",return_value=False):
            with self.assertRaises(RuntimeError):m.nemo_title_control("nemo-title-enable",[])
        self.assertFalse(m.title_enabled_path().exists())
    def test_opt_in_does_not_change_gsettings(self):
        with patch.object(m,"xquery",return_value="true\n") as xq:
            m.nemo_title_control("nemo-title-enable",[])
            xq.assert_called_once_with(["/usr/bin/gsettings","get","org.nemo.preferences","show-full-path-titles"],timeout=2)
        self.assertTrue(m.title_opted_in())
        self.assertEqual(m.title_enabled_path().stat().st_mode&0o777,0o600)
    def test_corrupt_marker_denies_consent(self):
        m.write_atomic(m.title_enabled_path(),b"not-enabled")
        self.assertFalse(m.title_opted_in())
    def test_disabled_context_clears_opt_in(self):
        m.write_atomic(m.title_enabled_path(),b"enabled\n")
        m.context_control("context-disable",[])
        self.assertFalse(m.title_enabled_path().exists())
        self.assertFalse(m.nemo_title_ready())
    def test_title_capture_overrides_pin_with_partial_source(self):
        raw=self.rows(["Home","A - "+str(self.one),"B - "+str(self.two)])
        m.write_atomic(m.pins_path(),json.dumps({"nemo":[str(self.one)]}).encode())
        with patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"xquery",return_value=raw),patch.object(m,"nemo_title_ready",return_value=True),patch.object(m,"process_exe",return_value="/usr/bin/nemo"),patch.object(m,"nemo_locations") as dbus:
            self.assertTrue(m.save_context(["nemo"]))
            dbus.assert_not_called()
        data=m.read_context()
        self.assertEqual(data["sources"]["nemo"],"auto-title-partial")
        self.assertEqual(data["locations"]["nemo"],[str(m.HOME),str(self.one),str(self.two)])
        stored=m.context_path().read_text()
        self.assertNotIn("A - ",stored);self.assertNotIn("0x",stored)
        self.assertEqual(m.context_path().stat().st_mode&0o777,0o600)
    def test_all_match_source(self):
        raw=self.rows(["A - "+str(self.one),"B - "+str(self.two)])
        with patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"xquery",return_value=raw),patch.object(m,"nemo_title_ready",return_value=True),patch.object(m,"process_exe",return_value="/usr/bin/nemo"):
            self.assertEqual(m.capture_context(["nemo"])["sources"]["nemo"],"auto-title")
    def test_disable_clears_title_paths_but_keeps_pins(self):
        m.write_atomic(m.title_enabled_path(),b"enabled\n")
        m.write_atomic(m.context_path(),b"private title-derived data")
        m.write_atomic(m.pins_path(),b"pins")
        m.nemo_title_control("nemo-title-disable",[])
        self.assertFalse(m.title_enabled_path().exists())
        self.assertFalse(m.context_path().exists())
        self.assertEqual(m.pins_path().read_bytes(),b"pins")
    def test_restore_rejects_title_paths_if_consent_revoked(self):
        d={"apps":["nemo"],"sources":{"nemo":"auto-title"},"locations":{"nemo":[str(self.one)]}}
        with patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"launch_argv") as launch:
            m.restore_context_app("nemo","/usr/bin/nemo",d,["nemo"])
            launch.assert_called_once_with(["/usr/bin/nemo","--no-default-window",m.HOME.as_uri()])
    def test_restore_title_when_both_opt_in_and_preference_ready(self):
        d={"apps":["nemo"],"sources":{"nemo":"auto-title-partial"},"locations":{"nemo":[str(self.one),str(m.HOME)]}}
        with patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"nemo_title_ready",return_value=True),patch.object(m,"launch_argv") as launch:
            m.restore_context_app("nemo","/usr/bin/nemo",d,["nemo"])
            self.assertEqual(launch.call_count,2)
            self.assertIn(self.one.as_uri(),launch.call_args_list[0].args[0])
    def test_diagnostic_counts_without_paths(self):
        raw=self.rows(["Home","A - "+str(self.one),"B - "+str(self.two)])
        buf=io.StringIO()
        with patch.object(m,"nemo_title_ready",return_value=True),patch.object(m,"xquery",return_value=raw),patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"process_exe",return_value="/usr/bin/nemo"),contextlib.redirect_stdout(buf):
            m.nemo_title_control("nemo-title-check",[])
        result=buf.getvalue()
        self.assertIn("Title-derived locations: 2",result)
        self.assertIn("Home fallback windows: 1",result)
        self.assertNotIn(str(self.one),result)
    def test_no_title_capture_on_unverified_process(self):
        raw=self.rows(["A - "+str(self.one)])
        with patch.object(m,"nemo_title_ready",return_value=True),patch.object(m,"xquery",return_value=raw),patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"process_exe",return_value="/usr/bin/other"),patch.object(m,"nemo_locations",return_value=[]):
            self.assertEqual(m.capture_context(["nemo"])["sources"]["nemo"],"unavailable")

if __name__=="__main__":unittest.main(verbosity=2)
