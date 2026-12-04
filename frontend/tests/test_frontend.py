"""Verify standalone frontend hosting and runtime API configuration."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import threading
import unittest
from urllib.request import Request,urlopen
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parents[1]

class FrontendTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT/'serve.py').exists(),'Standalone frontend server must exist')
        spec=importlib.util.spec_from_file_location('frontend_server',ROOT/'serve.py')
        self.module=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.module)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.module.DIST = shutil.copytree(ROOT/'dist', Path(temporary.name)/'dist')
        self.api='http://127.0.0.1:9876'
        self.server=self.module.create_server(port=0,api_base=self.api)
        thread=threading.Thread(target=self.server.serve_forever,daemon=True);thread.start()
        def shutdown():self.server.shutdown();self.server.server_close();thread.join(5)
        self.addCleanup(shutdown)
        self.base=f'http://127.0.0.1:{self.server.server_address[1]}'

    def test_static_page_and_runtime_configuration_work_without_backend(self):
        with urlopen(self.base+'/') as response:
            html=response.read().decode()
            self.assertIn('text/html',response.headers['Content-Type'])
            self.assertIn(self.api,response.headers['Content-Security-Policy'])
            self.assertIn('<div id="app"></div>', html)
        with urlopen(self.base+'/config.json') as response:
            config=json.load(response)
            self.assertEqual(config['apiBase'],self.api)
        assets = [(resource, 'text/javascript' if resource.endswith('.js') else 'text/css')
                  for resource in re.findall(r'(?:src|href)="(/[^"\s]+\.(?:js|css))"', html)]
        self.assertTrue(any(asset.startswith('/assets/') and mime == 'text/javascript' for asset, mime in assets))
        for asset, mime in assets:
            with self.subTest(asset=asset), urlopen(self.base+asset) as response:
                self.assertEqual(response.status,200)
                self.assertIn(mime,response.headers['Content-Type'])
                self.assertTrue(response.read())

    def test_frontend_does_not_expose_api_or_server_files(self):
        for path in ('/api/v1/state','/serve.py','/../serve.py','/%2e%2e/serve.py','/tests/test_frontend.py'):
            with self.assertRaises(HTTPError) as missing:urlopen(self.base+path)
            self.assertEqual(missing.exception.code,404)
        with self.assertRaises(HTTPError) as wrong_host:
            urlopen(Request(self.base+'/',headers={'Host':'untrusted.example'}))
        self.assertEqual(wrong_host.exception.code,403)

    def test_rebuild_serves_the_new_bundle_without_restarting_the_server(self):
        app_bundle = self.module.DIST/'assets'/'index-rebuilt.js'
        app_bundle.write_text('export const ready = true;', encoding='utf-8')
        (self.module.DIST/'index.html').write_text('<script type="module" src="/assets/index-rebuilt.js"></script>', encoding='utf-8')
        with urlopen(self.base+'/') as response:
            self.assertIn(b'/assets/index-rebuilt.js', response.read())
        with urlopen(self.base+'/assets/index-rebuilt.js') as response:
            self.assertEqual(response.read(), b'export const ready = true;')
            self.assertIn('text/javascript', response.headers['Content-Type'])

    def test_duplicate_frontend_start_reports_occupied_port_without_traceback(self):
        result=subprocess.run([sys.executable,str(ROOT/'serve.py'),'--port',str(self.server.server_address[1])],
            capture_output=True,text=True,encoding='utf-8',timeout=15,
            env={**os.environ,'PYTHONIOENCODING':'utf-8'})
        self.assertEqual(result.returncode,2,result.stderr)
        self.assertNotIn('Traceback',result.stderr)
        self.assertIn('端口',result.stderr)
        self.assertIn(str(self.server.server_address[1]),result.stderr)
        with urlopen(self.base+'/') as response:self.assertEqual(response.status,200)

    def test_duplicate_frontend_start_reuses_existing_page_with_matching_api(self):
        result = subprocess.run([sys.executable, str(ROOT/'serve.py'), '--port', str(self.server.server_address[1]),
                                 '--api-base', self.api], capture_output=True, text=True, encoding='utf-8', timeout=15,
                                env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('前端已在运行', result.stdout)
        with urlopen(self.base+'/config.json') as response:
            self.assertEqual(json.load(response)['apiBase'], self.api)

    def test_invalid_api_configuration_is_rejected(self):
        for address in ('javascript:alert(1)','http://user:secret@localhost:8765','http://localhost:8765/api',
                        'http://localhost:8765/?secret=1','http://localhost:8765;bad'):
            with self.assertRaises(ValueError):self.module.create_server(port=0,api_base=address)

if __name__=='__main__':unittest.main()
