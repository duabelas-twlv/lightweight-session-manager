import importlib.util
from pathlib import Path
import tempfile, unittest, subprocess
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('lsm',Path(__file__).with_name('Lightweight-Session-Manager-v1.0.0.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class UX(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  m.STATE=Path(self.tmp.name)
  for k,n in [('SNAP','snapshot'),('DATA_LOCK','data.lock'),('FREEZE','freeze'),('STOP','stop'),('SKIP','skip')]:setattr(m,k,m.STATE/n)
 def test_safe_default(self):
  self.assertIn('--norc',m.context_argv('terminal','/usr/bin/gnome-terminal','/home/test'))
 def test_normal_opt_in(self):
  m.write_atomic(m.ux_flag('normal-shell'),b'enabled\n')
  self.assertEqual(m.context_argv('terminal','/usr/bin/gnome-terminal','/home/test')[-2:],['/bin/bash','-i'])
 def test_bad_opt_in(self):
  m.write_atomic(m.ux_flag('normal-shell'),b'enabled\n',0o644)
  self.assertFalse(m.normal_shell())
 def test_pause_manual(self):
  m.write_atomic(m.ux_flag('paused'),b'enabled\n')
  with patch.object(m,'observe',return_value=(['terminal'],0)),patch.object(m,'save_layout'),patch.object(m,'save_context'):
   self.assertIsNone(m.save_snapshot());self.assertEqual(m.save_snapshot(manual=True),(['terminal'],0))
 def test_frozen_manual(self):
  m.FREEZE.touch();self.assertIsNone(m.save_snapshot(manual=True))
 def test_restart_fresh(self):
  with patch.object(m,'freeze_snapshot'),patch.object(m.subprocess,'run') as run:
   m.restart_session(True);self.assertTrue(m.SKIP.exists());run.assert_called_once_with(['/usr/bin/systemctl','reboot'],check=True,timeout=20)
 def test_restart_restore(self):
  m.SKIP.touch()
  with patch.object(m,'freeze_snapshot'),patch.object(m.subprocess,'run'):
   m.restart_session();self.assertFalse(m.SKIP.exists())
 def test_restart_failure(self):
  m.FREEZE.touch()
  with patch.object(m,'freeze_snapshot'),patch.object(m.subprocess,'run',side_effect=subprocess.CalledProcessError(1,'reboot')):
   with self.assertRaises(subprocess.CalledProcessError):m.restart_session(True)
  self.assertFalse(m.FREEZE.exists());self.assertFalse(m.SKIP.exists())
if __name__=='__main__':unittest.main(verbosity=2)
