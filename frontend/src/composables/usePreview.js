import { computed, nextTick, ref, shallowRef, watch } from 'vue';
import { previewRecipe } from '../api/recipes.js';
import { downloadJson } from '../utils/labels.js';
import { copy, freshId } from '../utils/recipe.js';

export function usePreview(props, { draft, changeId, adopt, persist }, perform) {
    const preview = shallowRef(null);
    const previewSummary = computed(() => {
        const summary = preview.value?.summary;
        if (!summary) return '';
        const processes = summary.processes ?? summary.steps - summary.transports;
        const duration = Number(summary.duration_s.toFixed(2));
        return `预演通过：${summary.plates} 块板，共 ${summary.steps} 个执行步骤（设备 ${processes}，转运 ${summary.transports}），预计 ${duration} 秒。`;
    });
    const fileInput = ref(null);
    const previewDialog = ref(null);

    // 导入成功后会立即设置新报告，旧报告必须在替换草稿时同步清除。
    watch(changeId, () => { preview.value = null; }, { flush: 'sync' });

    function previewDraft(showTimeline = true) {
        return perform(async () => {
            preview.value = null;
            preview.value = await previewRecipe(copy(draft.value));
            props.notify(showTimeline ? previewSummary.value : '校验通过，可保存或运行流程。');
            if (showTimeline) {
                await nextTick();
                previewDialog.value.showModal();
            }
        });
    }

    function importRecipe(event) {
        const input = event.target;
        const file = input.files[0];
        input.value = '';
        if (!file) return;
        return perform(async () => {
            if (file.size > 1024 * 1024) throw new Error('流程文件不能超过 1 MiB。');
            const data = JSON.parse(await file.text());
            const report = await previewRecipe(data);
            adopt({ ...data, id: freshId('recipe'), version: 1 }, 0, true, 'import');
            preview.value = report;
            props.notify(previewSummary.value);
            props.notify('流程已导入为新草稿，可以修改或保存为模板。');
        });
    }

    function exportRecipe() {
        downloadJson(draft.value, draft.value.id + '.json');
        persist('export');
    }

    return { preview, previewSummary, previewDialog, fileInput, previewDraft, importRecipe, exportRecipe };
}
