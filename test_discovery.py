import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location("discovery",Path(__file__).with_name("Lightweight-Session-Manager-v1.1.0.py"))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
APPID="a"*32
KEY="1"*64
KEY2="2"*64
def record(key=KEY,kind="native",classes=None,argv=None):
    return {"key":key,"kind":kind,"classes":classes or {"epiphany"},"argv":argv or ["/usr/bin/epiphany"]}
def row(cls,pid=121):
    return f"0x1234 0 {pid} {cls} synthetic-host PRIVATE URL and title\n"
class Discovery(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        for k,v in {"STATE":self.root,"DATA_LOCK":self.root/"lock","STOP":self.root/"stop"}.items():
            p=patch.object(m,k,v);p.start();self.addCleanup(p.stop)
    def launcher(self,name,exec_line,wc="",extra="",user=False):
        p=self.root/name
        p.write_text(f"[Desktop Entry]\nType=Application\nName=Test\nExec={exec_line}\nStartupWMClass={wc}\n{extra}")
        with patch.object(m,"trusted_path",return_value=True),patch.object(m,"trusted_executable",side_effect=lambda v:v if v.startswith("/") else "/usr/bin/"+v):
            return m.read_launcher(p,user)
    def test_native_epiphany(self):
        r=self.launcher("org.gnome.Epiphany.desktop","epiphany %U")
        self.assertEqual(r["argv"],["/usr/bin/epiphany"])
        self.assertIn("org.gnome.epiphany",r["classes"])
    def test_other_native_without_registration(self):
        r=self.launcher("org.example.Reader.desktop","example-reader %F","ExampleReader")
        self.assertEqual(r["argv"],["/usr/bin/example-reader"])
        self.assertIn("examplereader",r["classes"])
    def test_shell_and_nontrivial_arguments_rejected(self):
        for cmd in ["bash","sh -c 'echo test'","example --unsafe","example https://example.invalid","example %i","env example"]:
            self.assertIsNone(self.launcher("example.desktop",cmd))
    def test_core_not_reclassified(self):
        self.assertIsNone(self.launcher("firefox.desktop","firefox %U","Navigator"))
    def test_no_display_and_terminal_rejected(self):
        self.assertIsNone(self.launcher("test.desktop","test",extra="NoDisplay=true\n"))
        self.assertIsNone(self.launcher("test.desktop","test",extra="Terminal=true\n"))
    def test_valid_pwa(self):
        r=self.launcher("chrome-"+APPID+"-Default.desktop",
            "/opt/google/chrome/google-chrome --profile-directory=Default --app-id="+APPID,"crx_"+APPID,user=True)
        self.assertEqual(r["kind"],"webapp")
        self.assertEqual(r["argv"],["/opt/google/chrome/google-chrome","--profile-directory=Default","--app-id="+APPID])
    def test_profile_with_space(self):
        r=self.launcher("chrome-"+APPID+"-Profile_2.desktop",
            '/opt/google/chrome/google-chrome "--profile-directory=Profile 2" --app-id='+APPID,"crx_"+APPID,user=True)
        self.assertIsNotNone(r)
    def test_reject_pwa_untrusted_arguments_and_mismatch(self):
        base="/opt/google/chrome/google-chrome --profile-directory=Default --app-id="+APPID
        for cmd,wc in [(base+" --no-sandbox","crx_"+APPID),(base+" https://example.invalid","crx_"+APPID),(base,"wrong"),(base.replace("Default","Profile"),"crx_"+APPID),(base.replace(APPID,"b"*32),"crx_"+APPID),("bash -c "+APPID,"crx_"+APPID)]:
            self.assertIsNone(self.launcher("chrome-"+APPID+"-Default.desktop",cmd,wc,user=True))
    def test_reject_arbitrary_user_launcher(self):
        self.assertIsNone(self.launcher("example.desktop","example","example",user=True))
    def test_wrong_process_ambiguous_and_core_windows(self):
        r=record()
        with patch.object(m,"process_exe",return_value="/usr/bin/other"):
            self.assertEqual(m.window_extra_matches(row("epiphany.Epiphany"),[r])[0],{})
        with patch.object(m,"process_exe",return_value="/usr/bin/epiphany"):
            self.assertEqual(m.window_extra_matches(row("epiphany.Epiphany"),[r,record(KEY2)])[0],{})
            self.assertEqual(m.window_extra_matches(row("Navigator.firefox"),[r])[0],{})
            self.assertEqual(set(m.window_extra_matches(row("epiphany.Epiphany"),[r])[0]),{KEY})
    def test_pwa_independent_and_no_identity_no_capture(self):
        r=record(kind="webapp",classes={"crx_"+APPID},argv=["/opt/google/chrome/google-chrome","--profile-directory=Default","--app-id="+APPID])
        with patch.object(m,"process_exe",return_value="/opt/google/chrome/chrome"):
            a,c,u=m.window_extra_matches(row("google-chrome.Google-chrome")+row("crx_"+APPID+".Google-chrome"),[r])
            self.assertEqual(set(a),{KEY});self.assertEqual(c["webapp"],1)
            self.assertEqual(m.window_extra_matches(row("google-chrome.Google-chrome"),[r])[0],{})
    def test_webapp_desktop_id_and_legacy_key(self):
        import hashlib
        filename="chrome-"+APPID+"-Default.desktop"
        base="/opt/google/chrome/google-chrome --profile-directory=Default --app-id="+APPID
        old=self.launcher(filename,base,"crx_"+APPID,user=True)
        modern=self.launcher(filename,base,Path(filename).stem,user=True)
        expected=hashlib.sha256(("webapp\0"+filename+"\0"+"\0".join(old["argv"])+"\0crx_"+APPID).encode()).hexdigest()
        self.assertEqual(old["key"],modern["key"])
        self.assertEqual(old["key"],expected)
        with patch.object(m,"process_exe",return_value="/opt/google/chrome/chrome"):
            for cls in (Path(filename).stem+".Google-chrome","crx_"+APPID+".Google-chrome"):
                self.assertEqual(m.window_extra_matches(row(cls),[modern])[1]["webapp"],1)
            for cls in ("chrome-"+APPID+"-Profile_2.Google-chrome","chrome-"+"b"*32+"-Default.Google-chrome","google-chrome.Google-chrome"):
                self.assertEqual(m.window_extra_matches(row(cls),[modern])[1]["webapp"],0)
    def test_modern_webapp_wrong_profile_or_browser_rejected(self):
        base="/opt/google/chrome/google-chrome --profile-directory=Default --app-id="+APPID
        self.assertIsNone(self.launcher("chrome-"+APPID+"-Default.desktop",base,"chrome-"+APPID+"-Profile_2",user=True))
        self.assertIsNone(self.launcher("chromium-"+APPID+"-Default.desktop",base,"crx_"+APPID,user=True))
    def test_native_calendar_gtk_exact_and_pid(self):
        r=self.launcher("org.gnome.Calendar.desktop","gnome-calendar")
        with patch.object(m,"xquery",return_value='_GTK_APPLICATION_ID(UTF8_STRING) = "org.gnome.Calendar"\n'),patch.object(m,"process_exe",return_value="/usr/bin/gnome-calendar"):
            self.assertEqual(m.window_extra_matches(row("calendar.OtherClass"),[r])[1]["native"],1)
            r2=dict(r,key=KEY2)
            self.assertEqual(m.window_extra_matches(row("calendar.OtherClass"),[r,r2])[1]["native"],0)
            with patch.object(m,"process_exe",return_value="/usr/bin/other"):
                self.assertEqual(m.window_extra_matches(row("calendar.OtherClass"),[r])[1]["native"],0)
        with patch.object(m,"xquery",return_value='_GTK_APPLICATION_ID(UTF8_STRING) = "org.gnome.Calendar.Other"\n'),patch.object(m,"process_exe",return_value="/usr/bin/gnome-calendar"):
            self.assertEqual(m.window_extra_matches(row("calendar.OtherClass"),[r])[1]["native"],0)
    def test_gtk_native_duplicate_even_if_pid_unavailable(self):
        r=self.launcher("org.gnome.Calendar.desktop","gnome-calendar")
        m.write_atomic(m.extra_path(),json.dumps({"schema":1,"entries":[r["key"]]}).encode())
        def query(args):
            return row("calendar.OtherClass") if args[0]==m.WMCTRL else '_GTK_APPLICATION_ID(UTF8_STRING) = "org.gnome.Calendar"\n'
        with patch.object(m,"launcher_inventory",return_value=[r]),patch.object(m,"xquery",side_effect=query),patch.object(m,"process_exe",return_value=None),patch.object(m,"launch_argv") as launch:
            self.assertEqual(m.restore_extras(),0)
            launch.assert_not_called()
    def test_gtk_property_invalid_or_absent(self):
        for raw in ('_GTK_APPLICATION_ID:  not found.', '_GTK_APPLICATION_ID(STRING) = "https://private.invalid"', '_GTK_APPLICATION_ID(STRING) = "org.gnome.Calendar", "other"'):
            with patch.object(m,"xquery",return_value=raw):
                self.assertIsNone(m.gtk_application_id("0x1234"))
    def test_modern_webapp_duplicate_without_verified_process(self):
        filename="chrome-"+APPID+"-Default.desktop"
        r=self.launcher(filename,"/opt/google/chrome/google-chrome --profile-directory=Default --app-id="+APPID,Path(filename).stem,user=True)
        m.write_atomic(m.extra_path(),json.dumps({"schema":1,"entries":[r["key"]]}).encode())
        with patch.object(m,"launcher_inventory",return_value=[r]),patch.object(m,"xquery",return_value=row(Path(filename).stem+".Google-chrome")),patch.object(m,"process_exe",return_value=None),patch.object(m,"launch_argv") as launch:
            self.assertEqual(m.restore_extras(),0)
            launch.assert_not_called()
    def test_hash_only_snapshot_and_closed_app_removed(self):
        r=record()
        with patch.object(m,"observe_extras",return_value=({KEY:r},{"native":1,"webapp":0},0)):
            self.assertTrue(m.save_extras())
        self.assertEqual(json.loads(m.extra_path().read_text()),{"schema":1,"entries":[KEY]})
        self.assertEqual(m.extra_path().stat().st_mode & 0o777,0o600)
        with patch.object(m,"observe_extras",return_value=({},{"native":0,"webapp":0},0)):
            self.assertTrue(m.save_extras())
        self.assertEqual(m.read_extras(),[])
    def test_bad_snapshot_refuses(self):
        m.write_atomic(m.extra_path(),b'{"schema":1,"entries":["/usr/bin/bash"]}')
        with self.assertRaises(RuntimeError):m.read_extras()
    def test_failed_capture_preserves_snapshot(self):
        m.write_atomic(m.extra_path(),json.dumps({"schema":1,"entries":[KEY]}).encode())
        with patch.object(m,"observe_extras",side_effect=RuntimeError("X11 unavailable")):
            self.assertFalse(m.save_extras())
        self.assertEqual(m.read_extras(),[KEY])
    def test_restore_once_and_no_duplicate_even_unverified(self):
        r=record()
        m.write_atomic(m.extra_path(),json.dumps({"schema":1,"entries":[KEY]}).encode())
        with patch.object(m,"launcher_inventory",return_value=[r]),patch.object(m,"xquery",return_value=row("Navigator.firefox")),patch.object(m,"launch_argv") as run:
            self.assertEqual(m.restore_extras(),1);run.assert_called_once_with(r["argv"])
        with patch.object(m,"launcher_inventory",return_value=[r]),patch.object(m,"xquery",return_value=row("epiphany.Epiphany")),patch.object(m,"process_exe",return_value=None),patch.object(m,"launch_argv") as run:
            self.assertEqual(m.restore_extras(),0);run.assert_not_called()
    def test_changed_or_ambiguous_launcher_not_restored(self):
        r=record()
        m.write_atomic(m.extra_path(),json.dumps({"schema":1,"entries":[KEY]}).encode())
        for inventory in ([record(KEY2)],[r,record(KEY2)]):
            with patch.object(m,"launcher_inventory",return_value=inventory),patch.object(m,"launch_argv") as run:
                self.assertEqual(m.restore_extras(),0);run.assert_not_called()
    def test_stop_no_launch(self):
        m.STOP.touch()
        with patch.object(m,"launch_argv") as run:
            self.assertEqual(m.restore_extras(),0);run.assert_not_called()
    def test_symlink_launcher_rejected(self):
        p=self.root/"x.desktop";p.symlink_to("/etc/passwd")
        self.assertFalse(m.trusted_path(p,0))
    def test_no_forced_restart(self):
        for fresh in (False,True):
            with patch.object(m,"freeze_snapshot"),patch.object(m,"SKIP",self.root/"skip"),patch.object(m.os,"access",return_value=True),patch.object(m.subprocess,"run") as run:
                m.restart_session(fresh)
                self.assertEqual(run.call_args.args[0],["/usr/bin/cinnamon-session-quit","--reboot"])

if __name__=="__main__":unittest.main()
