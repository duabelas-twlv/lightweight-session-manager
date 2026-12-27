import importlib.util
import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile, json, os, subprocess

def load(name,file):
    s=importlib.util.spec_from_file_location(name,Path(__file__).with_name(file))
    m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
m=load("lsm_context","Lightweight-Session-Manager-v1.0.0.py")
BASE="""0x1  0 100 nemo-desktop.Nemo-desktop host Desktop
0x2  0 101 gnome-terminal-server.Gnome-terminal host SECRET TITLE
0x3  1 101 gnome-terminal-server.Gnome-terminal host SSH password
0x4  0 102 nemo.Nemo host secrets
"""
class Context(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        m.HOME=self.root/"home";m.HOME.mkdir()
        m.STATE=self.root/"state";m.STATE.mkdir()
        m.SNAP=m.STATE/"snapshot.json";m.DATA_LOCK=m.STATE/"data.lock";m.STOP=m.STATE/"stop";m.FREEZE=m.STATE/"freeze"
        self.one=m.HOME/"Project 1";self.one.mkdir()
        self.two=m.HOME/"Project 2";self.two.mkdir()
        self.mounts=[(Path("/"),"ext4")]
    def tearDown(self):self.tmp.cleanup()
    def data(self,app="terminal",paths=None):
        return {"schema":1,"apps":[app],"locations":{a:([str(self.one)] if paths is None else paths) if a==app else [] for a in m.CONTEXT_APPS},"sources":{a:"auto" if a==app else "absent" for a in m.CONTEXT_APPS}}
    def write(self,data):
        m.write_atomic(m.context_path(),json.dumps(data).encode())
    def test_parse_pids(self):
        self.assertEqual(m.parse_context_windows(BASE),{"terminal":[101,101],"nemo":[102]})
    def test_invalid_pids(self):
        with self.assertRaises(RuntimeError):m.parse_context_windows("broken")
    def test_local_folder(self):
        self.assertEqual(m.local_directory(str(self.one),self.mounts),str(self.one))
    def test_outside_home(self):
        self.assertIsNone(m.local_directory("/etc",self.mounts))
    def test_reject_hidden(self):
        p=m.HOME/".ssh";p.mkdir()
        self.assertIsNone(m.local_directory(str(p),self.mounts))
    def test_reject_traversal(self):
        self.assertIsNone(m.local_directory(str(self.one)+"/../Project 2",self.mounts))
    def test_reject_symlink(self):
        p=m.HOME/"link";p.symlink_to(self.one,target_is_directory=True)
        self.assertIsNone(m.local_directory(str(p),self.mounts))
    def test_nonlocal_mount_before_stat(self):
        with patch.object(m.os,"open") as op:
            self.assertIsNone(m.local_directory(str(self.one),self.mounts+[(self.one,"nfs")]))
            op.assert_not_called()
    def test_missing_dir(self):
        self.assertIsNone(m.local_directory(str(m.HOME/"missing"),self.mounts))
    def test_file_not_dir(self):
        f=m.HOME/"file";f.write_text("dummy")
        self.assertIsNone(m.local_directory(str(f),self.mounts))
    def test_terminal_multiple_shells(self):
        with patch.object(m,"terminal_children",return_value=[(1,str(self.one)),(2,str(self.two))]) as child:
            self.assertEqual(m.terminal_locations([101,101],self.mounts),[str(self.one),str(self.two)])
            child.assert_called_once_with(101)
    def test_unsafe_cwd_home(self):
        with patch.object(m,"terminal_children",return_value=[(1,"/root/secret")]):
            self.assertEqual(m.terminal_locations([101],self.mounts),[str(m.HOME)])
    def test_live_local_shell_cwd(self):
        # Real kernel /proc and real PTY child; only parent executable is mocked.
        import pty,signal,time
        pid,fd=pty.fork()
        if pid==0:
            try:
                os.chdir(self.one)
                os.execv("/bin/bash",["bash","--noprofile","--norc","-i"])
            finally:os._exit(127)
        try:
            parent=os.getpid();original=m.process_exe
            with patch.object(m,"process_exe",side_effect=lambda p: "/usr/libexec/gnome-terminal-server" if p==parent else original(p)):
                deadline=time.monotonic()+3
                found=[]
                while time.monotonic()<deadline:
                    found=m.terminal_children(parent)
                    if (pid,str(self.one)) in found:break
                    time.sleep(.05)
                self.assertIn((pid,str(self.one)),found)
        finally:
            try:os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:pass
            os.waitpid(pid,0);os.close(fd)
    def test_terminal_shell_cap(self):
        with patch.object(m,"terminal_children",return_value=[(i,str(self.one)) for i in range(9)]):
            self.assertEqual(m.terminal_locations([101],self.mounts),[])
    def test_variant_array(self):
        self.assertEqual(m.parse_location_variant("(<['file:///home/a', 'file:///home/b']>,)"),["file:///home/a","file:///home/b"])
    def test_variant_map(self):
        self.assertEqual(m.parse_location_variant("(<{'one': ['file:///a'], 'two': ['file:///b']}>,)"),["file:///a","file:///b"])
    def test_variant_reject_code(self):
        with self.assertRaises((ValueError,SyntaxError,RuntimeError)):m.parse_location_variant("(<__import__('os').system('bad')>,)")
    def test_uri_rejects_remote(self):
        for uri in ["smb://host/share","file://host/home/a","file:///home/a?secret=foo","file:///home/%ZZ","file:////host/share"]:
            self.assertIsNone(m.file_uri_path(uri))
        self.assertEqual(m.file_uri_path("file:///home/a%20b"),"/home/a b")
    def test_nemo_owner_mismatch(self):
        with patch.object(m,"dbus_owner_pid",return_value=(":1.4",999)),patch.object(m,"dbus_call") as call:
            self.assertEqual(m.nemo_locations([102],self.mounts),[])
            call.assert_not_called()
    def test_nemo_property_valid(self):
        uri=self.one.as_uri()
        with patch.object(m,"dbus_owner_pid",return_value=(":1.4",102)),patch.object(m,"process_exe",return_value="/usr/bin/nemo"),patch.object(m,"dbus_call",return_value="(<"+repr({"id":[uri]})+">,)"):
            self.assertEqual(m.nemo_locations([102],self.mounts),[str(self.one)])
    def test_nemo_failure_fallback_pin(self):
        with patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"xquery",return_value=BASE),patch.object(m,"nemo_locations",side_effect=RuntimeError("unavailable")):
            m.context_control("context-pin",["nemo",str(self.one)])
            data=m.capture_context(["nemo"])
        self.assertEqual(data["sources"]["nemo"],"pinned")
        self.assertEqual(data["locations"]["nemo"],[str(self.one)])
    def test_context_private_and_no_title(self):
        with patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"xquery",return_value=BASE),patch.object(m,"terminal_locations",return_value=[str(self.one)]):
            self.assertTrue(m.save_context(["terminal"]))
        self.assertEqual(m.context_path().stat().st_mode&0o777,0o600)
        self.assertNotIn("SECRET",m.context_path().read_text())
        self.assertEqual(m.read_context()["locations"]["terminal"],[str(self.one)])
    def test_context_rejects_public(self):
        self.write(self.data());m.context_path().chmod(0o644)
        with self.assertRaises(RuntimeError):m.read_context()
    def test_context_schema_rejects_command(self):
        d=self.data();d["command"]="ssh foo";self.write(d)
        with self.assertRaises(RuntimeError):m.read_context()
    def test_context_rejects_nonhome(self):
        self.write(self.data(paths=["/etc"]))
        with self.assertRaises(RuntimeError):m.read_context()
    def test_context_stale_on_capture_failure(self):
        self.write(self.data())
        with patch.object(m,"capture_context",side_effect=RuntimeError("failure")):
            self.assertFalse(m.save_context(["terminal"]))
        self.assertFalse(m.context_path().exists())
    def test_terminal_argv_no_replay(self):
        path=self.one/"$(touch NEVER)";path.mkdir()
        argv=m.context_argv("terminal","/usr/bin/gnome-terminal",str(path))
        self.assertIn("--working-directory="+str(path),argv)
        self.assertEqual(argv[-4:],["/bin/bash","--noprofile","--norc","-i"])
        self.assertNotIn("-c",argv)
    def test_nemo_argv_file_uri(self):
        self.assertEqual(m.context_argv("nemo","/usr/bin/nemo",str(self.one)),["/usr/bin/nemo","--no-default-window",self.one.as_uri()])
    def test_restore_multiple(self):
        with patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"launch_argv") as launch:
            self.assertTrue(m.restore_context_app("terminal","/usr/bin/gnome-terminal",self.data(paths=[str(self.one),str(self.two)]),["terminal"]))
            self.assertEqual(launch.call_count,2)
    def test_missing_fallback(self):
        with patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"launch_argv") as launch:
            m.restore_context_app("terminal","/usr/bin/gnome-terminal",self.data(paths=[str(m.HOME/"missing")]),["terminal"])
            self.assertIn("--working-directory="+str(m.HOME),launch.call_args.args[0])
    def test_mismatched_snapshot_home(self):
        with patch.object(m,"mount_table",return_value=self.mounts),patch.object(m,"launch_argv") as launch:
            m.restore_context_app("terminal","/usr/bin/gnome-terminal",self.data(),["terminal","firefox"])
            self.assertIn("--working-directory="+str(m.HOME),launch.call_args.args[0])
    def test_duplicate_skip_entire_batch(self):
        self.write(self.data())
        m.write_atomic(m.SNAP,json.dumps({"schema":1,"saved_at":1,"apps":["terminal"]}).encode())
        with patch.object(m,"observe",return_value=(["terminal"],0)),patch.object(m,"restore_context_app") as launch:
            self.assertEqual(m.restore(),[]);launch.assert_not_called()
    def test_disable_clears_private_data(self):
        self.write(self.data())
        m.write_atomic(m.pins_path(),json.dumps({"terminal":[str(self.one)]}).encode())
        m.context_control("context-disable",[])
        self.assertFalse(m.context_path().exists());self.assertFalse(m.pins_path().exists())
        self.assertFalse(m.capture_context(["terminal"]))
        m.context_control("context-enable",[])
        self.assertFalse(m.disabled_path().exists())
    def test_launch_argv_no_shell(self):
        with patch.object(m.subprocess,"Popen") as pop:
            m.launch_argv(["/usr/bin/nemo",self.one.as_uri()])
            self.assertNotIn("shell",pop.call_args.kwargs)
            self.assertEqual(pop.call_args.args[0][1],self.one.as_uri())

if __name__=="__main__":unittest.main(verbosity=2)
