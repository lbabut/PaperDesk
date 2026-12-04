"""Failure injection for probe recovery, without importing/running device code."""
import ast
from pathlib import Path
import shlex
import os
import subprocess
import tempfile
import time
import unittest

SOURCE=Path(__file__).with_name('run-rdp-usability.py')

class RdpProbeRecoveryTests(unittest.TestCase):
    def test_watchdog_survives_renewals_then_recovers_only_owned_files(self):
        calls=[]
        def capture_remote(command,data=None):
            calls.append((command,data))
            return b''
        module=ast.parse(SOURCE.read_text())
        functions=[n for n in module.body if isinstance(n,ast.FunctionDef) and n.name == 'arm_watchdog']
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); base=root/'fixture'; base.mkdir()
            apps=root/'apps'; apps.mkdir()
            system=root/'system'; system.mkdir()
            config=root/'xochitl.conf'
            main=system/'paperdesk-appload.qml'; window=system/'paperdesk-appload-window.qml'
            for name in ['xochitl.conf','old-appload.qml','old-window.qml']:
                (base/name).write_text('backup-'+name)
            owned=apps/'paperrdp-probe-owned-run'; owned.mkdir()
            (owned/'probe-run-id').write_text('owned-run')
            foreign=apps/'paperrdp-engine-probe-owned-run'; foreign.mkdir()
            (foreign/'probe-run-id').write_text('other-run')
            context=dict(remote=capture_remote,q=shlex.quote,remote_base=str(base),
                         token='owned-run',watchdog_active=False)
            exec(compile(ast.Module(body=functions,type_ignores=[]),str(SOURCE),'exec'),context)
            context['arm_watchdog']()
            script=calls[0][1].decode()
            script=script.replace('/home/root/xovi/exthome/appload',str(apps))
            script=script.replace('/home/root/xovi/exthome/qt-resource-rebuilder',str(system))
            script=script.replace('/home/root/.config/remarkable/xochitl.conf',str(config))
            script=script.replace('systemctl ', 'true ')
            script=script.replace('-gt 90', '-gt 1').replace('sleep 5','sleep 0.05')
            lease=base/'watchdog.lease'; lease.write_text(str(int(time.time())))
            proc=subprocess.Popen(['sh','-c',script],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            try:
                end=time.monotonic()+2.3
                while time.monotonic()<end:
                    pending=base/'watchdog.lease.new'; pending.write_text(str(int(time.time())))
                    os.replace(pending,lease)
                    self.assertIsNone(proc.poll(),'watchdog recovered during active renewals')
                    time.sleep(.15)
                lease.write_text('1')
                _,stderr=proc.communicate(timeout=4)
                self.assertEqual(proc.returncode,0,stderr.decode())
                self.assertFalse(owned.exists())
                self.assertTrue(foreign.exists())
                self.assertEqual(config.read_text(),'backup-xochitl.conf')
                self.assertEqual(main.read_text(),'backup-old-appload.qml')
                self.assertEqual(window.read_text(),'backup-old-window.qml')
                self.assertFalse(lease.exists())
            finally:
                if proc.poll() is None:
                    proc.terminate(); proc.communicate(timeout=3)

    def test_watchdog_stays_armed_until_restore_checks_pass(self):
        tree=ast.parse(SOURCE.read_text())
        main=next(node for node in tree.body if isinstance(node,ast.Try) and node.finalbody)
        cleanup=main.finalbody[0]
        self.assertIsInstance(cleanup,ast.Try)
        first_disarm=next(i for i,node in enumerate(cleanup.body)
                          if isinstance(node,ast.Expr) and isinstance(node.value,ast.Call)
                          and getattr(node.value.func,'id',None)=='disarm_watchdog')
        restored=next(i for i,node in enumerate(cleanup.body)
                      if isinstance(node,ast.If) and getattr(node.test,'id',None)=='stopped')
        self.assertGreater(first_disarm,restored)
        handler=cleanup.handlers[0]
        self.assertIn("if not report['recovery_errors']",ast.unparse(handler))

    def test_remote_renews_expired_lease_for_actual_shell(self):
        class LocalSubprocess:
            @staticmethod
            def run(command, **kwargs):
                return subprocess.run(['sh', '-c', command[-1]], **kwargs)
        module=ast.parse(SOURCE.read_text())
        functions=[node for node in module.body if isinstance(node,ast.FunctionDef) and node.name == 'remote']
        with tempfile.TemporaryDirectory() as directory:
            lease=Path(directory)/'watchdog.lease'
            lease.write_text('1\n')
            context=dict(subprocess=LocalSubprocess,ssh=['local'],q=shlex.quote,
                         remote_base=directory,watchdog_active=True)
            exec(compile(ast.Module(body=functions,type_ignores=[]),str(SOURCE),'exec'),context)
            self.assertEqual(context['remote']('printf ok'),b'ok')
            self.assertLess(abs(time.time()-int(lease.read_text())),5)

    def test_remote_refreshes_watchdog_lease_content(self):
        calls=[]
        class Result:
            returncode=0
            stdout=b'ok'
        class Subprocess:
            @staticmethod
            def run(command, **kwargs):
                calls.append(command)
                return Result()
        module=ast.parse(SOURCE.read_text())
        functions=[node for node in module.body if isinstance(node,ast.FunctionDef) and node.name == 'remote']
        context=dict(subprocess=Subprocess,ssh=['ssh'],q=shlex.quote,
                     remote_base='/private/fixture',watchdog_active=True)
        exec(compile(ast.Module(body=functions,type_ignores=[]),str(SOURCE),'exec'),context)
        self.assertEqual(context['remote']('true'),b'ok')
        self.assertIn('date +%s > /private/fixture/watchdog.lease.new && mv -f /private/fixture/watchdog.lease.new /private/fixture/watchdog.lease && true',calls[0][-1])

    def test_journal_reads_a_bounded_tail(self):
        source=SOURCE.read_text()
        self.assertIn("_PID='+str(pid)+' -n 300 --no-pager",source)

    def test_fifo_probe_retries_startup_race(self):
        source=SOURCE.read_text()
        self.assertIn('for _ in range(4):',source)
        self.assertIn("timeout 2 sh -c",source)

    def test_second_orientation_refreshes_uncertain_profile_state(self):
        source=SOURCE.read_text()
        self.assertIn("if direction=='landscape':command('refresh',expectedCount=2)",source)

    def test_watchdog_is_token_bound_and_restores_only_its_probe_apps(self):
        calls=[]
        def remote(command,data=None):
            calls.append((command,data))
            return b''
        module=ast.parse(SOURCE.read_text())
        functions=[node for node in module.body if isinstance(node,ast.FunctionDef) and node.name == 'arm_watchdog']
        context=dict(remote=remote,q=shlex.quote,remote_base='/private/fixture',
                     token='owned-run',watchdog_active=False)
        exec(compile(ast.Module(body=functions,type_ignores=[]),str(SOURCE),'exec'),context)
        context['arm_watchdog']()
        self.assertTrue(context['watchdog_active'])
        self.assertEqual(len(calls),2)
        script=calls[0][1].decode()
        self.assertIn('paperrdp-probe-$token',script)
        self.assertIn('paperrdp-engine-probe-$token',script)
        self.assertIn('paperrdp-profile-probe-$token',script)
        self.assertIn('test "$(cat "$d/probe-run-id")" = "$token"',script)
        self.assertIn('cp -p "$base/old-appload.qml" "$main"',script)
        self.assertIn('cp -p "$base/old-window.qml" "$window"',script)
        self.assertIn('systemctl start xochitl',script)
        self.assertIn('date +%s >',calls[1][0])

    def recovery(self, rejected):
        calls=[]
        def remote(command):
            calls.append(command)
            if rejected(command):
                raise OSError('Injected recovery I/O failure')
            return b''
        module=ast.parse(SOURCE.read_text())
        functions=[node for node in module.body if isinstance(node,ast.FunctionDef) and node.name in ('rollback_apps','fallback_recovery')]
        context=dict(remote=remote,q=shlex.quote,remote_base='/private/fixture',apps='/apps',qrr='/qrr/window.qml',main_qrr='/qrr/main.qml',ids={'ui':'test-ui','engine':'test-engine','helper':'test-helper'},token='owned-run')
        exec(compile(ast.Module(body=functions,type_ignores=[]),str(SOURCE),'exec'),context)
        errors=context['fallback_recovery']()
        return calls,errors

    def assert_restart_attempted(self,calls):
        self.assertTrue(any('systemctl start xochitl' in command for command in calls))
        self.assertTrue(any('/old-appload.qml' in command for command in calls))
        self.assertTrue(any('/xochitl.conf' in command for command in calls))

    def test_app_rollback_failure_still_restores_settings_and_restarts(self):
        calls,errors=self.recovery(lambda command:'/previous-apps/paperrdp' in command)
        self.assertTrue(errors)
        self.assert_restart_attempted(calls)
        self.assertTrue(any('/previous-apps/paperrdp-profile' in command for command in calls))

    def test_one_probe_cleanup_failure_does_not_skip_other_cleanup_or_restart(self):
        calls,errors=self.recovery(lambda command:'/test-ui/probe-run-id' in command)
        self.assertTrue(errors)
        self.assert_restart_attempted(calls)
        self.assertTrue(any('/test-helper/probe-run-id' in command for command in calls))

    def test_stop_or_config_failure_still_attempts_all_recovery_steps(self):
        calls,errors=self.recovery(lambda command:command=='systemctl stop xochitl' or '/xochitl.conf' in command)
        self.assertGreaterEqual(len(errors),2)
        self.assert_restart_attempted(calls)

    def test_successful_recovery_reports_no_errors(self):
        calls,errors=self.recovery(lambda command:False)
        self.assertEqual(errors,[])
        self.assert_restart_attempted(calls)
        for name in ['test-ui','test-engine','test-helper']:
            self.assertTrue(any(name+'/probe-run-id' in command and 'owned-run' in command for command in calls))

if __name__=='__main__':unittest.main()
