"""Real CLI regressions for duplicate controllers and occupied ports."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import urlopen
from lab_orchestrator.application.service import PanelService

ROOT=Path(__file__).resolve().parents[1]

class StartupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)

    def launch(self,*args):
        return subprocess.run([sys.executable,str(ROOT/'run.py'),'--data',str(self.path),*args],
            capture_output=True,text=True,encoding='utf-8',timeout=15,
            env={**os.environ,'PYTHONIOENCODING':'utf-8'})

    def test_duplicate_start_reports_busy_database_without_traceback_or_mutation(self):
        service=PanelService(self.path,auto_interval=None);self.addCleanup(service.close)
        before=service.call('create',key='preserve-me',actor='operator')
        result=self.launch('--port','0')
        self.assertEqual(result.returncode,2,result.stderr)
        self.assertNotIn('Traceback',result.stderr)
        self.assertIn('另一个后台',result.stderr)
        self.assertIn(str(self.path),result.stderr)
        self.assertIn('Ctrl+C',result.stderr)
        self.assertEqual(service.call('state'),before)

    def test_same_cli_launch_reuses_existing_server_but_different_settings_fail(self):
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0))
            port = str(reservation.getsockname()[1])
        original = subprocess.Popen([sys.executable, str(ROOT/'run.py'), '--data', str(self.path), '--port', port],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            url = f'http://127.0.0.1:{port}/api/v1/bootstrap'
            until = time.monotonic() + 8
            while True:
                try:
                    with urlopen(url, timeout=.5) as response:
                        before = json.load(response)
                    break
                except OSError:
                    if original.poll() is not None or time.monotonic() >= until:
                        self.fail('Original HTTP server did not start')
                    time.sleep(.05)

            result = self.launch('--port', port)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('后端已在运行', result.stdout)
            with urlopen(url, timeout=2) as response:
                self.assertEqual(json.load(response)['control_token'], before['control_token'])

            for settings in (('--port', '0'), ('--port', port, '--frontend-origin', 'http://localhost:5180'),
                             ('--port', port, '--workcell', str(ROOT/'examples/workcell.json'))):
                with self.subTest(settings=settings):
                    result = self.launch(*settings)
                    self.assertEqual(result.returncode, 2, result.stdout)
                    self.assertIn('另一个后台', result.stderr)
        finally:
            original.terminate()
            original.wait(timeout=5)

    def test_port_conflict_reports_port_and_releases_database(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen()
            port=listener.getsockname()[1]
            result=self.launch('--port',str(port))
        self.assertEqual(result.returncode,2,result.stderr)
        self.assertNotIn('Traceback',result.stderr)
        self.assertIn(str(port),result.stderr)
        self.assertIn('端口',result.stderr)
        service=PanelService(self.path,auto_interval=None)
        try:self.assertEqual(service.call('state')['state'],'empty')
        finally:service.close()

if __name__=='__main__':unittest.main()
