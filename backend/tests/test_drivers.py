"""Integration checks for device plugin routing."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lab_orchestrator import Engine
from lab_orchestrator.application.service import PanelService
try:
    from lab_orchestrator.devices.drivers import DriverRegistry, DeviceRouter, default_registry
except ImportError:
    DriverRegistry=DeviceRouter=default_registry=None

ROOT=Path(__file__).resolve().parents[1]

class DriverTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(DeviceRouter,'Device plugin routing must be implemented')
        self.tmp=tempfile.TemporaryDirectory(dir=ROOT);self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        self.cell=json.loads((ROOT/'examples/workcell.json').read_text(encoding='utf-8'))
        self.flow=json.loads((ROOT/'examples/workflow.json').read_text(encoding='utf-8'))

    def test_router_runs_multiple_devices_and_keeps_command_routes_after_reopen(self):
        router=DeviceRouter(self.cell,self.path/'devices',default_registry())
        self.addCleanup(router.close)
        engine=Engine(self.cell,self.path/'runtime.db',router);self.addCleanup(engine.close)
        engine.submit(self.flow,'routed');engine.tick(0)
        engine.close();router.close()
        router=DeviceRouter(self.cell,self.path/'devices',default_registry());self.addCleanup(router.close)
        engine=Engine(self.cell,self.path/'runtime.db',router);self.addCleanup(engine.close)
        engine.recover()
        result=engine.run_until_complete()
        self.assertEqual(result['state'],'succeeded')
        self.assertEqual(router.execution_count(),24)
        self.assertEqual(len(router.describe()),10)
        first=result['commands'][0]
        self.assertEqual(router.query(first['id'],result['sim_time'])['state'],'succeeded')
        self.assertEqual(router.query('missing',result['sim_time'])['state'],'unknown')

    def test_registry_rejects_duplicate_and_unknown_factories(self):
        registry=default_registry()
        with self.assertRaises(ValueError):
            registry.register('simulated',lambda config,path:None)
        with self.assertRaises(ValueError):
            registry.create('missing',{},self.path/'missing')

    def test_default_factory_selects_ten_independent_device_classes(self):
        router=DeviceRouter(self.cell,self.path/'devices',default_registry())
        self.addCleanup(router.close)
        names={d['features']['name'] for d in router.describe()}
        self.assertEqual(names, {'RobotDriver','LiquidHandlerDriver','SealerDriver','PeelerDriver',
                                'ShakerDriver','FridgeDriver','StackDriver','FluorometerDriver',
                                'CentrifugeDriver','ScannerDriver'})

    def test_two_liquid_handlers_are_numbered_and_keep_independent_instances(self):
        first = next(device for device in self.cell['devices'] if device['id'] == 'liquid_handler_1')
        second = {**first, 'id': 'liquid_handler_2'}
        self.cell['devices'].append(second)
        slot = next(location for location in self.cell['locations'] if location['id'] == 'liquid_handler_1.slot1')
        self.cell['locations'].append({**slot, 'id': 'liquid_handler_2.slot1', 'device_id': second['id']})
        self.cell['transport']['reachable_locations'].append('liquid_handler_2.slot1')
        self.cell['resources'].extend({'id': second['id'] + suffix, 'capacity': 1} for suffix in ('.processing', '.port'))
        config = self.path / 'workcell.json'
        config.write_text(json.dumps(self.cell), encoding='utf-8')
        service = PanelService(self.path / 'console', auto_interval=None, workcell_path=config)
        self.addCleanup(service.close)
        for devices in (service.call('bootstrap')['workcell']['devices'], service.call('state')['devices']):
            self.assertEqual([(row['number'], row['display_name']) for row in devices if row['kind'] == 'liquid_handler'],
                             [(1, '移液站-1'), (2, '移液站-2')])

        router = DeviceRouter(self.cell, self.path / 'devices', default_registry())
        self.addCleanup(router.close)
        left, right = (router.drivers[device['id']] for device in (first, second))
        self.assertIs(type(left.device), type(right.device))
        self.assertIsNot(left.device, right.device)
        self.assertNotEqual(left.path, right.path)
        step = next(step for step in self.flow['steps'] if step['capability'] == 'liquid.transfer')
        router.submit('first-instance', step, 0)
        self.assertEqual(right.execution_count(), 0)
        self.assertEqual(router.query('first-instance', 100)['result']['parameters']['method_id'], step['parameters']['method_id'])
        router.submit('second-instance', {**step, 'device_id': second['id'], 'location': 'liquid_handler_2.slot1',
                                          'parameters': {'method_id': 'SECOND'}}, 0)
        self.assertEqual(router.query('second-instance', 100)['result']['parameters']['method_id'], 'SECOND')
        self.assertEqual(left.execution_count(), 1)
        self.assertEqual(right.execution_count(), 1)

    def test_renumbering_device_preserves_existing_runtime(self):
        directory = self.path / 'console'
        service = PanelService(directory, auto_interval=None)
        self.addCleanup(service.close)
        run = service.call('create', key='numbering', actor='operator')
        service.close()

        liquid_handler = next(device for device in self.cell['devices'] if device['id'] == 'liquid_handler_1')
        liquid_handler['number'] = 8
        config = self.path / 'renumbered.json'
        config.write_text(json.dumps(self.cell), encoding='utf-8')
        reopened = PanelService(directory, auto_interval=None, workcell_path=config)
        self.addCleanup(reopened.close)
        state = reopened.call('state')
        self.assertEqual(state['run_id'], run['run_id'])
        display = next(device for device in state['devices'] if device['id'] == 'liquid_handler_1')
        self.assertEqual(display['display_name'], '移液站-8')

    def test_changed_device_action_reaches_engine_completion(self):
        from lab_orchestrator.devices.driver.fluorometer import FluorometerDriver
        def calibrated(device, params):
            return {'value': 321.0, 'unit': 'SIM_AU', 'method_id': params['step']['parameters']['method_id']}
        with patch.object(FluorometerDriver,'measure',calibrated):
            router=DeviceRouter(self.cell,self.path/'devices',default_registry());self.addCleanup(router.close)
            engine=Engine(self.cell,self.path/'runtime.db',router);self.addCleanup(engine.close)
            engine.submit(self.flow,'custom-device');result=engine.run_until_complete()
        self.assertEqual(result['state'],'succeeded')
        readings=[]
        for command in result['commands']:
            evidence=router.query(command['id'],result['sim_time'])
            if 'value' in evidence.get('result',{}): readings.append(evidence['result']['value'])
        self.assertEqual(readings,[321.0,321.0])
        self.assertEqual(router.execution_count(),24)

if __name__=='__main__':
    unittest.main()
