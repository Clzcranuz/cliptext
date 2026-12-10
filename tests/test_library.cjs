const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function panel() {
  const elements = new Map();
  const document = {activeElement:null, getElementById(id) {
    if (!elements.has(id)) {
      const element = new EventTarget();
      Object.assign(element, {id, open:false, focus() {document.activeElement=this;}, close() {this.open=false;this.dispatchEvent(new Event('close'));}});
      elements.set(id,element);
    }
    return elements.get(id);
  }};
  const context = vm.createContext({document,Event,Set});
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/library.js'),'utf8')+'\nthis.Panel = LibraryPanel;',context);
  const instance = new context.Panel({api:async()=>({}),openJob:()=>{},changed:async()=>{},notify:()=>{}});
  return {instance,document};
}

test('search, group and status filters never leak trash into the normal list', () => {
  const {instance:p} = panel();
  p.state.jobs = [
    {id:'a',title:'高爾夫動作',status:'complete',group_id:'sport'},
    {id:'b',title:'高爾夫舊片',status:'complete',group_id:'sport',deleted_at:'2026-10-19'},
    {id:'c',title:'演講',status:'interrupted',group_id:null},
    {id:'d',title:'新影片',status:'running',group_id:null},
  ];
  p.query='高爾夫';p.filter='sport';
  assert.deepEqual(Array.from(p.visible(),j=>j.id),['a']);
  p.filter='trash'; assert.deepEqual(Array.from(p.visible(),j=>j.id),['b']);
  p.query='';p.filter='ungrouped';p.status='failed';
  assert.deepEqual(Array.from(p.visible(),j=>j.id),['c']);
  p.status='active';assert.deepEqual(Array.from(p.visible(),j=>j.id),['d']);
});

test('Escape closes the management dialog and returns keyboard focus', () => {
  const {instance:p,document} = panel();
  p.returnFocus = document.getElementById('create-group');p.returnFocus.isConnected=true;
  const dialog=document.getElementById('library-dialog');dialog.open=true;
  const event=new Event('keydown');Object.defineProperty(event,'key',{value:'Escape'});
  dialog.dispatchEvent(event);
  assert.equal(dialog.open,false);
  assert.equal(document.activeElement.id,'create-group');
});

test('refresh drops stale or active selections while retaining valid selections', () => {
  const {instance:p} = panel();
  p.render=()=>{};
  p.selected=new Set(['a','b','c']);
  p.update({groups:[],jobs:[{id:'a',title:'A',status:'complete'}, {id:'b',title:'B',status:'running'}]},null);
  assert.deepEqual([...p.selected],['a']);
});

test('overlapping group filters include the same video without marking it ungrouped', () => {
  const {instance:p} = panel();
  p.state.jobs=[{id:'shared',title:'健身',status:'complete',group_ids:['a','b'],group_id:'a'},
    {id:'empty',title:'待分類',status:'complete',group_ids:[],group_id:null}];
  p.filter='a';assert.deepEqual(Array.from(p.visible(),j=>j.id),['shared']);
  p.filter='b';assert.deepEqual(Array.from(p.visible(),j=>j.id),['shared']);
  p.filter='ungrouped';assert.deepEqual(Array.from(p.visible(),j=>j.id),['empty']);
});
