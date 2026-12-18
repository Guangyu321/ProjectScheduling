<script setup>
import { onMounted, onUnmounted, ref } from 'vue';

defineProps({ messages: { type: Array, required: true } });
const emit = defineEmits(['clear', 'remove', 'check']);
const expanded = ref(false);
const panel = ref(null);

function closeOnOutsideClick(event) {
    if (expanded.value && !event.composedPath().includes(panel.value)) {
        expanded.value = false;
    }
}

onMounted(() => document.addEventListener('click', closeOnOutsideClick, true));
onUnmounted(() => document.removeEventListener('click', closeOnOutsideClick, true));
</script>

<template>
    <section ref="panel" class="flow-notices" aria-label="告警信息">
        <h2 class="flow-notices-title">
            <button type="button" class="flow-notices-toggle" :aria-expanded="expanded"
                aria-controls="flow-notices-content" @click="expanded = !expanded">
                <span class="flow-notices-icon" aria-hidden="true">📣︎</span>
                <span>告警信息</span>
                <span v-if="messages.length" class="flow-notices-count">{{ messages.length }} 条</span>
                <span class="flow-notices-chevron" aria-hidden="true"></span>
            </button>
        </h2>
        <div v-show="expanded" id="flow-notices-content" class="flow-notices-content">
            <div class="flow-notices-heading">
                <h3 id="flow-notices-list-title">提示列表</h3>
                <button type="button" class="flow-notices-action" aria-label="清空提示" title="清空提示"
                    :disabled="!messages.length" @click="emit('clear')"><span aria-hidden="true">🗑︎</span></button>
            </div>
            <div aria-live="polite" aria-relevant="additions text">
                <ul v-if="messages.length" role="list" class="flow-notices-list" aria-labelledby="flow-notices-list-title">
                    <li v-for="message in messages" :key="message.id" :class="{ error: message.error }">
                        <span class="flow-notice-text">
                            {{ message.text }}
                            <strong v-if="message.result" class="request-result">{{ message.result }}</strong>
                        </span>
                        <button v-if="message.requestId" type="button" class="request-check"
                            :disabled="message.checking" @click="emit('check', message)">
                            {{ message.checking ? '查询中' : '查询结果' }}
                        </button>
                        <button type="button" class="flow-notices-action" aria-label="删除提示" title="删除提示"
                            @click="emit('remove', message.id)"><span aria-hidden="true">×</span></button>
                    </li>
                </ul>
                <p v-else class="flow-notices-empty">暂无提示信息</p>
            </div>
        </div>
    </section>
</template>

<style scoped>
.flow-notices { position: relative; width: min(100%, 600px); margin: 10px auto 0; }
.flow-notices-title { margin: 0; }
.flow-notices-toggle {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 5px 12px;
    border-color: transparent;
    border-radius: 5px;
    background: #e2f4fb;
    color: #244e63;
    font-size: 13px;
    text-align: left;
}
.flow-notices-toggle:hover { border-color: #92c8db; background: #d8eef8; }
.flow-notices-icon { line-height: 1; }
.flow-notices-count { color: #42697d; font-size: 12px; }
.flow-notices-chevron {
    width: 8px;
    height: 8px;
    margin-inline: auto 3px;
    border: solid currentColor;
    border-width: 0 1.5px 1.5px 0;
    transform: rotate(-45deg);
}
.flow-notices-toggle[aria-expanded="true"] .flow-notices-chevron { transform: translateY(-2px) rotate(45deg); }
.flow-notices-content {
    position: absolute;
    z-index: 5;
    top: calc(100% + 3px);
    inset-inline: 0;
    border: 1px solid var(--line);
    border-radius: 5px;
    background: white;
    box-shadow: 0 8px 20px #142b3c26;
}
.flow-notices-heading, .flow-notices-list li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 4px 10px;
}
.flow-notices-heading { border-bottom: 1px solid var(--line); }
.flow-notices-heading h3 { margin: 0; font-size: 14px; font-weight: 600; }
.flow-notices-action {
    display: grid;
    flex: none;
    place-items: center;
    width: 30px;
    height: 30px;
    padding: 0;
    border-color: transparent;
    background: transparent;
    font-size: 17px;
    line-height: 1;
}
.flow-notices-list { max-height: 12rem; margin: 0; padding: 0; overflow-y: auto; list-style: none; }
.flow-notices-list li + li { border-top: 1px solid var(--line); }
.request-result { display: block; color: #244e63; }
.request-check { flex: none; padding: 4px 8px; font-size: 13px; }
.flow-notice-text { min-width: 0; overflow-wrap: anywhere; font-size: 13px; }
.flow-notices-list .error .request-result { display: block; color: #244e63; }
.request-check { flex: none; padding: 4px 8px; font-size: 13px; }
.flow-notice-text { color: #a25031; }
.flow-notices-empty { margin: 0; padding: 12px; text-align: center; color: #586c7e; font-size: 12px; }
</style>
