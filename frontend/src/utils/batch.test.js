import assert from 'node:assert/strict';
import test from 'node:test';
import { batchRecipe, resizePlates } from './batch.js';

const cell = {
    devices: [{ id: 'in', kind: 'stack' }, { id: 'out', kind: 'fridge' }],
    transport: { reachable_locations: ['a', 'b', 'c'] },
    locations: ['x', 'a', 'b', 'c'].map(id => ({
        id, device_id: id === 'c' ? 'out' : 'in', plate_types: ['T'], plate_capacity: id === 'a' ? 1 : null
    }))
};
const first = { id: 'plate_002', barcode: 'SIM003', type: 'T', initial_location: 'a', final_location: 'c' };
const source = { id: 'example', version: 2, plates: [first], execution_mode: 'serial', operations: [{ id: 's' }] };

test('next batch changes neither the running snapshot nor the template', () => {
    const current = batchRecipe(source, cell, 2, 'parallel');
    const next = batchRecipe(source, cell, 8, current.execution_mode);
    next.plates[0].barcode = 'changed';
    next.operations[0].id = 'other';
    assert.equal(source.plates.length, 1);
    assert.equal(source.execution_mode, 'serial');
    assert.equal(current.plates.length, 2);
    assert.equal(next.plates.length, 8);
    assert.equal(next.execution_mode, 'parallel');
    assert.equal(current.plates[0].barcode, 'SIM003');
    assert.equal(source.operations[0].id, 's');
    assert.deepEqual(resizePlates(current.plates, 1, cell), [first]);
});

test('allocation skips duplicate ids, barcodes, full and unreachable locations', () => {
    const plates = resizePlates([first], 3, cell);
    assert.deepEqual(plates[1], { ...first, id: 'plate_004', barcode: 'SIM004', initial_location: 'b' });
    assert.equal(plates[2].initial_location, 'b');
    assert.deepEqual(resizePlates([], 1, cell)[0], { ...first, id: 'plate_001', barcode: 'SIM001' });
});

test('invalid counts cannot clear or overflow the current list', () => {
    for (const n of [0, -1, 1.5, NaN, 100000000]) assert.throws(() => resizePlates([first], n, cell));
    assert.deepEqual(source.plates, [first]);
});
