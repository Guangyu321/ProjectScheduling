import assert from 'node:assert/strict';
import test from 'node:test';
import { ref } from 'vue';
import { useWorkflow } from './useWorkflow.js';

function editor(ids = []) {
    const draft = ref({ operations: ids.map(id => ({ id, capability: 'identity.scan' })) });
    const props = { bootstrap: { operation_catalog: [{ capability: 'identity.scan' }] } };
    const workflow = useWorkflow(props, { draft, changed() {} }, ref(false));
    return { draft, workflow, ids: () => draft.value.operations.map(row => row.id) };
}

test('device and control nodes share a sequence scoped to the current recipe', () => {
    const { draft, workflow, ids } = editor();
    workflow.addOperation('identity.scan');
    workflow.addOperation('if', 0);
    workflow.addOperation('endif');
    assert.deepEqual(ids(), ['step_002', 'step_001', 'step_003']);
    draft.value = { operations: [] };
    workflow.addOperation('identity.scan');
    assert.deepEqual(ids(), ['step_001']);
});

test('use the largest existing number and preserve imported and legacy IDs', () => {
    const existing = ['step_003', 'step_123456789012', 'step_001', 'step_4caf91de028c', 'scan'];
    const { workflow, ids } = editor(existing);
    workflow.addOperation('identity.scan');
    assert.deepEqual(ids(), [...existing, 'step_004']);
});

test('numbers can grow past three digits', () => {
    const { workflow, ids } = editor(['step_999']);
    workflow.addOperation('identity.scan');
    workflow.addOperation('identity.scan');
    assert.deepEqual(ids(), ['step_999', 'step_1000', 'step_1001']);
});

test('copies share the original sequence, independent from new steps', () => {
    const { workflow, ids } = editor(['step_003']);
    workflow.editOperation(0, 'duplicate');
    workflow.editOperation(1, 'duplicate');
    workflow.addOperation('identity.scan');
    assert.deepEqual(ids(), ['step_003', 'step_003_copy_001', 'step_003_copy_002', 'step_004']);
});

test('copying a legacy ID preserves its prefix and skips existing numbers', () => {
    const id = 'step_a3f82b19c604';
    const { workflow, ids } = editor([id, id + '_copy_002']);
    workflow.editOperation(0, 'duplicate');
    assert.deepEqual(ids(), [id, id + '_copy_003', id + '_copy_002']);
});

test('long imported IDs produce distinct copies within the 80 character limit', () => {
    const id = 'a'.repeat(80);
    const { workflow, ids } = editor([id, id.slice(0, 71) + '_copy_001']);
    workflow.editOperation(0, 'duplicate');
    assert.equal(ids()[1], id.slice(0, 71) + '_copy_002');
});
