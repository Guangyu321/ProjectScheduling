"""Executable recipes, dependency safety, persistence and recovery contracts."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lab_orchestrator import Engine, Simulator
from lab_orchestrator.workflows.validation import validate
from lab_orchestrator.application.service import PanelService
from lab_orchestrator.execution.controls import ConflictError
try:
    from lab_orchestrator.workflows.recipes import compile_recipe, preview_recipe, operation_catalog
except ImportError:
    compile_recipe = preview_recipe = operation_catalog = None

ROOT = Path(__file__).resolve().parents[1]


def recipe():
    return {
        'id': 'repeat_measure', 'name': '重复检测实验', 'version': 1,
        'execution_mode': 'serial',
        'plates': [
            {'id': 'sample_a', 'barcode': 'A001', 'type': 'SIM_96',
             'initial_location': 'stack_1.slot1', 'final_location': 'fridge_1.slot1'},
            {'id': 'sample_b', 'barcode': 'B001', 'type': 'SIM_96',
             'initial_location': 'stack_1.slot2', 'final_location': 'fridge_1.slot2'},
        ],
        'operations': [
            {'id': 'read_before', 'capability': 'fluorescence.measure', 'method_id': 'READ_A',
             'estimated_duration_s': 2, 'timeout_s': 10},
            {'id': 'mix', 'capability': 'plate.shake', 'method_id': 'MIX_A',
             'estimated_duration_s': 3, 'timeout_s': 10},
            {'id': 'read_after', 'capability': 'fluorescence.measure', 'method_id': 'READ_B',
             'estimated_duration_s': 2, 'timeout_s': 10},
        ],
    }


class RecipeTests(unittest.TestCase):
    def setUp(self):
        self.cell = json.loads((ROOT/'examples/workcell.json').read_text(encoding='utf-8'))
        self.assertIsNotNone(compile_recipe, 'A configurable recipe compiler is required')

    def test_preview_uses_device_specific_action_validation(self):
        from lab_orchestrator.devices.driver.fluorometer import FluorometerDriver
        def invalid_reading(device, params):
            return {'value': float('nan'), 'unit': 'SIM_AU',
                    'method_id': params['step']['parameters']['method_id']}
        with patch.object(FluorometerDriver, 'measure', invalid_reading):
            with self.assertRaises(ValueError): preview_recipe(self.cell, recipe())

    def test_reordered_repeated_operations_generate_valid_transports_and_finish(self):
        flow = compile_recipe(self.cell, recipe())
        operations = [s for s in flow['steps'] if s['kind'] == 'process']
        self.assertEqual([s['capability'] for s in operations[:3]],
                         ['fluorescence.measure', 'plate.shake', 'fluorescence.measure'])
        self.assertEqual(len(flow['steps']), 14)
        self.assertEqual(flow['steps'][0]['source'], 'stack_1.slot1')
        self.assertEqual(flow['steps'][0]['target'], 'reader_1.slot1')
        self.assertIn('sample_a.move_to_finish', flow['steps'][7]['depends_on'])
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            simulator = Simulator(Path(directory)/'device.db')
            engine = Engine(self.cell, Path(directory)/'run.db', simulator)
            try:
                engine.submit(flow, 'free-composition')
                result = engine.run_until_complete()
                self.assertEqual(result['state'], 'succeeded')
                self.assertEqual(result['positions'], {'sample_a': 'fridge_1.slot1', 'sample_b': 'fridge_1.slot2'})
                self.assertEqual(simulator.execution_count(), 14)
            finally:
                engine.close(); simulator.close()

    def test_device_binding_uses_capability_and_accepts_a_compatible_replacement(self):
        other = copy.deepcopy(next(d for d in self.cell['devices'] if d['id'] == 'reader_1'))
        other['id'] = 'reader_2'
        self.cell['devices'].append(other)
        self.cell['locations'].append({'id': 'reader_2.slot1', 'device_id': 'reader_2',
                                       'capacity': 1, 'plate_types': ['SIM_96']})
        self.cell['transport']['reachable_locations'].append('reader_2.slot1')
        self.cell['resources'] += [{'id': 'reader_2.processing', 'capacity': 1}, {'id': 'reader_2.port', 'capacity': 1}]
        data = recipe(); data['operations'][0]['device_id'] = 'reader_2'
        flow = compile_recipe(self.cell, data)
        self.assertEqual(flow['steps'][1]['device_id'], 'reader_2')
        self.assertEqual(flow['steps'][0]['target'], 'reader_2.slot1')
        self.cell['devices'] = [d for d in self.cell['devices'] if d['id'] != 'reader_1']
        self.cell['locations'] = [p for p in self.cell['locations'] if p['device_id'] != 'reader_1']
        self.cell['transport']['reachable_locations'].remove('reader_1.slot1')
        data = recipe()
        self.assertEqual(compile_recipe(self.cell, data)['steps'][1]['device_id'], 'reader_2')

    def test_adjacent_operations_at_same_station_need_no_extra_transport(self):
        data = recipe(); data['operations'].pop(1)
        flow = compile_recipe(self.cell, data)
        first = [s for s in flow['steps'] if s['plate_id'] == 'sample_a']
        self.assertEqual([s['kind'] for s in first], ['transport', 'process', 'process', 'transport'])
        self.assertEqual(first[2]['parameters']['method_id'], 'READ_B')

    def test_more_than_eight_plates_share_stack_supply_and_storage_intake(self):
        data = recipe()
        data['execution_mode'] = 'parallel'
        data['operations'] = [data['operations'][0]]
        data['plates'] = [{**data['plates'][0], 'id': f'plate_{number:02d}', 'barcode': f'B{number:02d}'}
                          for number in range(12, 0, -1)]
        report = preview_recipe(self.cell, data)
        starts = sorted((row for row in report['timeline'] if row['step_id'].endswith('.move_to_read_before')),
                        key=lambda row: row['started'])
        self.assertEqual([row['plate_id'] for row in starts], [plate['id'] for plate in data['plates']])
        self.assertEqual(report['summary']['processes'], 12)
        self.assertEqual(report['summary']['transports'], 24)

        data['plates'][0]['initial_location'] = data['plates'][1]['initial_location'] = 'buffer.slot1'
        with self.assertRaisesRegex(ValueError, '容量'):
            compile_recipe(self.cell, data)

    def test_shared_stack_recovery_keeps_the_head_plate_in_the_queue(self):
        data = recipe()
        data['execution_mode'] = 'parallel'
        data['plates'][1]['initial_location'] = data['plates'][0]['initial_location']
        data['operations'] = data['operations'][:1]
        move = 'sample_a.move_to_read_before'
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            simulator = Simulator(Path(directory) / 'devices.db', faults={move: 'unknown'})
            engine = Engine(self.cell, Path(directory) / 'run.db', simulator)
            try:
                engine.submit(compile_recipe(self.cell, data), 'stack-recovery')
                engine.tick(0)
                command = engine.snapshot()['commands'][0]
                self.assertEqual(command['state'], 'blocked')
                engine.resolve(command['id'], 'not_started', actor='operator', reason='确认首板还在堆栈', evidence={
                    'device_stopped': True, 'plate_id': 'sample_a', 'location': 'stack_1.slot1', 'observation': '两块板仍在供料口',
                })
                engine.resume(actor='operator')
                result = engine.run_until_complete()
                self.assertEqual(result['state'], 'succeeded')
                arrivals = [row['step_id'] for row in result['commands']
                            if row['state'] == 'succeeded' and row['step_id'].endswith('.move_to_read_before')]
                self.assertEqual(arrivals, [move, 'sample_b.move_to_read_before'])
            finally:
                engine.close()
                simulator.close()

    def test_parallel_auto_match_splits_work_across_two_online_liquid_handlers(self):
        first, second = 'liquid_handler_1', 'liquid_handler_2'
        other = next(d for d in self.cell['devices'] if d['id'] == first)
        self.cell['devices'].append({**other, 'id': second})
        self.cell['locations'].append({'id': second + '.slot1', 'device_id': second,
                                       'capacity': 1, 'plate_types': ['SIM_96']})
        self.cell['transport']['reachable_locations'].append(second + '.slot1')
        self.cell['resources'] += [{'id': second + suffix, 'capacity': 1} for suffix in ('.processing', '.port')]
        data = recipe()
        data['execution_mode'] = 'parallel'
        data['operations'] = [{'id': 'pipette', 'capability': 'liquid.transfer', 'method_id': 'SIM_PIPETTE_V1',
                               'estimated_duration_s': 8, 'timeout_s': 18}]
        report = preview_recipe(self.cell, data)
        transfers = sorted((entry for entry in report['timeline'] if entry['step_id'].endswith('.pipette')),
                           key=lambda entry: entry['started'])
        self.assertEqual([entry['device_id'] for entry in transfers], [first, second])
        self.assertLess(transfers[1]['started'], transfers[0]['ended'])

        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            simulator = Simulator(Path(directory) / 'devices.db')
            engine = Engine(self.cell, Path(directory) / 'run.db', simulator)
            try:
                workflow = compile_recipe(self.cell, data)
                engine.submit(workflow, 'select-on-dispatch')
                moves = engine.scheduler.automatic_routes(workflow)
                arrival = workflow['steps'][0]
                positions = {plate['id']: plate['initial_location'] for plate in workflow['plates']}
                certainty = dict.fromkeys(positions, 'known')
                choice, _, blocked, _ = engine.scheduler.choose_route(
                    arrival, moves[arrival['id']], {first + '.processing'}, positions, certainty)
                self.assertIsNone(blocked)
                self.assertEqual(choice['target'], second + '.slot1')
                engine.scheduler.device_states[first] = 'offline'
                engine.tick(0)
                definitions = {step['id']: step for step in engine.workflow()['steps']}
                arrival = definitions['sample_a.move_to_pipette']
                self.assertEqual(arrival['target'], second + '.slot1')
                self.assertEqual(definitions['sample_a.pipette']['device_id'], second)
                self.assertEqual(definitions['sample_a.move_to_finish']['source'], second + '.slot1')
                self.assertEqual(engine.snapshot()['commands'][0]['step_id'], arrival['id'])
                engine.close()
                engine = Engine(self.cell, Path(directory) / 'run.db', simulator)
                self.assertEqual(engine.run_until_complete()['state'], 'succeeded')
                self.assertEqual(engine.workflow()['steps'][0]['target'], second + '.slot1')
            finally:
                engine.close()
                simulator.close()

        for unavailable in ('offline', 'fault'):
            self.cell['devices'][-1]['state'] = unavailable
            fallback = preview_recipe(self.cell, data)
            self.assertGreater(fallback['summary']['duration_s'], report['summary']['duration_s'])
            self.assertEqual({step['device_id'] for step in fallback['workflow']['steps']
                              if step['kind'] == 'process'}, {first})
        data['operations'][0]['device_id'] = second
        with self.assertRaisesRegex(ValueError, '可用设备'):
            preview_recipe(self.cell, data)

    def test_preview_rejects_occupancy_deadlock_but_serial_route_succeeds(self):
        data = recipe()
        report = preview_recipe(self.cell, data)
        self.assertEqual(report['summary']['steps'], 14)
        self.assertEqual(len(report['timeline']), 14)
        self.assertGreater(report['summary']['duration_s'], 0)
        data['execution_mode'] = 'parallel'
        with self.assertRaisesRegex(ValueError, '阻塞'):
            preview_recipe(self.cell, data)

    def test_recipe_program_expands_branches_and_skips_disabled_actions(self):
        data = recipe()
        read, shake, last = data['operations']
        data['operations'] = [
            {'id': 'start_if', 'control': 'if', 'condition': {'field': 'id', 'operator': 'eq', 'value': 'sample_a'}},
            read,
            {'id': 'other_if', 'control': 'elif', 'condition': {'field': 'id', 'operator': 'eq', 'value': 'missing'}},
            {**last, 'id': 'unselected_read'},
            {'id': 'alternate', 'control': 'else'},
            shake,
            {'id': 'end_if', 'control': 'endif'},
            {**last, 'enabled': False},
        ]
        flow = compile_recipe(self.cell, data)
        self.assertEqual([(s['plate_id'], s['capability']) for s in flow['steps'] if s['kind'] == 'process'],
                         [('sample_a', 'fluorescence.measure'), ('sample_b', 'plate.shake')])

    def test_recipe_program_expands_while_and_do_while_with_unique_commands(self):
        data = recipe()
        data['plates'] = data['plates'][:1]
        read = data['operations'][0]
        data['operations'] = [
            {'id': 'start_while', 'control': 'while', 'max_iterations': 4,
             'condition': {'field': 'iteration', 'operator': 'lte', 'value': 2}},
            {'id': 'start_do', 'control': 'dowhile', 'max_iterations': 3,
             'condition': {'field': 'iteration', 'operator': 'lt', 'value': 1}},
            read,
            {'id': 'end_do', 'control': 'enddowhile'},
            {'id': 'end_while', 'control': 'endwhile'},
        ]
        report = preview_recipe(self.cell, data)
        steps = [s['id'] for s in report['workflow']['steps'] if s['kind'] == 'process']
        self.assertEqual(len(steps), 2)
        self.assertEqual(len(set(steps)), 2)
        self.assertEqual(len(report['timeline']), 4)

    def test_recipe_program_rejects_unmatched_markers_and_unbounded_loop(self):
        data = recipe()
        read = data['operations'][0]
        loop = {'id': 'loop', 'control': 'while', 'max_iterations': 2,
                'condition': {'field': 'iteration', 'operator': 'gt', 'value': 0}}
        with self.assertRaisesRegex(ValueError, '缺少.*ENDWHILE'):
            compile_recipe(self.cell, {**data, 'operations': [loop, read]})
        with self.assertRaisesRegex(ValueError, '达到.*上限'):
            compile_recipe(self.cell, {**data, 'operations': [loop, read, {'id': 'end', 'control': 'endwhile'}]})

    def test_invalid_recipe_is_rejected_before_execution(self):
        cases = []
        data = recipe(); data['operations'] = []; cases.append(data)
        data = recipe(); data['operations'][0]['capability'] = 'not.registered'; cases.append(data)
        data = recipe(); data['operations'][0]['device_id'] = 'shaker_1'; cases.append(data)
        data = recipe(); data['operations'][0]['estimated_duration_s'] = float('nan'); cases.append(data)
        data = recipe(); data['operations'][0]['timeout_s'] = 1; cases.append(data)
        data = recipe(); data['operations'][0]['method_id'] = ''; cases.append(data)
        data = recipe(); data['operations'][1]['id'] = data['operations'][0]['id']; cases.append(data)
        data = recipe()
        for plate in data['plates']:
            plate['final_location'] = 'buffer.slot1'
        cases.append(data)
        data = recipe(); data['execution_mode'] = 'arbitrary'; cases.append(data)
        data = recipe(); data['operations'][0]['parameters'] = {'unexpected': 4}; cases.append(data)
        for data in cases:
            with self.subTest(data=data), self.assertRaises(ValueError):
                compile_recipe(self.cell, data)

    def test_catalog_includes_process_capabilities_and_workcell_robot(self):
        catalog = operation_catalog(self.cell)
        capabilities = {op['capability'] for op in catalog}
        self.assertTrue({'plate.peel', 'plate.centrifuge', 'stack.present', 'storage.retrieve'} <= capabilities)
        transport = next(op for op in catalog if op['capability'] == 'plate.transport')
        self.assertEqual(transport['devices'], ['robot_1'])

    def test_explicit_robot_transport_uses_driver_and_avoids_duplicate_move(self):
        data = recipe()
        data['plates'] = data['plates'][:1]
        data['operations'] = [
            {'id': 'load_reader', 'capability': 'plate.transport', 'device_id': 'robot_1',
             'target': 'reader_1.slot1', 'estimated_duration_s': 3, 'timeout_s': 8},
            {**data['operations'][0], 'location': 'reader_1.slot1'},
        ]
        report = preview_recipe(self.cell, data)
        steps = report['workflow']['steps']
        self.assertEqual([step['id'] for step in steps],
                         ['sample_a.load_reader', 'sample_a.read_before', 'sample_a.move_to_finish'])
        self.assertEqual((steps[0]['device_id'], steps[0]['source'], steps[0]['target'], steps[0]['timeout_s']),
                         ('robot_1', 'stack_1.slot1', 'reader_1.slot1', 8))
        self.assertEqual(report['timeline'][0]['ended'] - report['timeline'][0]['started'], 3)

    def test_explicit_robot_transport_validates_required_target_and_source(self):
        data = recipe()
        data['plates'] = data['plates'][:1]
        move = {'id': 'transfer', 'capability': 'plate.transport', 'target': 'reader_1.slot1',
                'estimated_duration_s': 3, 'timeout_s': 8}
        for fields, message in (({'target': ''}, '目标板位'), ({'target': 'invalid'}, '目标板位'),
                                ({'source': 'stack_1.slot2'}, '源板位'),
                                ({'device_id': 'scanner_1'}, '工作站机械臂')):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, message):
                compile_recipe(self.cell, {**data, 'operations': [{**move, **fields}]})

    def test_preview_uses_same_one_second_dispatch_cadence_as_console(self):
        data = recipe(); data['plates'] = data['plates'][:1]; data['operations'] = data['operations'][:1]
        data['operations'][0]['estimated_duration_s'] = 0.5
        report = preview_recipe(self.cell, data)
        # Move 0–2, measure 2–2.5, next dispatch at tick 3, final move 3–5.
        self.assertEqual(report['summary']['duration_s'], 5)
        self.assertEqual(report['timeline'][-1]['started'], 3)


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.cell = json.loads((ROOT/'examples/workcell.json').read_text(encoding='utf-8'))
        self.flow = json.loads((ROOT/'examples/workflow.json').read_text(encoding='utf-8'))

    def test_definition_order_is_irrelevant_and_cross_plate_dependencies_work(self):
        self.flow['steps'][12]['depends_on'] = ['plate_01.store']
        self.flow['steps'].reverse()
        validate(self.cell, self.flow)

    def test_cycle_missing_dependency_and_unordered_same_plate_are_rejected(self):
        for change in ('cycle', 'missing', 'unordered'):
            data = copy.deepcopy(self.flow)
            if change == 'cycle': data['steps'][0]['depends_on'] = ['plate_01.store']
            elif change == 'missing': data['steps'][0]['depends_on'] = ['missing']
            else: data['steps'][3]['depends_on'] = ['plate_01.move_to_scan']
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(self.cell, data)


class RecipeServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.service = PanelService(self.tmp.name, auto_interval=None)
        self.addCleanup(lambda: self.service.close())

    def test_template_revisions_persist_and_running_snapshot_is_immutable(self):
        data = recipe()
        saved = self.service.call('save_recipe', recipe=data, actor='operator', expected_version=0)
        self.assertEqual(saved['recipe']['version'], 1)
        state = self.service.call('create', key='custom', recipe=saved['recipe'], actor='operator')
        data['operations'].pop(1)
        updated = self.service.call('save_recipe', recipe=data, actor='operator', expected_version=1)
        self.assertEqual(updated['recipe']['version'], 2)
        with self.assertRaises(ConflictError):
            self.service.call('save_recipe', recipe=data, actor='operator', expected_version=1)
        self.assertEqual(self.service.call('state')['workflow']['recipe']['version'], 1)
        self.assertEqual(len(self.service.call('state')['workflow']['recipe']['operations']), 3)
        self.service.close()
        self.service = PanelService(self.tmp.name, auto_interval=None)
        stored = [r for r in self.service.call('recipes') if r['recipe']['id'] == 'repeat_measure']
        self.assertEqual([r['recipe']['version'] for r in stored], [1, 2])
        self.assertEqual(self.service.call('state')['run_id'], state['run_id'])
        self.assertEqual(self.service.call('state')['workflow']['recipe']['name'], '重复检测实验')

    def test_new_builtin_template_previews_explicit_robot_actions(self):
        records = self.service.call('recipes')
        self.assertEqual(len(records), 1)
        builtin = records[0]['recipe']
        self.assertEqual(builtin['id'], 'builtin_robot_demo')
        self.assertEqual(builtin, self.service.call('bootstrap')['default_recipe'])
        self.assertEqual((builtin['version'], builtin['execution_mode']), (2, 'parallel'))
        report = self.service.call('preview_recipe', recipe=builtin)
        self.assertTrue(any(row['capability'] == 'plate.transport' for row in builtin['operations']))
        self.assertIn('plate_02.robot_scan', {step['id'] for step in report['workflow']['steps']})

    def test_template_rename_and_deletion_preserve_run_and_version_numbers(self):
        saved = self.service.call('save_recipe', recipe=recipe(), actor='operator', expected_version=0)['recipe']
        self.service.call('create', key='rename-history', recipe=saved, actor='operator')
        args = {'recipe_id': saved['id'], 'actor': 'operator'}
        renamed = self.service.call('rename_recipe', **args, name='检测流程（新名称）', expected_version=1)['recipe']
        self.assertEqual((renamed['version'], renamed['name']), (2, '检测流程（新名称）'))
        with self.assertRaises(ConflictError):
            self.service.call('delete_recipe', **args, version=1, expected_version=1, scope='template')
        self.service.call('delete_recipe', **args, version=2, expected_version=2, scope='version')
        again = self.service.call('save_recipe', recipe=saved, actor='operator', expected_version=1)['recipe']
        self.assertEqual(again['version'], 3)
        self.service.call('delete_recipe', **args, version=1, expected_version=3, scope='template')
        self.service.close()
        self.service = PanelService(self.tmp.name, auto_interval=None)
        self.assertTrue(all(record['builtin'] for record in self.service.call('recipes')))
        self.assertEqual(self.service.call('state')['workflow']['recipe'], saved)
        with self.assertRaises(ConflictError):
            self.service.call('save_recipe', recipe=saved, actor='operator', expected_version=0)

    def test_preview_does_not_change_current_batch_or_history(self):
        before = self.service.call('state')
        report = self.service.call('preview_recipe', recipe=recipe())
        self.assertEqual(report['summary']['steps'], 14)
        self.assertEqual(self.service.call('state'), before)
        self.assertEqual(self.service.call('history'), [])

    def test_custom_fault_target_survives_restart_and_can_continue(self):
        data = recipe(); data['plates'] = data['plates'][:1]
        state = self.service.call('create', key='unknown-custom', recipe=data, actor='operator', scenario='unknown')
        repeated = self.service.call('create', key='unknown-custom', recipe=data, actor='operator', scenario='unknown')
        self.assertEqual(repeated['run_id'], state['run_id'])
        state = self.service.call('tick')
        self.assertEqual(state['state'], 'blocked')
        self.assertEqual(state['commands'][0]['step_id'], 'sample_a.move_to_read_before')
        command_id = state['commands'][0]['id']
        self.service.close()
        self.service = PanelService(self.tmp.name, auto_interval=None)
        state = self.service.call('state')
        self.assertEqual(state['state'], 'blocked')
        self.service.call('resolve', command_id=command_id, decision='not_started', actor='operator',
                          reason='核实尚未取板', evidence={'plate_id': 'sample_a', 'location': 'stack_1.slot1',
                          'device_stopped': True, 'observation': '板仍在堆栈'})
        self.service.call('resume', actor='operator')
        for _ in range(40):
            state = self.service.call('tick')
            if state['state'] == 'succeeded': break
        self.assertEqual(state['state'], 'succeeded')
        self.assertEqual(len(state['commands']), 8)
        self.assertEqual(state['positions']['sample_a'], 'fridge_1.slot1')

    def test_lost_ack_uses_actual_process_without_duplicate_execution(self):
        data = recipe(); data['plates'] = data['plates'][:1]
        self.service.call('create', key='ack-custom', recipe=data, actor='operator', scenario='lost_ack')
        for _ in range(40):
            state = self.service.call('tick')
            if state['state'] == 'succeeded': break
        self.assertEqual(state['state'], 'succeeded')
        reconciled = [e for e in state['events'] if e['kind'] == 'reconciling']
        self.assertEqual(reconciled[0]['subject'], 'sample_a.read_before')
        self.assertEqual(len(state['commands']), 7)

    def test_malformed_or_ambiguous_submissions_do_not_create_batches(self):
        for payload in ({'recipe': None}, {'recipe': recipe(), 'workflow': {}},
                        {'recipe': {'operations': []}}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.service.call('create', key='invalid', actor='operator', **payload)
        self.assertEqual(self.service.call('history'), [])

    def test_http_template_preview_save_and_create(self):
        import threading
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        from lab_orchestrator.api.server import create_server
        server = create_server(self.service, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            root = f'http://127.0.0.1:{server.server_address[1]}'
            with urlopen(root+'/api/v1/bootstrap') as response: bootstrap = json.load(response)
            headers = {'Content-Type': 'application/json', 'X-Control-Token': bootstrap['control_token']}
            def post(path, body):
                with urlopen(Request(root+path, data=json.dumps(body).encode(), headers=headers)) as response:
                    return json.load(response)
            report = post('/api/v1/recipes/preview', {'recipe': recipe()})
            self.assertEqual(report['summary']['steps'], 14)
            saved = post('/api/v1/recipes', {'recipe': recipe(), 'actor': 'operator', 'expected_version': 0})
            self.assertEqual(saved['recipe']['name'], '重复检测实验')
            with urlopen(root+'/api/v1/recipes') as response:
                self.assertEqual(len(json.load(response)), 2)
            with self.assertRaises(HTTPError) as conflict:
                post('/api/v1/recipes', {'recipe': recipe(), 'actor': 'operator', 'expected_version': 0})
            self.assertEqual(conflict.exception.code, 409)
            conflict.exception.close()
            state = post('/api/v1/runs', {'recipe': recipe(), 'key': 'http-custom', 'actor': 'operator'})
            self.assertEqual(len(state['workflow']['steps']), 14)
            with self.assertRaises(HTTPError) as invalid:
                post('/api/v1/recipes/preview', {'recipe': [], 'unexpected': True})
            self.assertEqual(invalid.exception.code, 422)
            invalid.exception.close()
        finally:
            server.shutdown(); server.server_close(); thread.join(5)


if __name__ == '__main__':
    unittest.main()
