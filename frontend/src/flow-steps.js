export const startId = '@start';
export const endId = '@end';
export const paletteDragType = 'application/x-labflow-item';
export const rowDragType = 'application/x-labflow-step';
export const openingControls = new Set(['if', 'while', 'dowhile']);
export const closingControls = new Set(['endif', 'endwhile', 'enddowhile']);
export const branchControls = new Set(['elif', 'else']);
export const loopControls = new Set(['while', 'dowhile']);
export const conditionControls = new Set(['if', 'elif', ...loopControls]);
export const controls = [
    { id: 'if', label: 'IF', letter: 'IF' },
    { id: 'elif', label: 'ELIF', letter: 'EI' },
    { id: 'else', label: 'ELSE', letter: 'EL' },
    { id: 'endif', label: 'ENDIF', letter: '↲' },
    { id: 'while', label: 'WHILE', letter: 'W' },
    { id: 'endwhile', label: 'ENDWHILE', letter: '↲' },
    { id: 'dowhile', label: 'DO WHILE', letter: 'D' },
    { id: 'enddowhile', label: 'ENDDOWHILE', letter: '↲' }
];
export const controlLabel = kind => controls.find(item => item.id === kind)?.label ?? kind;
export const conditionFields = [
    ['id', '样品板标识'], ['barcode', '样品板条码'], ['type', '样品板类型'],
    ['initial_location', '初始板位'], ['final_location', '最终板位'], ['iteration', '当前循环轮次']
];
export const comparisons = [['eq', '等于'], ['ne', '不等于'], ['lt', '小于'], ['lte', '小于等于'], ['gt', '大于'], ['gte', '大于等于']];

const appearances = {
    'plate.transport': ['R', 'transport'],
    'identity.scan': ['S', 'scan'], 'liquid.transfer': ['P', 'transfer'],
    'plate.seal': ['F', 'seal'], 'plate.peel': ['D', 'seal'], 'plate.shake': ['V', 'shake'],
    'plate.centrifuge': ['C', 'centrifuge'], 'fluorescence.measure': ['M', 'measure'],
    'storage.store': ['I', 'storage'], 'storage.retrieve': ['O', 'storage'], 'stack.present': ['B', 'stack']
};
export const appearance = capability => appearances[capability] ?? ['·', 'stack'];

export function createControl(id, control) {
    const row = { id, control };
    if (conditionControls.has(control)) {
        row.condition = loopControls.has(control)
            ? { field: 'iteration', operator: control === 'while' ? 'lte' : 'lt', value: 1 }
            : { field: 'id', operator: 'ne', value: '' };
    }
    if (loopControls.has(control)) row.max_iterations = 10;
    return row;
}
