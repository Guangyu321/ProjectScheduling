export const copy = value => JSON.parse(JSON.stringify(value));
export const freshId = prefix => prefix + '_' + crypto.randomUUID().replaceAll('-', '').slice(0, 12);
export const recordKey = record => `${record.recipe.id}@${record.recipe.version}`;
