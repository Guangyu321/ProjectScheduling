import { ref } from 'vue';
import { previewRecipe, reserveRecipeId } from '../api/recipes.js';
import { downloadJson } from '../utils/labels.js';
import { copy } from '../utils/recipe.js';

export function usePreview(props, { draft, adopt, persist }, perform) {
    function previewSummary(summary) {
        const processes = summary.processes ?? summary.steps - summary.transports;
        const duration = Number(summary.duration_s.toFixed(2));
        return `预演通过：${summary.plates} 块板，共 ${summary.steps} 个执行步骤（设备 ${processes}，转运 ${summary.transports}），预计 ${duration} 秒。`;
    }
    const fileInput = ref(null);

    function previewDraft() {
        return perform(async () => {
            await previewRecipe(copy(draft.value));
            props.notify('流程校验通过，保存后可在运行总览配置批次。');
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
            adopt({ ...data, id: await reserveRecipeId(), version: 1 }, 0, true, 'import');
            props.notify(previewSummary(report.summary));
            props.notify('流程已导入为新草稿，可以修改或保存为模板。');
        });
    }

    function exportRecipe() {
        downloadJson(draft.value, draft.value.id + '.json');
        persist('export');
    }

    return { fileInput, previewDraft, importRecipe, exportRecipe };
}
