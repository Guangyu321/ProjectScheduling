import { computed, ref, watch } from 'vue';
import { reserveRecipeId, saveSimulation } from '../api/recipes.js';
import { copy, recordKey } from '../utils/recipe.js';

export function useSimulation(props, { draft, adopt }, { records, selected, reloadTemplates }, perform) {
    const simulationSearch = ref('');
    const simulationKey = ref('');
    const simulations = computed(() => records.value.filter(r => r.builtin &&
        [r.recipe.name, r.recipe.id].some(v => v.toLowerCase().includes(simulationSearch.value.trim().toLowerCase()))));
    const simulation = computed(() => simulations.value.find(r => recordKey(r) === simulationKey.value));

    watch(draft, recipe => {
        if (recipe?.id.startsWith('builtin_')) simulationKey.value = recordKey({ recipe });
    }, { immediate: true });

    watch(records, () => {
        if (!simulation.value) simulationKey.value = simulations.value[0] ? recordKey(simulations.value[0]) : '';
    }, { flush: 'sync' });

    function manageSimulation(mode) {
        return perform(async () => {
            const target = simulation.value?.recipe;
            if (mode !== 'create' && !target) throw new Error('请选择模拟流程');
            if (mode === 'load') {
                selected.value = simulationKey.value;
                adopt(target, 0, false, 'load');
                return;
            }
            const body = { actor: props.actor(), expected_version: 0 };
            if (mode !== 'create') {
                const verb = mode === 'delete' ? '删除' : '用当前草稿更新';
                if (!window.confirm('确认' + verb + '模拟流程「' + target.name + '」v' + target.version + '？')) return;
                body.recipe_id = target.id;
                body.expected_version = target.version;
            }
            if (mode !== 'delete') body.recipe = copy(draft.value);
            const keepDraft = mode === 'delete' && draft.value.id === target.id && draft.value.version === target.version;
            const copyId = keepDraft ? await reserveRecipeId(target.id) : null;
            const saved = await saveSimulation(mode, body);
            if (copyId) adopt({ ...draft.value, id: copyId, version: 1 });
            simulationSearch.value = '';
            await reloadTemplates();
            if (mode !== 'delete') {
                selected.value = simulationKey.value = recordKey(saved);
                adopt(saved.recipe, 0, false, 'save');
            }
            props.notify(mode === 'delete' ? '模拟流程已删除，已有批次不受影响。' : '模拟流程已保存，可在运行总览中选择。');
        });
    }

    return { simulationSearch, simulationKey, simulations, simulation, manageSimulation };
}
