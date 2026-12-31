import { request } from './client.js';

export const fetchCatalog = () => request('/api/v1/recipes/catalog');
export const reserveRecipeId = async copyOf => (await request('/api/v1/recipes/reserve-id', { copy_of: copyOf })).id;
export const reserveDraftId = async id => (await request('/api/v1/recipes/reserve-id', { draft_of: id })).id;
export const saveDraft = body => request('/api/v1/recipes/draft', body);
export const saveAction = step => request('/api/v1/recipes/save-action', { step });
export const saveRecipe = body => request('/api/v1/recipes', body);
export const deleteRecipe = body => request('/api/v1/recipes/delete', body);
export const renameRecipe = body => request('/api/v1/recipes/rename', body);
export const previewRecipe = recipe => request('/api/v1/recipes/preview', { recipe });

export function saveSimulation(mode, body) {
    const path = mode === 'create' ? '/api/v1/simulations' : '/api/v1/simulations/' + mode;
    return request(path, body);
}
