import { ref } from 'vue';
import { saveDraft } from '../api/recipes.js';
import { copy, freshId } from '../utils/recipe.js';

export function useDraft(props) {
    const draft = ref(null);
    const baseVersion = ref(0);
    const dirty = ref(false);
    const draftStatus = ref('');
    const changeId = ref(0);

    function restore(bootstrap) {
        if (!draft.value) {
            const saved = bootstrap.draft;
            if (saved?.draft && typeof saved.draft.name === 'string' && typeof saved.draft.id === 'string' &&
                Array.isArray(saved.draft.operations) && saved.draft.operations.every(item => typeof item?.capability === 'string' || typeof item?.control === 'string') &&
                Array.isArray(saved.draft.plates) && saved.draft.plates.every(item => typeof item?.id === 'string')) {
                draft.value = copy(saved.draft);
                baseVersion.value = saved.baseVersion || 0;
                dirty.value = Boolean(saved.dirty);
            } else {
                draft.value = copy(bootstrap.default_recipe);
            }
        }
        const builtin = bootstrap.default_recipe;
        if (!dirty.value && builtin.id.startsWith('builtin_') && draft.value.id === builtin.id && draft.value.version < builtin.version) {
            adopt(builtin, 0, false);
        }
    }

    // 合并尚未发送的连续编辑，保留加载、保存、导入等操作的独立快照。
    let writes = Promise.resolve();
    let revision = 0;
    function persist(operation = 'edit') {
        const version = ++revision;
        const data = { draft: copy(draft.value), baseVersion: baseVersion.value, dirty: dirty.value };
        draftStatus.value = '正在保存草稿…';
        writes = writes.then(async () => {
            try {
                if (operation === 'edit' && version < revision) return;
                await saveDraft({ actor: props.actor(), operation, data });
                if (version === revision) draftStatus.value = '草稿已保存至数据库';
            } catch (error) {
                draftStatus.value = '草稿未同步，请重试';
                props.notify('草稿同步失败：' + error.message, true, error.requestId);
            }
        });
        return writes;
    }

    function recordChange(operation) {
        changeId.value++;
        return persist(typeof operation === 'string' ? operation : 'edit');
    }

    function adopt(recipe, version = 0, modified = true, operation = 'edit') {
        draft.value = copy(recipe);
        baseVersion.value = version;
        dirty.value = modified;
        return recordChange(operation);
    }

    function changed(operation = 'edit') {
        dirty.value = true;
        return recordChange(operation);
    }

    function blank() {
        adopt({ ...copy(props.bootstrap.default_recipe), id: freshId('recipe'), name: '新实验流程',
            version: 1, execution_mode: 'serial', operations: [] }, 0, true, 'new');
    }

    return { draft, baseVersion, dirty, draftStatus, changeId, restore, persist, adopt, changed, blank };
}
