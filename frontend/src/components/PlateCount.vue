<script setup>
import { nextTick } from 'vue';
const props = defineProps({ count: Number, label: String, id: String });
const emit = defineEmits(['change']);

function commit(input) {
    if (input.reportValidity()) emit('change', input.valueAsNumber);
    nextTick(() => { input.value = props.count; });
}
</script>

<template>
    <div class="plate-quantity">
        <label :for="id">{{ label }}</label>
        <div class="quantity-control">
            <button type="button" :aria-label="'减少' + label" :disabled="count <= 1" @click="emit('change', count - 1)">−</button>
            <input :id="id" type="number" :value="count" min="1" step="1" required
                @change="commit($event.target)" @keydown.enter.prevent="$event.target.blur()">
            <button type="button" :aria-label="'增加' + label" @click="emit('change', count + 1)">＋</button>
        </div>
    </div>
</template>

<style scoped>
.plate-quantity { display:grid; gap:5px; min-width:140px; color:#526b82; font-size:13px; }
.quantity-control { display:grid; grid-template-columns:40px minmax(58px,1fr) 40px; }
.quantity-control button { padding:0; border-radius:6px 0 0 6px; background:#f5f8fa; font-size:18px; }
.quantity-control button:last-child { border-radius:0 6px 6px 0; }
.quantity-control input { height:40px; min-width:0; padding:4px; text-align:center; border-radius:0; border-inline:0; font-size:16px; font-weight:600; appearance:textfield; }
.quantity-control input::-webkit-inner-spin-button, .quantity-control input::-webkit-outer-spin-button { appearance:none; }
</style>
