const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname,'../web/app.js'),'utf8');
function input(text) {
  const context = vm.createContext({});
  vm.runInContext(source.slice(0,source.indexOf('\nfunction toast')), context);
  return vm.runInContext(`batchInput(${JSON.stringify(text)})`,context);
}
test('batch preview accepts complete shares and counts exact duplicates', () => {
  const preview = input('复制打开抖音 https://v.douyin.com/a/ 01/02\nhttps://b23.tv/b。\nhttps://v.douyin.com/a/');
  assert.equal(preview.count,2);
  assert.equal(preview.duplicates,1);
});
test('batch preview handles empty and twenty-one links', () => {
  assert.equal(input('沒有網址').count,0);
  assert.equal(input(Array.from({length:21},(_,i)=>`https://example.com/${i}`).join('\n')).count,21);
});
test('batch preview deduplicates Markdown-escaped share links', () => {
  const preview = input(String.raw`复制打开抖音 https\://v.douyin.com/example-share-id/ YZZ:/
https://v.douyin.com/example-share-id/`);
  assert.equal(preview.count,1);
  assert.equal(preview.duplicates,1);
});
