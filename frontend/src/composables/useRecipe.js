import { computed, ref, shallowRef } from 'vue';
import { deleteRecipe, fetchCatalog, renameRecipe, saveRecipe } from '../api/recipes.js';
import { copy, freshId, recordKey } from '../utils/recipe.js';

export function useRecipe(props, { draft, baseVersion, dirty, adopt }, perform, stepLabel) {
    const records = shallowRef([]);
    const exampleErrors = shallowRef([]);
    const selected = ref('');
    const templateDialog = ref(null);
    const templateAction = shallowRef(null);
    const templateName = ref('');
    const deleteScope = ref('version');
    const templateError = ref('');
    const selectedTemplate = computed(() => records.value.find(record => recordKey(record) === selected.value));
    const templateTitles = { rename: '重命名模板', copy: '保存模板副本', delete: '删除模板' };

    function latestTemplate(id) {
        return records.value.filter(record => record.recipe.id === id)
            .reduce((latest, record) => !latest || record.recipe.version > latest.recipe.version ? record : latest, null);
    }

    async function reloadTemplates() {
        const catalog = await fetchCatalog();
        records.value = catalog.records;
        exampleErrors.value = catalog.errors;
        if (!records.value.some(record => recordKey(record) === selected.value)) {
            selected.value = records.value[0] ? recordKey(records.value[0]) : '';
        }
    }

    async function refreshTemplates() {
        try { await reloadTemplates(); }
        catch (error) { props.notify('无法读取已保存模板：' + error.message, true, error.requestId); }
    }

    function load() {
        return perform(async () => {
            const id = selected.value;
            await reloadTemplates();
            const record = records.value.find(item => recordKey(item) === id);
            if (!record) throw new Error('未找到模板，请刷新后重试。');
            selected.value = id;
            adopt(record.recipe, record.builtin ? 0 : record.recipe.version, false, 'load');
        });
    }

    function openTemplateAction(mode) {
        const record = selectedTemplate.value;
        if (!record || (record.builtin && mode !== 'copy')) return;
        const recipe = mode === 'rename' ? latestTemplate(record.recipe.id).recipe : record.recipe;
        templateAction.value = { mode, recipe: copy(recipe), latestVersion: latestTemplate(recipe.id).recipe.version };
        templateName.value = mode === 'copy' ? (recipe.name.slice(0, 97) + ' 副本') : recipe.name;
        deleteScope.value = 'version';
        templateError.value = '';
        templateDialog.value.showModal();
    }

    function manageTemplate() {
        return perform(async () => {
            const { mode, recipe, latestVersion } = templateAction.value;
            const actor = props.actor();
            const identity = { recipe_id: recipe.id, actor, expected_version: latestVersion };
            templateError.value = '';
            if (mode === 'delete') {
                const result = await deleteRecipe({ ...identity, version: recipe.version, scope: deleteScope.value });
                if (draft.value.id === recipe.id && result.deleted_versions.includes(baseVersion.value)) {
                    adopt({ ...draft.value, id: freshId('recipe'), version: 1 });
                }
                await reloadTemplates();
                const remaining = latestTemplate(recipe.id);
                if (remaining) selected.value = recordKey(remaining);
                props.notify(`已从模板库删除 ${result.deleted_versions.length} 个版本。`);
            } else {
                const name = templateName.value.trim();
                if (!name) throw new Error('请填写模板名称。');
                const saved = mode === 'rename'
                    ? await renameRecipe({ ...identity, name })
                    : await saveRecipe({ recipe: { ...recipe, name, id: freshId('recipe'), version: 1 }, actor, expected_version: 0, operation: 'copy' });
                if (mode === 'rename' && draft.value.id === recipe.id && baseVersion.value === latestVersion) {
                    const current = dirty.value ? { ...draft.value, name, version: saved.recipe.version } : saved.recipe;
                    adopt(current, saved.recipe.version, dirty.value);
                }
                await reloadTemplates();
                selected.value = recordKey(saved);
                props.notify(`已保存“${saved.recipe.name}” v${saved.recipe.version}。`);
            }
            templateDialog.value.close();
        }, error => { templateError.value = error.message; });
    }

    function savedAt(record) {
        return record.saved_at ? new Date(record.saved_at).toLocaleString() : '';
    }

    function save(asNew) {
        return perform(async () => {
            const recipe = copy(draft.value);
            let expected = baseVersion.value;
            if (asNew || recipe.id.startsWith('builtin_')) {
                recipe.id = freshId('recipe');
                recipe.version = 1;
                expected = 0;
            }
            const saved = await saveRecipe({ recipe, actor: props.actor(), expected_version: expected });
            adopt(saved.recipe, saved.recipe.version, false, asNew ? 'copy' : 'save');
            await reloadTemplates();
            selected.value = recordKey(saved);
            props.notify(`流程“${saved.recipe.name}”已保存为 v${saved.recipe.version}。`);
        });
    }

    async function runOptions(preferred) {
        await reloadTemplates();
        function createOption(id, title, recipe, modified = false) {
            const frozen = copy(recipe);
            return {
                id, label: title,
                summary: `${frozen.name} · ${frozen.plates.length} 块板 · ${frozen.execution_mode === 'parallel' ? '交错执行' : '逐板执行'}：${frozen.operations.filter(item => item.enabled !== false).map(stepLabel).join(' → ') || '尚未添加启用步骤'}`,
                snapshot: () => modified ? { ...copy(frozen), id: freshId('draft'), version: 1 } : copy(frozen)
            };
        }
        const options = records.value.map(record => {
            const title = `${record.recipe.name} · v${record.recipe.version}` + (record.builtin ? '（模拟流程）' : '');
            return createOption(recordKey(record), title, record.recipe);
        });
        if (draft.value.plates.length && draft.value.operations.some(item => item.enabled !== false)) {
            options.push(createOption('__draft', '当前编排内容' + (dirty.value ? '（未保存）' : ''), draft.value, dirty.value));
        } else if (!options.length || preferred === '__draft') {
            throw new Error('请先在「流程编排」中添加样品板和步骤，或导入流程。');
        }
        return { options, errors: exampleErrors.value };
    }

    return {
        records, exampleErrors, selected, selectedTemplate, reloadTemplates, refreshTemplates,
        templateDialog, templateAction, templateTitles, templateName, templateError, deleteScope,
        openTemplateAction, manageTemplate, savedAt, load, save, runOptions
    };
}
