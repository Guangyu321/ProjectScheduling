"""Tests exercise the real single-writer service and real HTTP handlers."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.request import Request,urlopen
from urllib.error import HTTPError
try:
    from lab_orchestrator.application.service import PanelService
    from lab_orchestrator.api.server import create_server
except ImportError:
    PanelService=create_server=None
ROOT=Path(__file__).resolve().parents[1]

class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(PanelService,'Local control service must be implemented')
        self.tmp=tempfile.TemporaryDirectory(dir=ROOT);self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)

    def service(self):
        service=PanelService(self.path,auto_interval=None)
        self.addCleanup(service.close)
        return service

    def test_service_can_pause_resume_cancel_and_create_next_batch(self):
        service=self.service()
        first=service.call('create',key='first',scenario='normal',actor='operator')
        first_id=first['run_id']
        state=service.call('tick')
        state=service.call('pause',actor='operator',expected_version=state['version'])
        for _ in range(3):state=service.call('tick')
        self.assertEqual(state['state'],'paused')
        state=service.call('resume',actor='operator',expected_version=state['version'])
        state=service.call('cancel',actor='operator',reason='Next batch',expected_version=state['version'])
        self.assertEqual(state['state'],'cancelled')
        second=service.call('create',key='second',scenario='normal',actor='operator')
        self.assertNotEqual(second['run_id'],first_id)
        self.assertEqual(len(service.call('history')),2)

    def test_service_restart_holds_batch_paused_and_preserves_identity(self):
        service=self.service()
        first=service.call('create',key='restart',scenario='normal',actor='operator')
        service.call('tick');service.close()
        resumed=self.service()
        state=resumed.call('state')
        self.assertEqual(state['run_id'],first['run_id'])
        self.assertEqual(state['control_intent'],'pause')
        for _ in range(3):state=resumed.call('tick')
        self.assertEqual(state['state'],'paused')
        self.assertEqual(len(state['commands']),1)

    def test_service_refuses_replacement_of_an_unresolved_batch(self):
        service=self.service()
        service.call('create',key='unknown',scenario='unknown',actor='operator')
        state=service.call('tick')
        self.assertEqual(state['state'],'blocked')
        with self.assertRaises(ValueError):
            service.call('create',key='replacement',scenario='normal',actor='operator')
        self.assertEqual(service.call('state')['run_id'],state['run_id'])

    def test_schedule_reports_dependencies_and_reserved_resources(self):
        service = self.service()
        state = service.call('create', key='schedule', actor='operator')
        steps = {step['id']: step for step in state['schedule']}
        self.assertEqual(steps['plate_01.move_to_scan']['status'], 'ready')
        scan = steps['plate_01.scan']
        self.assertEqual(scan['reason'], 'dependencies')
        self.assertEqual(scan['waiting_for'], ['plate_01.move_to_scan'])

        state = service.call('tick')
        steps = {step['id']: step for step in state['schedule']}
        self.assertEqual(steps['plate_01.move_to_scan']['status'], 'running')
        other = steps['plate_02.move_to_scan']
        self.assertEqual(other['reason'], 'resources')
        self.assertIn('robot_1.processing', other['waiting_for'])
        self.assertEqual(len(state['commands']), 1)

    def test_device_downline_blocks_dispatch_and_survives_restart(self):
        service = self.service()
        first = service.call('create', key='device-management', actor='operator')
        device_id = 'scanner_1'
        state = service.call('set_device_enabled', device_id=device_id, enabled=False, actor='operator')
        self.assertEqual(next(d for d in state['devices'] if d['id'] == device_id)['status'], 'disabled')
        state = service.call('tick')
        self.assertEqual(state['commands'], [])
        self.assertEqual(next(s for s in state['schedule'] if s['id'] == 'plate_01.move_to_scan')['waiting_for'], [device_id])
        service.close()

        service = self.service()
        state = service.call('state')
        self.assertEqual(state['run_id'], first['run_id'])
        self.assertFalse(next(d for d in state['devices'] if d['id'] == device_id)['enabled'])
        state = service.call('set_device_enabled', device_id=device_id, enabled=True, actor='operator')
        service.call('resume', actor='operator', expected_version=state['version'])
        self.assertEqual(len(service.call('tick')['commands']), 1)
        with self.assertRaisesRegex(ValueError, '占用'):
            service.call('set_device_enabled', device_id=device_id, enabled=False, actor='operator')

    def test_schedule_does_not_offer_dispatch_after_a_pause(self):
        service = self.service()
        state = service.call('create', key='paused-schedule', actor='operator')
        paused = service.call('pause', actor='operator', expected_version=state['version'])
        steps = {step['id']: step for step in paused['schedule']}
        self.assertEqual(steps['plate_01.move_to_scan']['status'], 'waiting')
        self.assertEqual(steps['plate_01.move_to_scan']['reason'], 'run_paused')
        self.assertEqual(service.call('tick')['commands'], [])

    def test_device_configuration_round_trip_updates_routes_and_survives_restart(self):
        service = self.service()
        revision = service.call('state')['workcell_revision']
        state = service.call('create_device', actor='operator', expected_revision=revision,
                             device={'kind': 'liquid_handler', 'number': 2, 'physical_location': 'A-02'})
        added = next(row for row in state['devices'] if row['id'] == 'liquid_handler_2')
        self.assertEqual((added['display_name'], added['status']), ('移液站-2', 'idle'))
        configuration = json.loads((self.path / 'workcell.json').read_text(encoding='utf-8'))
        self.assertIn('liquid_handler_2.slot1', configuration['transport']['reachable_locations'])
        self.assertIn('liquid_handler_2.port', {row['id'] for row in configuration['resources']})
        self.assertIn('liquid_handler_2.processing', {row['id'] for row in configuration['resources']})
        detail = service.call('device', device_id='liquid_handler_2')
        self.assertEqual(detail['slots'][0]['point'], 'liquid_handler_2.slot1')
        recipe = service.call('bootstrap')['default_recipe']
        recipe.update(id='dual_pipette', name='双移液站', execution_mode='parallel', operations=[
            {'id': 'pipette', 'capability': 'liquid.transfer', 'method_id': 'SIM_PIPETTE',
             'estimated_duration_s': 8, 'timeout_s': 18},
        ])
        report = service.call('preview_recipe', recipe=recipe)
        transfers = [entry for entry in report['timeline'] if entry['step_id'].endswith('.pipette')]
        self.assertEqual({entry['device_id'] for entry in transfers}, {'liquid_handler_1', 'liquid_handler_2'})
        self.assertLess(max(entry['started'] for entry in transfers), min(entry['ended'] for entry in transfers))
        recipe['operations'][0]['device_id'] = added['id']
        service.call('save_recipe', actor='operator', expected_version=0, recipe=recipe)
        with self.assertRaisesRegex(ValueError, '已更新'):
            service.call('update_device', device_id=added['id'], actor='operator', expected_revision=revision,
                         device={'physical_location': 'STALE'})
        updated = service.call('update_device', device_id=added['id'], actor='operator',
                               expected_revision=state['workcell_revision'], device={'number': 3, 'state': 'fault', 'slots': [
                                   {'id': 'liquid_handler_2.slot1', 'point': 'PIPETTE-B-01', 'reachable': True},
                                   {'point': 'PIPETTE-B-02', 'reachable': False},
                               ]})
        service.close()
        service = self.service()
        detail = service.call('device', device_id=added['id'])
        self.assertEqual((detail['device']['display_name'], detail['device']['status']), ('移液站-3', 'fault'))
        self.assertEqual([(p['point'], p['reachable']) for p in detail['slots']],
                         [('PIPETTE-B-01', True), ('PIPETTE-B-02', False)])
        with self.assertRaisesRegex(ValueError, '引用'):
            service.call('delete_device', device_id=added['id'], actor='operator',
                         expected_revision=updated['workcell_revision'])
        service.call('delete_recipe', actor='operator', expected_version=1, recipe_id='dual_pipette', version=1, scope='template')
        deleted = service.call('delete_device', device_id=added['id'], actor='operator',
                               expected_revision=updated['workcell_revision'])
        self.assertFalse(any(row['id'] == added['id'] for row in deleted['devices']))
        self.assertNotIn('liquid_handler_2.slot1', json.loads((self.path / 'workcell.json').read_text(encoding='utf-8'))
                         ['transport']['reachable_locations'])

    def test_topology_changes_preserve_finished_batch_across_restart(self):
        service = self.service()
        run = service.call('create', key='old-topology', actor='operator')
        payload = {'actor': 'operator', 'expected_revision': run['workcell_revision'], 'device': {'kind': 'liquid_handler'}}
        with self.assertRaisesRegex(ValueError, '批次'):
            service.call('create_device', **payload)
        service.call('cancel', actor='operator', reason='topology update', expected_version=run['version'])
        service.call('create_device', **payload)
        service.close()
        service = self.service()
        state = service.call('state')
        self.assertEqual((state['run_id'], state['state']), (run['run_id'], 'cancelled'))
        self.assertIn('liquid_handler_2', {d['id'] for d in state['devices']})

    def test_builtin_demo_redirects_to_idle_liquid_handler_and_keeps_explicit_transfer(self):
        service = self.service()
        initial = service.call('state')
        service.call('create_device', actor='operator', expected_revision=initial['workcell_revision'],
                     device={'kind': 'liquid_handler', 'number': 2})
        builtin = service.call('bootstrap')['default_recipe']
        preview = service.call('preview_recipe', recipe=builtin)
        pipetting = [entry for entry in preview['timeline'] if entry['step_id'].endswith('.pipette')]
        self.assertEqual({entry['device_id'] for entry in pipetting}, {'liquid_handler_1', 'liquid_handler_2'})
        self.assertLess(max(entry['started'] for entry in pipetting), min(entry['ended'] for entry in pipetting))

        state = service.call('create', key='builtin-auto-switch', recipe=builtin, actor='operator')
        planned = next(step['device_id'] for step in state['workflow']['steps'] if step['id'] == 'plate_01.pipette')
        alternate = 'liquid_handler_2' if planned == 'liquid_handler_1' else 'liquid_handler_1'
        service.call('set_device_enabled', device_id=planned, enabled=False, actor='operator')
        for _ in range(100):
            state = service.call('tick')
            if state['state'] == 'succeeded':
                break
        self.assertEqual(state['state'], 'succeeded')
        steps = {step['id']: step for step in state['workflow']['steps']}
        self.assertEqual(steps['plate_01.pipette']['device_id'], alternate)
        self.assertEqual(steps['plate_01.robot_seal']['source'], alternate + '.slot1')
        self.assertTrue(any(event['kind'] == 'auto_device_assigned' and event['subject'] == 'plate_01.pipette'
                            for event in state['events']))

        state = service.call('delete_device', device_id='liquid_handler_1', actor='operator',
                             expected_revision=state['workcell_revision'])
        service.call('set_device_enabled', device_id='liquid_handler_2', enabled=True, actor='operator')
        builtin = service.call('bootstrap')['default_recipe']
        self.assertEqual(builtin['id'], 'builtin_robot_demo')
        preview = service.call('preview_recipe', recipe=builtin)
        self.assertEqual({step['device_id'] for step in preview['workflow']['steps'] if step['capability'] == 'liquid.transfer'},
                         {'liquid_handler_2'})

    def test_real_http_control_and_stale_version_rejection(self):
        service=self.service()
        server=create_server(service,port=0)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def shutdown():server.shutdown();server.server_close();thread.join(5)
        self.addCleanup(shutdown)
        root=f'http://127.0.0.1:{server.server_address[1]}'
        token=json.load(urlopen(root+'/api/v1/bootstrap'))['control_token']
        def post(path,body,with_token=True):
            headers={'Content-Type':'application/json'}
            if with_token:headers['X-Control-Token']=token
            return json.load(urlopen(Request(root+path,data=json.dumps(body).encode(),headers=headers)))
        with self.assertRaises(HTTPError) as denied:
            post('/api/v1/runs',{'key':'web','scenario':'normal','actor':'operator'},False)
        self.assertEqual(denied.exception.code,403)
        state=post('/api/v1/runs',{'key':'web','scenario':'normal','actor':'operator'})
        url='/api/v1/runs/'+state['run_id']+'/pause'
        paused=post(url,{'actor':'operator','expected_version':state['version']})
        self.assertEqual(paused['state'],'paused')
        with self.assertRaises(HTTPError) as conflict:
            post(url,{'actor':'operator','expected_version':state['version']})
        self.assertEqual(conflict.exception.code,409)
        with self.assertRaises(HTTPError) as wrong:
            post('/api/v1/runs/not-this-batch/cancel',{'actor':'operator','reason':'test','expected_version':paused['version']})
        self.assertEqual(wrong.exception.code,404)
        with self.assertRaises(HTTPError) as missing_page:
            urlopen(root+'/')
        self.assertEqual(missing_page.exception.code,404)


    def test_http_cannot_pause_replacement_batch_when_requests_interleave(self):
        service=self.service()
        first=service.call('create',key='old',scenario='normal',actor='operator')
        original_call=service.call
        switched=[]
        def interleaved(action,**payload):
            if action=='pause' and not switched:
                original_call('cancel',actor='operator',reason='Replace old batch',expected_version=first['version'])
                switched.append(original_call('create',key='new',scenario='normal',actor='operator'))
            return original_call(action,**payload)
        service.call=interleaved
        server=create_server(service,port=0)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def shutdown():server.shutdown();server.server_close();thread.join(5)
        self.addCleanup(shutdown)
        root=f'http://127.0.0.1:{server.server_address[1]}'
        token=json.load(urlopen(root+'/api/v1/bootstrap'))['control_token']
        request=Request(root+'/api/v1/runs/'+first['run_id']+'/pause',
            data=json.dumps({'actor':'operator','expected_version':first['version']}).encode(),
            headers={'Content-Type':'application/json','X-Control-Token':token})
        with self.assertRaises(HTTPError) as rejected:
            urlopen(request)
        self.assertEqual(rejected.exception.code,404)
        self.assertEqual(original_call('state')['run_id'],switched[0]['run_id'])
        self.assertEqual(original_call('state')['state'],'running')

class SeparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.service=PanelService(self.tmp.name,auto_interval=None)
        self.addCleanup(self.service.close)
        self.server=create_server(self.service,port=0)
        thread=threading.Thread(target=self.server.serve_forever,daemon=True);thread.start()
        def shutdown():self.server.shutdown();self.server.server_close();thread.join(5)
        self.addCleanup(shutdown)
        self.root=f'http://127.0.0.1:{self.server.server_address[1]}'
        self.origin='http://127.0.0.1:5173'

    def test_separate_frontend_can_preflight_and_control_with_token(self):
        request=Request(self.root+'/api/v1/runs',method='OPTIONS',headers={
            'Origin':self.origin,'Access-Control-Request-Method':'POST',
            'Access-Control-Request-Headers':'content-type,x-control-token'})
        with urlopen(request) as response:
            self.assertEqual(response.status,204)
            self.assertEqual(response.headers['Access-Control-Allow-Origin'],self.origin)
            self.assertIn('x-control-token',response.headers['Access-Control-Allow-Headers'].lower())
        with urlopen(Request(self.root+'/api/v1/bootstrap',headers={'Origin':self.origin})) as response:
            self.assertEqual(response.headers['Access-Control-Allow-Origin'],self.origin)
            token=json.load(response)['control_token']
        headers={'Origin':self.origin,'Content-Type':'application/json','X-Control-Token':token}
        data=json.dumps({'actor':'operator','key':'split','scenario':'normal'}).encode()
        with urlopen(Request(self.root+'/api/v1/runs',data=data,headers=headers)) as response:
            state=json.load(response)
            self.assertEqual(state['state'],'running')
        stale=json.dumps({'actor':'operator','expected_version':-1}).encode()
        with self.assertRaises(HTTPError) as conflict:
            urlopen(Request(self.root+'/api/v1/runs/'+state['run_id']+'/pause',data=stale,headers=headers))
        self.assertEqual(conflict.exception.code,409)
        self.assertEqual(conflict.exception.headers['Access-Control-Allow-Origin'],self.origin)
        del headers['X-Control-Token']
        with self.assertRaises(HTTPError) as no_token:
            urlopen(Request(self.root+'/api/v1/runs',data=data,headers=headers))
        self.assertEqual(no_token.exception.code,403)

    def test_untrusted_origin_cannot_read_token_or_preflight(self):
        for method,path in [('GET','/api/v1/bootstrap'),('OPTIONS','/api/v1/runs')]:
            with self.assertRaises(HTTPError) as denied:
                urlopen(Request(self.root+path,method=method,headers={'Origin':'https://untrusted.example',
                    'Access-Control-Request-Method':'POST'}))
            self.assertEqual(denied.exception.code,403)
            self.assertIsNone(denied.exception.headers.get('Access-Control-Allow-Origin'))
        self.assertEqual(self.service.call('state')['state'],'empty')

    def test_custom_frontend_origin_replaces_the_default_allowlist(self):
        origin='http://localhost:8181'
        server=create_server(self.service,port=0,frontend_origins=[origin])
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            root=f'http://127.0.0.1:{server.server_address[1]}'
            with urlopen(Request(root+'/api/v1/bootstrap',headers={'Origin':origin})) as response:
                self.assertEqual(response.headers['Access-Control-Allow-Origin'],origin)
            with self.assertRaises(HTTPError) as denied:
                urlopen(Request(root+'/api/v1/bootstrap',headers={'Origin':self.origin}))
            self.assertEqual(denied.exception.code,403)
        finally:server.shutdown();server.server_close();thread.join(5)
        with self.assertRaises(ValueError):
            create_server(self.service,port=0,frontend_origins=['http://localhost:8181/path'])

    def test_api_server_does_not_serve_frontend_files(self):
        for path in ('/','/index.html','/app.js','/style.css','/config.js'):
            with self.assertRaises(HTTPError) as missing:
                urlopen(self.root+path)
            self.assertEqual(missing.exception.code,404)

if __name__=='__main__':
    unittest.main()
