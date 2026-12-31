export const copy = value => JSON.parse(JSON.stringify(value));
export const recordKey = record => `${record.recipe.id}@${record.recipe.version}`;
