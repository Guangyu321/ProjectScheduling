<script setup>
import { computed, nextTick, ref, watch } from 'vue';
import RunViews from './views/RunViews.vue';
import DeviceManagement from './views/DeviceManagement.vue';
import DeviceDebug from './views/DeviceDebug.vue';
import WorkflowComposer from './views/WorkflowComposer.vue';
import FlowNoticePanel from './components/FlowNoticePanel.vue';
import RecoveryView from './views/RecoveryView.vue';
import RunDialogs from './components/RunDialogs.vue';
import { downloadJson, stateLabel } from './utils/labels.js';
import { controlPath, fetchReceipt } from './api/batches.js';
import { availabilityPath } from './api/devices.js';
import { useStation } from './composables/useStation.js';

const navigation = [
    ['overview', '运行总览'], ['composer', '流程编排'],
    ['devices', '设备模块'], ['recovery', '报警中心'], ['logs', '运行日志']
];
const pageHeadings = { composer: '流程设计', devices: '设备模块', 'device-debug': '单设备调试' };
const hints = {
    empty: '选择流程模板，或先到流程编排组合实验步骤。',
    running: '依赖满足且资源可用时，自动派发下一步。',
    pausing: '正在等待在途动作完成。',
    paused: '已停止新派发，可核对状态后继续运行。',
    blocked: '请查看调度状态和报警记录，核对阻塞原因。',
    cancelling: '未开始步骤已取消，正在核实在途动作。',
    cancelled: '已执行的步骤和板位记录保留。',
    partial: '可执行步骤已结束，处理过的故障步骤可在调度状态中查看。',
    succeeded: '全部步骤已完成，样品板已到达流程配置的最终位置。'
};
const view = ref('overview');
const debugId = ref(null);
let debugTrigger;
const pageHeading = computed(() => pageHeadings[view.value]);
const pageName = ref(null);
const inComposer = computed(() => view.value === 'composer');
const operator = ref('本地操作员');
const dialogs = ref(null);
const recovery = ref(null);
const composer = ref(null);
const composerReady = ref(false);
const openingRun = ref(false);
const { bootstrap, state, notice, connection, transport, busy, ended, canCreate, admissionMode, notify, act, refreshDevices } = useStation();
const debugDevice = computed(() => state.value?.devices.find(device => device.id === debugId.value));
const notices = ref([]);
let nextNoticeId = 0;
const runState = computed(() => state.value?.state ?? 'empty');
const completed = computed(() => state.value?.steps.filter(step => step.state === 'succeeded').length ?? 0);
const stepCount = computed(() => state.value?.steps.length ?? 0);
const alarmCount = computed(() => state.value?.alarms.filter(alarm => alarm.state !== 'resolved').length ?? 0);
const locks = computed(() => state.value?.locks.length ?? 0);
const canControl = computed(() => state.value && !busy.value && connection.value !== '连接中断' && !ended.value && !state.value.snapshot_stale);
const blockedCommands = computed(() => {
    const openCases = new Set(state.value?.recoveries.filter(item => item.state === 'open').map(item => item.command_id));
    return state.value?.commands.filter(command => openCases.has(command.id)) ?? [];
});
const ending = computed(() => state.value?.control_intent === 'cancel');
const runHint = computed(() => {
    if (blockedCommands.value.length) {
        return ending.value ? '可直接结束当前流程。' : '流程已暂停派发，请选择如何处理故障步骤。';
    }
    return hints[runState.value];
});

function addNotice(text, error = false, requestId) {
    notices.value.unshift({ id: ++nextNoticeId, text, error, requestId });
}

watch(notice, message => {
    if (message) addNotice(message.text, message.error, message.requestId);
}, { flush: 'sync' });

async function checkRequest(message) {
    if (message.checking) return;
    message.checking = true;
    try {
        const receipt = await fetchReceipt(message.requestId);
        const labels = {
            queued: '排队中', preparing: '校验中', running: '执行中，请勿重复提交',
            succeeded: '执行成功', failed: '执行失败，请核对工作站状态',
            cancelled: '已取消，未执行', rejected: '队列已满，未执行'
        };
        message.result = (labels[receipt.status] ?? receipt.status) + '，排队 ' + receipt.queue_ms + ' 毫秒';
    } catch (error) {
        message.result = error.status === 404 ? '记录已过期或服务已重启，请核对工作站状态' : error.message;
    } finally {
        message.checking = false;
    }
}

function actor() {
    const value = operator.value.trim();
    if (!value) throw new Error('请填写操作人');
    return value;
}

async function openDeviceDebug(id, trigger) {
    debugId.value = id;
    debugTrigger = trigger;
    view.value = 'device-debug';
    await nextTick();
    pageName.value?.focus();
}

async function closeDeviceDebug() {
    view.value = 'devices';
    await nextTick();
    if (debugTrigger?.isConnected) debugTrigger.focus();
    else pageName.value?.focus();
}

async function openRun(preferred) {
    if (openingRun.value) return;
    if (!canCreate.value || !composerReady.value) {
        notify('当前工作站暂不能创建新批次。', true);
        return;
    }
    openingRun.value = true;
    const currentView = view.value;
    try {
        const catalog = await composer.value.runOptions(preferred);
        if (canCreate.value && view.value === currentView) dialogs.value.openNew(catalog, preferred, admissionMode.value === 'parallel');
    } catch (error) {
        notify('无法加载实验流程：' + error.message, true);
    } finally {
        openingRun.value = false;
    }
}

function selectBatch(event) {
    const id = event.target.value;
    event.target.value = state.value.run_id;
    try {
        act(controlPath(id, 'select'), { actor: actor() });
    } catch (error) { notify(error.message, true); }
}

function control(action) {
    try {
        act(controlPath(state.value.run_id, action), {
            actor: actor(), expected_version: state.value.version
        });
    } catch (error) { notify(error.message, true, error.requestId); }
}

function endRun() {
    try {
        act(controlPath(state.value.run_id, 'terminate'), { actor: actor() });
    } catch (error) { notify(error.message, true, error.requestId); }
}

function setDeviceAvailability(id, enabled) {
    try {
        act(availabilityPath(id), { enabled, actor: actor() });
    } catch (error) { notify(error.message, true, error.requestId); }
}
</script>

<template>
    <aside class="sidebar">
        <div class="brand"><span class="brand-icon">L</span><div>LabFlow<small>实验室运行台</small></div></div>
        <p class="nav-label">工作站</p>
        <nav aria-label="主导航">
            <button v-for="[id, label] in navigation" :key="id" :data-view="id"
                class="nav" :class="{ active: view === id || (id === 'devices' && view === 'device-debug') }"
                :aria-current="view === id || (id === 'devices' && view === 'device-debug') ? 'page' : undefined"
                @click="view = id">{{ label }}<span v-if="id === 'recovery'" id="nav-alarm">{{ alarmCount }}</span></button>
        </nav>
        <div class="sidebar-foot sidebar-operator">
            <label for="actor">操作人</label><input id="actor" v-model="operator" maxlength="100" required>
        </div>
    </aside>
    <main>
        <header :class="{ 'flow-page-header': pageHeading }">
            <h1 v-if="pageHeading" id="page-name" ref="pageName" tabindex="-1">{{ pageHeading }}</h1>
            <div v-else class="breadcrumb">工作站 / <span id="page-name">{{ navigation.find(([id]) => id === view)[1] }}</span></div>
            <div class="operator station-status">
                <span><span class="dot" aria-hidden="true"></span>本地模拟工作站</span>
                <span id="connection" class="connection" :data-transport="transport"
                    :title="transport === 'websocket' ? 'WebSocket 实时推送' : 'HTTP 同步与自动重连'">{{ connection }}</span>
            </div>
        </header>
        <FlowNoticePanel :messages="notices" @check="checkRequest"
            @remove="id => notices = notices.filter(message => message.id !== id)"
            @clear="notices = []" />
        <div v-show="view === 'overview'" class="page-title">
            <h1>工作站排程与执行</h1>
            <button id="new-run" class="primary" :disabled="!canCreate || !composerReady || openingRun" @click="openRun()">{{ admissionMode === 'parallel' ? '＋ 加入并行批次' : '＋ 新建模拟批次' }}</button>
        </div>
        <label v-if="['overview', 'recovery'].includes(view) && state?.batch_group?.length > 1" class="batch-picker">
            当前控制批次（工作站共享）
            <select id="batch-picker" :value="state.run_id" :disabled="busy || state.snapshot_stale" @change="selectBatch">
                <option v-for="batch in state.batch_group" :key="batch.run_id" :value="batch.run_id">
                    {{ batch.name }} · {{ batch.run_id.slice(0, 8) }} · {{ stateLabel(batch.state) }} · {{ batch.sim_time }} 秒
                </option>
            </select>
        </label>
        <p v-if="state?.snapshot_stale" role="alert" class="notice error">{{ state.service_error }}</p>
        <section v-show="view === 'overview'" class="stats">
            <article><span>批次状态</span><strong id="stat-state">{{ stateLabel(runState) }}</strong>
                <small id="stat-run">{{ state?.run_id ? (state.workflow.name || state.workflow.definition_id) + ' · ' + state.run_id.slice(0, 8) : '等待创建批次' }}</small>
            </article>
            <article><span>完成步骤</span><strong id="stat-progress">{{ completed }} <em>/ {{ stepCount }}</em></strong>
                <div class="progress"><i id="progress-bar" :style="{ width: (stepCount ? completed / stepCount * 100 : 0) + '%' }"></i></div>
            </article>
            <article><span>虚拟运行时间</span><strong id="stat-time">{{ state?.sim_time ?? 0 }} <em>秒</em></strong><small>软件模拟，不代表设备性能</small></article>
            <article><span>待处理报警</span><strong id="stat-alarms">{{ alarmCount }}</strong>
                <small id="stat-locks">{{ locks ? locks + ' 个资源正在保留' : '当前无资源占用' }}</small>
            </article>
        </section>

        <RunViews :view="view" :state="state">
            <template #device-management>
                <DeviceManagement :state="state" :busy="busy" :connected="connection === '已连接'"
                    :catalog="bootstrap?.device_catalog || []" :profiles="bootstrap?.device_profiles || []" :actor="actor" :act="act" :notify="notify"
                    :fixed-device="bootstrap?.workcell.transport.robot_id"
                    @refresh="refreshDevices" @set-availability="setDeviceAvailability" @open-debug="openDeviceDebug" />
            </template>
            <template #controls>
                <div class="card run-card">
                    <div><h2>运行控制 <span id="run-badge" class="badge" :class="{ warn: runState === 'blocked' }">{{ stateLabel(runState) }}</span></h2>
                        <p id="run-hint" class="muted">{{ runHint }}</p></div>
                    <div class="actions">
                        <template v-if="blockedCommands.length">
                            <button id="retry" class="primary" :disabled="!canControl || ending" @click="recovery.open(blockedCommands, 'retry')">重试当前步骤</button>
                            <button id="continue-step" :disabled="!canControl || ending" @click="recovery.open(blockedCommands, 'continue')">继续下一步</button>
                            <button id="skip" :disabled="!canControl || ending" @click="recovery.open(blockedCommands, 'skip')">跳过当前步骤</button>
                            <button id="abandon" :disabled="!canControl || ending" @click="recovery.open(blockedCommands, 'abandon')">放弃当前步骤</button>
                        </template>
                        <template v-else>
                            <button id="pause" :disabled="!canControl || runState !== 'running'" @click="control('pause')">暂停</button>
                            <button id="resume" :disabled="!canControl || !['paused', 'pausing'].includes(runState) || ending" @click="control('resume')">继续运行</button>
                        </template>
                        <button id="cancel" class="danger" :disabled="!canControl" @click="endRun">结束当前流程</button>
                        <button id="recheck" :disabled="!canControl" @click="control('recover')">重新核实</button>
                        <button id="export" :disabled="!state?.run_id || busy" @click="downloadJson(state, 'batch-' + state.run_id + '.json')">导出记录</button>
                    </div>
                </div>
            </template>
        </RunViews>
        <DeviceDebug v-if="view === 'device-debug'" :key="debugId" :device="debugDevice"
            :connected="connection !== '连接中断'" @back="closeDeviceDebug" />
        <WorkflowComposer ref="composer" v-show="inComposer" :active="inComposer"
            :bootstrap="bootstrap" :devices="state?.devices" :actor="actor" :notify="addNotice"
            @ready="composerReady = $event" @open-run="openRun" />
        <RecoveryView ref="recovery" :active="view === 'recovery'"
            :state="state" :notice="notice" :actor="actor" :act="act" :notify="notify" :busy="busy" />
        <footer v-show="!inComposer">SIMULATION MODE <span>本地单操作台 · 尚未连接真实设备</span></footer>
    </main>
    <RunDialogs ref="dialogs" :actor="actor" :act="act" :notify="notify" :notice="notice" :busy="busy" />
</template>

<style>
.batch-picker { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 16px; }
.batch-picker select { min-width: 0; max-width: 100%; }
main > :is(#view-devices, #view-logs, #view-recovery) { margin-block-start: 20px; }
.sidebar .sidebar-operator { display: grid; gap: 5px; }
.sidebar-operator input { width: 100%; min-width: 0; padding: 5px 8px; }
.station-status { flex-wrap: wrap; justify-content: flex-end; gap: 4px 10px; }
@media (max-width: 760px) {
    .sidebar .sidebar-operator { grid-template-columns: auto minmax(0, 1fr); align-items: center; gap: 8px; margin-top: 12px; }
}
</style>

