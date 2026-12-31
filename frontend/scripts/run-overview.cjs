// Run after npm run build. All HTTP and WebSocket requests stay inside this test.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const cell = require('../../backend/lab_orchestrator/config/workcell.json');
for (const slot of cell.locations) {
    if (['stack_1', 'fridge_1'].includes(slot.device_id)) slot.plate_capacity = null;
}
const plate = { id: 'plate_001', barcode: 'SIM001', type: 'SIM_96', initial_location: 'stack_1.slot1', final_location: 'fridge_1.slot1' };
const template = { id: 'test', name: '新测试_V1.0', version: 2, plates: [plate], execution_mode: 'serial',
    operations: [{ id: 'step_001', capability: 'test', name: '测试步骤' }] };
const records = [{ recipe: template }];
const state = { run_id: null, state: 'empty', sim_time: 0, workflow: null, devices: cell.devices, locations: cell.locations,
    locks: [], alarms: [], events: [], recoveries: [], commands: [], schedule: [], positions: {}, certainty: {},
    steps: [], version: 0, group_limit: 3, batch_group: [] };
const submitted = [];
let previews = 0;
let previewGate;
const headers = ['步骤', '开始时间', '完成时间', '位置', '样品板', '设备', '动作', '状态', '预计时间', '等待原因'];
function makeSteps(plates) {
    return plates.map((p, i) => ({ id: p.id + '.step_001', plate_id: p.id, device_id: cell.devices[i % 2].id,
        estimated_duration_s: 10, ...(i % 2 ? { kind: 'process', capability: 'test', location: 'slot2' }
            : { kind: 'transport', source: 'slot1', target: 'slot2' }) }));
}
const errors = [];
const initial = { workcell: cell, operation_catalog: [{ capability: 'test', label: '测试步骤', devices: [] }], default_recipe: template,
    draft: { draft: template, baseVersion: 2, dirty: false }, server_instance: 'local' };

async function routeRequest(route) {
    const req = route.request();
    const url = new URL(req.url()).pathname;
    const body = req.postDataJSON();
    const json = data => route.fulfill({ json: data });
    if (url === '/config.json') return json({ apiBase: 'http://labflow.test' });
    if (url === '/api/v1/bootstrap') return json(initial);
    if (url === '/api/v1/recipes/catalog') return json({ records, errors: [] });
    if (url === '/api/v1/recipes/draft') return json({ saved: true });
    if (url === '/api/v1/recipes/reserve-id') return json({ id: 'new_template' });
    if (url === '/api/v1/recipes') {
        const record = { recipe: { ...body.recipe, version: body.expected_version + 1 } };
        records.push(record);
        return json(record);
    }
    if (url === '/api/v1/recipes/preview') {
        previews++;
        if (previewGate) await previewGate;
        const { plates } = body.recipe;
        const steps = makeSteps(plates);
        return json({ summary: { plates: plates.length, steps: steps.length, duration_s: 10 * plates.length },
            workflow: { plates, steps }, timeline: steps.map((step, i) => ({ step_id: step.id, plate_id: step.plate_id,
                device_id: step.device_id, started: 10 * i, ended: 10 * i + 10 })) });
    }
    if (url === '/api/v1/runs/reserve-key') return json({ key: 'key_' + submitted.length });
    if (url === '/api/v1/runs') {
        submitted.push(body);
        const recipe = body.recipe;
        const steps = makeSteps(recipe.plates);
        state.workflow = { name: recipe.name, plates: recipe.plates, recipe, steps };
        state.schedule = steps.map((step, i) => ({ id: step.id, status: i ? 'waiting' : 'succeeded',
            reason: i ? 'dependencies' : null, waiting_for: i ? [steps[0].id] : [],
            planned_start_s: i * 10, planned_end_s: i * 10 + 10 }));
        state.commands = [{ id: 'cmd1', step_id: steps[0].id, started: 0, ended: 10, state: 'succeeded', attempt: 1 }];
        state.sim_time = 10;
        state.events = ['command_intent', 'step_succeeded'].map((kind, i) => ({
            seq: i + 1, kind, subject: steps[0].id, utc: '2026-12-30T03:05:1' + i + '.000Z', sim_time: i * 10
        }));
        state.run_id = 'run_' + submitted.length;
        state.steps = recipe.plates.map((_, i) => ({ state: i ? 'pending' : 'succeeded' }));
        state.state = 'running';
    }
    if (url.endsWith('/pause')) state.state = 'paused';
    if (url.endsWith('/resume')) state.state = 'running';
    if (url.endsWith('/terminate')) state.state = 'cancelled';
    if (url === '/api/v1/state' || url.startsWith('/api/v1/runs')) {
        if (state.run_id) state.batch_group = [{ run_id: state.run_id, name: state.workflow.name, state: state.state }];
        return json(state);
    }
    const file = path.join(__dirname, '..', 'dist', url === '/' ? 'index.html' : url);
    if (fs.existsSync(file)) return route.fulfill({ path: file });
    return route.abort();
}

(async () => {
    const browser = await chromium.launch({ channel: 'chrome', headless: true });
    try {
        const page = await browser.newPage({ viewport: { width: 1400, height: 860 } });
        page.setDefaultTimeout(5000);
        page.on('pageerror', e => { errors.push(e.message); console.error(e); });
        await page.route('**/*', routeRequest);
        await page.routeWebSocket('**/*', socket => socket.close());
        await page.goto('http://labflow.test/');
        const click = selector => page.locator(selector).click();
        const capture = async name => {
            if (process.env.LABFLOW_SCREENSHOTS) await page.screenshot({
                path: path.join(process.env.LABFLOW_SCREENSHOTS, name + '.png'), animations: 'disabled', fullPage: true
            });
            for (const width of [375, 768, 1150]) {
                await page.setViewportSize({ width, height: 850 });
                assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, name + ' layout at ' + width);
            }
            await page.setViewportSize({ width: 1400, height: 860 });
        };
        await page.waitForSelector('#new-run');
        assert.equal(await page.locator('.timeline-toolbar #preview-run').count(), 1);
        await page.waitForTimeout(600);
        assert.equal(previews, 0, 'opening the overview must not trigger a preview');
        await capture('setup');
        await click('[data-view="composer"]');
        assert.equal(await page.locator('#view-composer .flow-plate-settings, #run-recipe').count(), 0);
        await capture('composer');
        await page.fill('#recipe-name', '测试新版本');
        assert.ok(await page.isDisabled('#configure-batch'));
        await click('#save-recipe');
        await click('#configure-batch');
        assert.equal(await page.inputValue('#run-template'), 'test@3');
        await page.selectOption('#run-mode', 'parallel');
        await click('[aria-label^="增加样本板"]');
        assert.equal(await page.inputValue('#plate-count'), '2');
        await click('.flow-plate-settings summary');
        const list = await page.locator('.plate-index').boundingBox();
        const editor = await page.locator('.flow-plate-editor').boundingBox();
        assert.ok(editor.x >= list.x + list.width);
        await page.fill('[data-plate-field="barcode"]', 'custom');
        await page.waitForTimeout(600);
        assert.equal(previews, 0, 'editing batch settings must not trigger a preview');
        await capture('plates');
        await click('.flow-plate-settings summary');
        await click('#preview-run');
        await page.waitForSelector('.batch-preview .execution-bar');
        assert.equal(await page.locator('.batch-preview .execution-plate').count(), 2);
        assert.equal(await page.locator('.batch-preview .execution-tick').count(), 6);
        await click('.batch-preview .execution-plate >> nth=0');
        assert.equal(await page.locator('.batch-preview .execution-device-row').count(), 1);
        await click('.batch-preview .execution-bar >> nth=0');
        await click('.batch-preview dialog button');
        assert.equal(await page.locator('.batch-preview details, #preview-rows').count(), 0);
        await click('#overview-tab-simulation');
        assert.ok(await page.isHidden('#view-preview'));
        const previewRows = page.locator('#preview-rows tr');
        await previewRows.first().waitFor();
        assert.deepEqual(await page.locator('#view-simulation th').allTextContents(), headers);
        const cells = await previewRows.first().locator('td').allTextContents();
        assert.deepEqual(cells.slice(1, 5), ['—', '—', 'slot1 → slot2', 'plate_001']);
        assert.deepEqual(cells.slice(6, 9), ['转运', '预计执行', '0–10 秒']);
        assert.equal(await previewRows.nth(1).locator('td').nth(6).innerText(), '测试步骤');
        await page.keyboard.press('ArrowLeft');
        assert.ok(await page.isVisible('#view-preview'));
        assert.equal(await page.locator('.batch-preview .execution-device-row').count(), 1);
        await capture('manual-preview');
        await page.selectOption('#run-mode', 'serial');
        assert.equal(await page.locator('.batch-preview .execution-gantt').count(), 0);
        await page.selectOption('#run-mode', 'parallel');
        await page.waitForTimeout(600);
        assert.equal(previews, 1);
        let release;
        previewGate = new Promise(resolve => { release = resolve; });
        await click('#preview-run');
        assert.ok(await page.isDisabled('#preview-run'));
        await page.selectOption('#run-mode', 'serial');
        release();
        await page.waitForSelector('#preview-run:enabled');
        previewGate = null;
        assert.equal(previews, 2);
        assert.equal(await page.locator('.batch-preview .execution-gantt').count(), 0, 'discard late results');
        await page.selectOption('#run-mode', 'parallel');
        await click('#new-run');
        await page.waitForSelector('#pause');
        await click('#overview-tab-schedule');
        assert.deepEqual(await page.locator('#view-schedule th').allTextContents(), headers);
        const live = await page.locator('#schedule-rows tr').first().locator('td').allTextContents();
        assert.ok(live[1].includes('2026') && live[2].includes('2026'));
        assert.deepEqual(live.slice(3, 7), cells.slice(3, 7));
        assert.deepEqual(live.slice(7, 9), ['已完成', '0–10 秒']);
        assert.match(await page.locator('#schedule-rows tr').nth(1).innerText(), /等待前置步骤/);
        await capture('schedule');
        await click('#overview-tab-gantt');
        assert.equal(submitted[0].recipe.plates[0].barcode, 'custom');
        assert.equal(submitted[0].recipe.plates.length, 2);
        assert.equal(submitted[0].recipe.execution_mode, 'parallel');
        await page.fill('#next-count', '8');
        await click('#pause');
        await page.waitForSelector('#resume');
        await capture('paused');
        await click('[data-view="composer"]');
        await click('.composer-status button');
        await click('#resume');
        await page.waitForSelector('#pause');
        await page.getByText('＋ 加入并行批次', { exact: true }).click();
        assert.ok(await page.isVisible('#pause'));
        await page.getByText('取消加入', { exact: true }).click();
        await click('#cancel');
        assert.equal(state.state, 'running');
        await click('#confirm-stop');
        await page.waitForSelector('#plate-count');
        assert.ok(await page.isVisible('.run-summary'));
        assert.ok(await page.isVisible('#view-gantt'));
        assert.equal(await page.inputValue('#plate-count'), '8');
        assert.equal(await page.inputValue('#run-mode'), 'parallel');
        assert.equal(await page.inputValue('[data-plate-field="barcode"]'), 'SIM001');
        assert.equal(submitted.length, 1);
        await click('#new-run');
        await page.waitForSelector('#pause');
        assert.equal(submitted[1].recipe.plates.length, 8);
        assert.equal(previews, 2, 'starting and repeating batches do not request a UI preview');
        assert.ok(submitted[1].recipe.plates.every(p => p.initial_location && p.final_location));
        state.state = 'succeeded';
        state.steps.forEach(step => { step.state = 'succeeded'; });
        state.commands = state.schedule.map((entry, i) => {
            entry.status = 'succeeded';
            entry.reason = null;
            entry.waiting_for = [];
            return { id: 'cmd' + i, step_id: entry.id, started: entry.planned_start_s,
                ended: entry.planned_end_s, state: 'succeeded', attempt: 1 };
        });
        state.sim_time = state.commands.at(-1).ended;
        await page.waitForSelector('#plate-count');
        assert.equal(await page.locator('#pause, #resume, #cancel').count(), 0);
        assert.equal(await page.locator('#next-count').count(), 0);
        assert.equal(await page.locator('.run-summary + .run-setup + .timeline-panel').count(), 1);
        assert.equal(await page.locator('#view-gantt .execution-plate').count(), 8);
        await page.fill('#plate-count', '2');
        await page.locator('#plate-count').blur();
        assert.equal(previews, 2);
        await capture('combined-overview');
        await click('#preview-run');
        await page.waitForSelector('.batch-preview .execution-plate');
        assert.equal(await page.locator('.batch-preview .execution-plate').count(), 2);
        assert.equal(await page.locator('#timeline').count(), 1);
        await capture('combined-preview');
        assert.deepEqual(await page.locator('.timeline-toolbar [role="tab"]').allTextContents(),
            ['执行甘特图', '调度状态', '排程预览', '仿真步骤']);
        await click('#overview-tab-simulation');
        assert.equal(await previewRows.count(), 2);
        assert.equal(await page.locator('#timeline:visible').count(), 0);
        await capture('simulation-steps');
        await click('#overview-tab-gantt');
        assert.equal(await page.locator('#view-gantt .execution-plate').count(), 8);
        await click('#overview-tab-preview');
        assert.equal(previews, 3);
        await click('[aria-label^="增加样本板"]');
        assert.ok(await page.isVisible('#view-gantt'));
        assert.equal(await page.locator('#overview-tab-preview').count(), 0);
        assert.equal(await page.locator('#overview-tab-simulation, #preview-rows').count(), 0);
        assert.equal(previews, 3);
        state.state = 'empty';
        state.run_id = null;
        state.batch_group = [];
        state.workflow = null;
        state.steps = [];
        state.schedule = [];
        state.events = [];
        state.commands = [];
        records.length = 0;
        initial.draft = null;
        initial.default_recipe = { ...template, id: '', operations: [], plates: [] };
        initial.operation_catalog = [{ capability: 'test', label: '测试步骤', devices: [], estimated_duration_s: 1, timeout_s: 5 }];
        await page.reload();
        await page.getByText('去流程编排 →', { exact: true }).click();
        await page.locator('[data-add-capability="test"]').dblclick();
        await click('#save-recipe');
        await click('#configure-batch');
        assert.equal(await page.inputValue('#plate-count'), '1');
        assert.equal(await page.inputValue('[data-plate-field="id"]'), 'plate_001');
        assert.deepEqual(errors, []);
        console.log('Run overview and composer checks passed.');
    } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
