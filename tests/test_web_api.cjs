const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function loadApi(fetch) {
  const source = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');
  const context = vm.createContext({fetch});
  vm.runInContext(source.slice(0, source.indexOf('\nfunction toast')), context);
  return context.api;
}

test('network failure gives recovery instructions without retrying a mutation', async () => {
  let calls = 0;
  const api = loadApi(async () => {calls++; throw new TypeError('Failed to fetch');});
  await assert.rejects(api('/api/jobs', {method:'POST'}), /無法完成本機請求.*重新整理/);
  assert.equal(calls, 1);
});

test('HTTP validation errors retain the server explanation', async () => {
  const api = loadApi(async () => ({ok:false, json:async () => ({detail:'請貼上一個影片連結'})}));
  await assert.rejects(api('/api/jobs', {method:'POST'}), /請貼上一個影片連結/);
});

test('successful response remains usable', async () => {
  const body = {id:'created-job',status:'queued'};
  const api = loadApi(async () => ({ok:true,json:async () => body}));
  assert.equal(await api('/api/jobs',{method:'POST'}), body);
});
