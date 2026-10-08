"""Public entrypoints and data paths survive functional package relocation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BACKEND = Path(__file__).resolve().parents[1]


class PackageLayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=BACKEND)
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.env = {**os.environ, 'PYTHONPATH': str(BACKEND), 'PYTHONIOENCODING': 'utf-8'}

    def run_python(self, *args):
        result = subprocess.run([sys.executable, *args], cwd=self.directory, env=self.env,
                                capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_api_startup_entrypoints_are_available_outside_repository(self):
        for args in ((str(BACKEND/'run.py'), '--help'),
                     ('-m', 'lab_orchestrator.api.server', '--help')):
            with self.subTest(args=args):
                output = self.run_python(*args)
                self.assertIn('--data', output)
                self.assertIn('--frontend-origin', output)

    def test_legacy_and_grouped_demo_entrypoints_load_examples_and_write_reports(self):
        for i, module in enumerate(('lab_orchestrator.demo', 'lab_orchestrator.demos.simulation')):
            with self.subTest(module=module):
                destination = self.directory/f'demo-{i}'
                result = json.loads(self.run_python('-m', module, '--output', str(destination)))
                self.assertEqual(result['state'], 'succeeded')
                self.assertEqual(result['commands'], 24)
                report = json.loads((destination/'report.json').read_text(encoding='utf-8'))
                self.assertEqual(report['positions']['plate_02'], 'fridge_1.slot2')
                self.assertTrue((destination/'timeline.html').is_file())

    def test_relocated_service_finds_examples_and_preserves_default_data_location(self):
        script = '''
import json
from lab_orchestrator.application.service import PanelService
from lab_orchestrator.api.server import DEFAULT_DATA
service = PanelService('test-data', auto_interval=None)
try:
    state = service.call('create', key='relocated', actor='test')
    print(json.dumps({'default_data': str(DEFAULT_DATA), 'state': state['state'],
                      'steps': len(state['steps']), 'devices': len(state['devices'])}))
finally:
    service.close()
'''
        result = json.loads(self.run_python('-c', script))
        self.assertEqual(Path(result['default_data']), BACKEND.parent/'.runtime'/'console')
        self.assertEqual(result['state'], 'running')
        self.assertEqual(result['steps'], 24)
        self.assertEqual(result['devices'], 10)
        self.assertTrue((self.directory/'test-data'/'panel.sqlite').is_file())


if __name__ == '__main__':
    unittest.main()
