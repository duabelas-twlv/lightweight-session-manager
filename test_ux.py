import importlib.util
from pathlib import Path
import tempfile, unittest, subprocess
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('lsm',Path(__file__).with_name('Lightweight-Session-Manager-v1.1.0.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class UX(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  m.STATE=Path(self.tmp.name)
  access=patch.object(m.os,"access",return_value=True);access.start();self.addCleanup(access.stop)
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
   m.restart_session(True);self.assertTrue(m.SKIP.exists());run.assert_called_once_with(['/usr/bin/cinnamon-session-quit','--reboot'],check=True,timeout=20)
 def test_restart_restore(self):
  m.SKIP.touch()
  with patch.object(m,'freeze_snapshot'),patch.object(m.subprocess,'run'):
   m.restart_session();self.assertFalse(m.SKIP.exists())
 def test_restart_failure(self):
  m.FREEZE.touch()
  with patch.object(m,'freeze_snapshot'),patch.object(m.subprocess,'run',side_effect=subprocess.CalledProcessError(1,'reboot')):
   with self.assertRaises(subprocess.CalledProcessError):m.restart_session(True)
  self.assertFalse(m.FREEZE.exists());self.assertFalse(m.SKIP.exists())
 def captured(self, unknown=0, layout=True, context=True, fail=False):
  matched={'a'*64:{'kind':'native'}}
  with patch.object(m,'observe',return_value=(['calculator','firefox'],unknown)),patch.object(m,'save_layout',return_value=layout),patch.object(m,'save_context',return_value=context),patch.object(m,'observe_extras',side_effect=RuntimeError('private details') if fail else None,return_value=(matched,{'native':1,'webapp':0},unknown)):
   return m.friendly_snapshot()
 def test_notification_success_and_state(self):
  title,msg,warning=self.captured()
  self.assertEqual(title,'Session saved')
  self.assertFalse(warning)
  self.assertIn('2 standard apps saved: Calculator, Firefox.',msg)
  self.assertIn('1 additional app saved automatically.',msg)
  self.assertEqual(m.read_snapshot()['apps'],['calculator','firefox'])
  self.assertEqual(m.read_extras(),['a'*64])
  self.assertNotIn('a'*64,msg)
 def test_notification_unknown_windows(self):
  title,msg,warning=self.captured(unknown=3)
  self.assertTrue(warning)
  self.assertIn('3 other windows not identified safely',msg)
  self.assertIn('may include system dialogs',msg)
 def test_notification_partial_capture(self):
  title,msg,warning=self.captured(layout=False,context=False,fail=True)
  self.assertTrue(warning)
  self.assertIn('Window layout: not updated',msg)
  self.assertIn('context: not updated',msg)
  self.assertIn('discovery could not be updated',msg)
  self.assertNotIn('private details',msg)
 def test_notification_context_disabled(self):
  m.disabled_path().touch()
  title,msg,warning=self.captured(context=False)
  self.assertFalse(warning)
  self.assertIn('context: disabled',msg)
 def test_notification_frozen(self):
  m.FREEZE.touch()
  title,msg,warning=m.friendly_snapshot()
  self.assertTrue(warning)
  self.assertEqual(title,'Session not saved')
  self.assertFalse(m.SNAP.exists())
 def test_status_friendly_and_private(self):
  self.captured()
  with patch.object(m,'observe_extras',return_value=({}, {'native':1,'webapp':0},2)):
   title,msg,warning=m.friendly_status()
  self.assertEqual(title,'Session status')
  self.assertIn('Calculator, Firefox',msg)
  self.assertIn('1 native window, 0 web app windows',msg)
  self.assertNotIn('a'*64,msg)
if __name__=='__main__':unittest.main(verbosity=2)
