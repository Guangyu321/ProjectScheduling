import { copy } from './recipe.js';

export function reachableLocations(cell) {
    return cell.locations.filter(location => cell.transport.reachable_locations.includes(location.id));
}

export function capacity(location) {
    return location.plate_capacity === null ? Infinity : (location.plate_capacity ?? 1);
}

// Only the batch copy receives operator edits. Saved recipes keep their validation defaults.
export function batchRecipe(source, cell, count, mode) {
    const recipe = copy(source);
    recipe.plates = resizePlates(recipe.plates, count ?? (recipe.plates.length || 1), cell);
    recipe.execution_mode = mode ?? recipe.execution_mode;
    return recipe;
}

export function resizePlates(plates, count, cell) {
    if (!Number.isSafeInteger(count) || count < 1) throw new Error('板数须为正整数。');
    const locations = reachableLocations(cell);
    const kinds = new Map(cell.devices.map(device => [device.id, device.kind]));
    const next = plates.slice(0, count);
    const ids = new Set(next.map(item => item.id));
    const barcodes = new Set(next.map(item => item.barcode));
    const type = plates[0]?.type || locations[0]?.plate_types[0] || '';
    const pool = locations.filter(location => location.plate_types.includes(type));
    const encoder = new TextEncoder();
    let size = encoder.encode(JSON.stringify(next)).length;
    let number = next.length + 1;

    const allocate = (field, kind) => {
        const occupied = new Map();
        for (const item of next) occupied.set(item[field], (occupied.get(item[field]) ?? 0) + 1);
        const allowed = pool.filter(location => kinds.get(location.device_id) === kind);
        const preferred = allowed.find(location => location.id === plates[0]?.[field]);
        const ordered = preferred ? [preferred, ...allowed.filter(location => location !== preferred)] : allowed;
        return () => {
            const slot = (ordered.length ? ordered : pool).find(location => (occupied.get(location.id) ?? 0) < capacity(location));
            if (!slot) return '';
            occupied.set(slot.id, (occupied.get(slot.id) ?? 0) + 1);
            return slot.id;
        };
    };
    const start = allocate('initial_location', 'stack');
    const finish = allocate('final_location', 'fridge');
    while (next.length < count) {
        let id, barcode;
        do {
            const suffix = String(number++).padStart(3, '0');
            id = 'plate_' + suffix;
            barcode = 'SIM' + suffix;
        } while (ids.has(id) || barcodes.has(barcode));
        ids.add(id);
        barcodes.add(barcode);
        const entry = { id, barcode, type, initial_location: start(), final_location: finish() };
        size += encoder.encode(JSON.stringify(entry)).length + 1;
        if (size >= 1024 * 1024) {
            throw new Error('样本板清单超过接口的 1 MiB 限制。');
        }
        next.push(entry);
    }
    return next;
}
