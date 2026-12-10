const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');

function display(job) {
  const elements = new Map();
  const document = {getElementById(id) {
    if (!elements.has(id)) elements.set(id, {
      dataset:{},
      setAttribute(key, value) {this[key] = String(value);},
      removeAttribute(key) {delete this[key];},
    });
    return elements.get(id);
  }};
  const context = vm.createContext({document, job});
  vm.runInContext(source.slice(0, source.indexOf('\nfunction setDownload')), context);
  vm.runInContext('renderProgress(job)', context);
  return document.getElementById.bind(document);
}
const speech = {id:'test', status:'running', stage:'辨識語音', speech_status:'running', title:'短片'};

test('transcription shows an indeterminate bar until actual progress arrives', () => {
  const get = display({...speech,speech_progress:null});
  assert.equal(get('speech-meter').hidden,false);
  assert.equal(get('speech-bar').value,undefined);
  assert.equal(get('speech-percent').textContent,'');
});

test('transcription shows its actual percentage and preserves 100% during OCR', () => {
  let get = display({...speech,speech_progress:42});
  assert.equal(get('speech-bar').value,'42');
  assert.equal(get('speech-percent').textContent,'42%');
  get = display({...speech,stage:'辨識畫面',speech_status:'complete',speech_progress:100});
  assert.equal(get('speech-meter').hidden,false);
  assert.equal(get('speech-bar').value,undefined);
  assert.equal(get('speech-percent').textContent,'語音 100%');
  assert.equal(get('progress-title').textContent,'辨識畫面');
  assert.equal(get('progress-section').hidden,false);
});


test('download and audio extraction show activity without a guessed percentage', () => {
  for (const stage of ['取得網路影片', '提取聲音']) {
    const get = display({...speech, stage, speech_progress:undefined});
    assert.equal(get('speech-meter').hidden,false);
    assert.equal(get('speech-bar').value,undefined);
    assert.equal(get('speech-percent').textContent,'');
  }
});
