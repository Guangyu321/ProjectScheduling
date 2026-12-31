import { request } from './client.js';

export const runsPath = '/api/v1/runs';
export const reserveSubmissionKey = async () => (await request(runsPath + '/reserve-key', {})).key;
export const controlPath = (id, action) => `${runsPath}/${id}/${action}`;
export const acknowledgePath = id => `/api/v1/alarms/${id}/acknowledge`;
export const recoveryPath = (id, verify) => `/api/v1/recoveries/${id}/${verify ? 'resolve' : 'handle'}`;

export const fetchReceipt = id => request('/api/v1/requests/' + encodeURIComponent(id));
export const fetchRecords = (endpoint, params) => request('/api/v1/' + endpoint + '?' + params);
