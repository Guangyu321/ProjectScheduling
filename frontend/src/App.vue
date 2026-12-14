<script setup>
import { computed, nextTick, ref, watch } from 'vue';
import RunViews from './components/RunViews.vue';
import DeviceManagement from './components/DeviceManagement.vue';
import DeviceDebug from './components/DeviceDebug.vue';
import WorkflowComposer from './components/WorkflowComposer.vue';
import FlowNoticePanel from './components/FlowNoticePanel.vue';
import RecoveryView from './components/RecoveryView.vue';
import RunDialogs from './components/RunDialogs.vue';
import { downloadJson, stateLabel } from './labels.js';
import { useStation } from './useStation.js';

const navigation = [
    ['overview', '运行总览'], ['composer', '流程编排'], ['flow-settings', '流程设置'],
    ['devices', '设备模块'], ['recovery', '报警中心'], ['logs', '运行日志']
];
const pageHeadings = { composer: '流程设计', 'flow-settings': '流程设置', devices: '设备模块', 'device-debug': '单设备调试' };
const hints = {
    empty: '选择流程模板，或先到流程编排组合实验步骤。',
    running: '依赖满足且资源可用时，自动派发下一步。',
    pausing: '正在等待在途动作完成。',
    paused: '已停止新派发，可核对状态后继续运行。',
    blocked: '请查看调度状态和报警记录，核对阻塞原因。',
    cancelling: '未开始步骤已取消，正在核实在途动作。',
    cancelled: '已执行的步骤和板位记录保留。',
    succeeded: '全部步骤已完成，样品板已到达流程配置的最终位置。'
};
const view = ref('overview');
const debugId = ref(null);
let debugTrigger;
const pageHeading = computed(() => pageHeadings[view.value]);
const pageName = ref(null);
const inComposer = computed(() => view.value === 'composer' || view.value === 'flow-settings');
const operator = ref('本地操作员');
const dialogs = ref(null);
const composer = ref(null);
const composerReady = ref(false);
const { bootstrap, state, history, notice, connection, busy, ended, canCreate, notify, act, loadHistory, refreshDevices } = useStation();
const debugDevice = computed(() => state.value?.devices.find(device => device.id === debugId.value));
const notices = ref([]);
let nextNoticeId = 0;
const runState = computed(() => state.value?.state ?? 'empty');
const completed = computed(() => state.value?.steps.filter(step => step.state === 'succeeded').length ?? 0);
const stepCount = computed(() => state.value?.steps.length ?? 0);
const alarmCount = computed(() => state.value?.alarms.filter(alarm => alarm.state !== 'resolved').length ?? 0);
const locks = computed(() => state.value?.locks.length ?? 0);
const canControl = computed(() => state.value && !busy.value && connection.value !== '连接中断' && !ended.value);

function addNotice(text, error = false) {
    notices.value.unshift({ id: ++nextNoticeId, text, error });
}

watch(notice, message => {
    if (message) addNotice(message.text, message.error);
}, { flush: 'sync' });

function actor() {
    const value = operator.value.trim();
    if (!value) throw new Error('请填写操作人');
    return value;
}

async function openEditorPage(target) {
    view.value = target;
    await nextTick();
    pageName.value?.focus();
}

async function openDeviceDebug(id, trigger) {
    debugId.value = id;
    debugTrigger = trigger;
    await openEditorPage('device-debug');
}

async function closeDeviceDebug() {
    view.value = 'devices';
    await nextTick();
    if (debugTrigger?.isConnected) debugTrigger.focus();
    else pageName.value?.focus();
}

function openRun(preferred) {
    if (!canCreate.value || !composerReady.value) {
        notify('当前工作站暂不能创建新批次。', true);
        return;
    }
    dialogs.value.openNew(composer.value.runOptions(), preferred);
}

function control(action) {
    try {
        act(`/api/v1/runs/${state.value.run_id}/${action}`, {
            actor: actor(), expected_version: state.value.version
        });
    } catch (error) { notify(error.message, true); }
}

function setDeviceAvailability(id, enabled) {
    try {
        act(`/api/v1/devices/${encodeURIComponent(id)}/availability`, { enabled, actor: actor() });
    } catch (error) { notify(error.message, true); }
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
                <span id="connection" class="connection">{{ connection }}</span>
            </div>
        </header>
        <FlowNoticePanel :messages="notices"
            @remove="id => notices = notices.filter(message => message.id !== id)"
            @clear="notices = []" />
        <div v-show="view === 'overview'" class="page-title">
            <h1>工作站排程与执行</h1>
            <button id="new-run" class="primary" :disabled="!canCreate || !composerReady" @click="openRun()">＋ 新建模拟批次</button>
        </div>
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

        <RunViews :view="view" :state="state" :history="history" @refresh-history="loadHistory">
            <template #device-management>
                <DeviceManagement :state="state" :busy="busy" :connected="connection === '已连接'"
                    :profiles="bootstrap?.device_profiles || []" :actor="actor" :act="act" :notify="notify"
                    :fixed-device="bootstrap?.workcell.transport.robot_id"
                    @refresh="refreshDevices" @set-availability="setDeviceAvailability" @open-debug="openDeviceDebug" />
            </template>
            <template #controls>
                <div class="card run-card">
                    <div><h2>运行控制 <span id="run-badge" class="badge" :class="{ warn: runState === 'blocked' }">{{ stateLabel(runState) }}</span></h2>
                        <p id="run-hint" class="muted">{{ hints[runState] }}</p></div>
                    <div class="actions">
                        <button id="pause" :disabled="!canControl || runState !== 'running'" @click="control('pause')">暂停</button>
                        <button id="resume" :disabled="!canControl || !['paused', 'pausing'].includes(runState) || state?.control_intent === 'cancel'" @click="control('resume')">继续运行</button>
                        <button id="recheck" :disabled="!canControl" @click="control('recover')">重新核实</button>
                        <button id="cancel" class="danger" :disabled="!canControl || state?.control_intent === 'cancel'" @click="dialogs.openCancel(state)">取消批次</button>
                        <button id="export" :disabled="!state?.run_id || busy" @click="downloadJson(state, 'batch-' + state.run_id + '.json')">导出记录</button>
                    </div>
                </div>
            </template>
        </RunViews>
        <DeviceDebug v-if="view === 'device-debug'" :key="debugId" :device="debugDevice"
            :connected="connection !== '连接中断'" @back="closeDeviceDebug" />
        <WorkflowComposer ref="composer" v-show="inComposer" :show-settings="view === 'flow-settings'"
            :bootstrap="bootstrap" :devices="state?.devices" :actor="actor" :notify="addNotice"
            @ready="composerReady = $event" @open-run="openRun" @navigate="openEditorPage" />
        <RecoveryView v-show="view === 'recovery'" :active="view === 'recovery'"
            :state="state" :notice="notice" :actor="actor" :act="act" :notify="notify" :busy="busy" />
        <footer v-show="!inComposer">SIMULATION MODE <span>本地单操作台 · 尚未连接真实设备</span></footer>
    </main>
    <RunDialogs ref="dialogs" :actor="actor" :act="act" :notify="notify" :notice="notice" :busy="busy" />
</template>

<style>
main > :is(#view-devices, #view-logs, #view-recovery) { margin-block-start: 20px; }
.sidebar .sidebar-operator { display: grid; gap: 5px; }
.sidebar-operator input { width: 100%; min-width: 0; padding: 5px 8px; }
.station-status { flex-wrap: wrap; justify-content: flex-end; gap: 4px 10px; }
@media (max-width: 760px) {
    .sidebar .sidebar-operator { grid-template-columns: auto minmax(0, 1fr); align-items: center; gap: 8px; margin-top: 12px; }
}
</style>

