'use strict';
const $ = id => document.getElementById(id);
const activeStates = new Set(['uploading', 'queued', 'running', 'cancelling']);
const statusNames = {uploading:'接收中',queued:'排隊等待',running:'處理中',cancelling:'取消中',complete:'已完成',partial:'部分完成',cancelled:'已取消',failed:'未完成',interrupted:'已中斷'};
let libraryState = {jobs:[], groups:[]};
let token = '', selectedFile = null, currentId = null, jobs = [], view = 'new', polling = null, submitting = false, toastTimer, historyKey = '', maxBatchLinks = 20, queueKey = '';

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {...options, headers:{'X-Clip-Token':token, ...options.headers}});
  } catch {
    throw new Error('無法完成本機請求。請確認片語已啟動並重新整理頁面，再試一次。');
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : '無法完成操作，請重新整理後再試。');
  return body;
}
function batchInput(text) {
  const found = (text.match(/https?\\?:\/\/[^\s<>"\u3000]+/g) || []).map(url => url.replace(/^(https?)\\:/,'$1:').replace(/[。，、！；：！？）】》」』.,;!?)]+$/u,''));
  return {count:new Set(found).size, duplicates:found.length - new Set(found).size};
}

function toast(message) {
  $('toast').textContent = message; $('toast').hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => {$('toast').hidden = true;}, 4000);
}
function timeLabel(seconds = 0) {
  const total = Math.max(0, Math.floor(seconds));
  return `${Math.floor(total / 60).toString().padStart(2,'0')}:${(total % 60).toString().padStart(2,'0')}`;
}
function chooseFile(file) {
  if (file && file.size > 500 * 1024 * 1024) { toast('檔案上限為 500 MB，請先裁切或壓縮。'); return; }
  selectedFile = file;
  $('file-label').textContent = file ? file.name : '拖放影片或音訊';
  $('file-help').textContent = file ? `${(file.size / 1024 / 1024).toFixed(1)} MB` : 'MP4、MOV、WebM 或音訊 · 最大 500 MB／4 小時';
  $('clear-file').hidden = !file;
  if (file) $('source-url').value = '';
  else $('source-file').value = '';
  renderIntake();
}
function newJob() {
  view = 'new'; currentId = null;
  $('input-section').hidden = false;
  $('result-section').hidden = true;
  $('progress-section').hidden = true;
  $('player').pause(); $('player').removeAttribute('src'); $('player').load();
  $('form-error').hidden = true;
  renderHistory(); $('source-url').focus();
}
function renderIntake() {
  const {count, duplicates} = batchInput($('source-url').value);
  const pending = jobs.filter(job => activeStates.has(job.status)).length;
  const remaining = Math.max(0, maxBatchLinks - pending);
  $('batch-input-hint').textContent = selectedFile ? (pending ? '佇列清空後可上傳。' : '') :
    (count ? `已辨識 ${count} 個連結${duplicates ? ` · 略過 ${duplicates} 個重複` : ''}` : `每批最多 ${maxBatchLinks} 個連結。`) +
    (count > remaining ? ` · 目前可加入 ${remaining} 支` : pending ? ` · 佇列 ${pending} 支` : '');
  $('submit').disabled = submitting || (selectedFile ? pending > 0 : count > remaining);
  if (!submitting) $('submit').textContent = selectedFile ? '開始轉文字 ↗' : count > 1 ? `批次轉文字（${count} 支） ↗` : pending ? '加入佇列 ↗' : '開始轉文字 ↗';
}
function renderQueue() {
  const latest = jobs.find(job => job.batch_id);
  const batch = latest ? jobs.filter(job => job.batch_id === latest.batch_id).sort((a,b) => a.batch_index-b.batch_index) : [];
  $('queue-section').hidden = !batch.length;
  if (!batch.length) return;
  const ended = batch.filter(job => !activeStates.has(job.status));
  const waiting = batch.filter(job => job.status === 'queued').length;
  $('queue-summary').textContent = `已結束 ${ended.length}／${batch.length} 支${waiting ? ` · 等待 ${waiting} 支` : ''}`;
  const key = JSON.stringify(batch.map(job => [job.id,job.title,job.status,job.stage,job.error,job.speech_progress]));
  if (key === queueKey) return;
  queueKey = key;
  const focusId = document.activeElement?.dataset.queueId;
  const focusAction = document.activeElement?.dataset.queueAction;
  $('queue-list').replaceChildren(...batch.map(job => {
    const row = document.createElement('li');
    const open = document.createElement('button'); open.type = 'button'; open.className = 'queue-open';
    open.dataset.queueId = job.id; open.dataset.queueAction = 'open';
    open.addEventListener('click',() => showJob(job));
    const title = document.createElement('strong'); title.textContent = `${job.batch_index}. ${job.title}`;
    const status = document.createElement('small');
    const percent = speechPercent(job);
    status.textContent = job.error || (activeStates.has(job.status) ? job.stage : statusNames[job.status] || job.status);
    if (percent !== null) status.textContent += ` ${percent}%`;
    open.append(title,status); row.append(open);
    if (activeStates.has(job.status)) {
      const cancel = document.createElement('button'); cancel.type = 'button'; cancel.className = 'secondary small';
      cancel.dataset.queueId = job.id; cancel.dataset.queueAction = 'cancel';
      cancel.textContent = job.status === 'queued' ? '取消排隊' : '取消處理';
      cancel.setAttribute('aria-label',`${cancel.textContent}：第 ${job.batch_index} 支 ${job.title}`);
      cancel.disabled = job.status === 'cancelling';
      cancel.addEventListener('click',async () => {
        cancel.disabled = true;
        try {await api(`/api/jobs/${job.id}/cancel`,{method:'POST'}); await refresh({afterMutation:true});}
        catch(error) {cancel.disabled = false; toast(error.message);}
      });
      row.append(cancel);
    }
    return row;
  }));
  if (focusId) {
    const buttons = [...$('queue-list').querySelectorAll('button')];
    (buttons.find(button => button.dataset.queueId === focusId && button.dataset.queueAction === focusAction) ||
      buttons.find(button => button.dataset.queueId === focusId))?.focus({preventScroll:true});
  }
}
function renderHistory() {
  libraryPanel.update(libraryState, currentId);
  renderIntake(); renderQueue();
  const active = jobs.find(job => job.status === 'running' || job.status === 'cancelling' || job.status === 'uploading') ||
    [...jobs].reverse().find(job => job.status === 'queued');
  if (view === 'new') renderProgress(active);
}
function speechPercent(job) {
  const value = job.speech_progress;
  return job.status === 'running' && job.speech_status === 'running' &&
    Number.isInteger(value) && value >= 0 && value < 100 ? value : null;
}
function renderProgress(job, showTitle = true) {
  const active = job && activeStates.has(job.status);
  $('progress-section').hidden = !active;
  if (!active) return;
  if ($('progress-title').textContent !== job.stage) $('progress-title').textContent = job.stage;
  $('progress-subtitle').textContent = job.title;
  $('progress-subtitle').hidden = !showTitle;
  $('speech-meter').hidden = job.status === 'queued';
  const percent = speechPercent(job);
  const bar = $('speech-bar');
  bar.setAttribute('aria-label', percent === null ? job.stage : '語音辨識進度');
  if (percent === null) bar.removeAttribute('value');
  else bar.setAttribute('value', percent);
  $('speech-percent').textContent = percent === null ? (job.speech_progress === 100 ? '語音 100%' : '') : `${percent}%`;
  $('cancel').dataset.jobId = job.id;
  $('cancel').disabled = job.status === 'cancelling';
}
function setDownload(kind, job, available) {
  const link = $(`download-${kind}`); link.hidden = !available;
  if (available) link.href = `/api/jobs/${job.id}/download/${kind}`;
  else link.removeAttribute('href');
}
function showJob(job) {
  const changed = currentId !== job.id;
  currentId = job.id; view = 'result';
  $('input-section').hidden = true; $('result-section').hidden = false;
  const active = activeStates.has(job.status);
  renderProgress(job, false);
  $('result-title').textContent = job.title;
  $('result-meta').textContent = `${statusNames[job.status] || job.status}${job.duration ? ` · ${timeLabel(job.duration)}` : ''}${!active && job.speech_progress === 100 ? ' · 語音 100%' : ''}`;
  const messages = [...job.warnings];
  if (job.error) messages.unshift(job.error);
  $('warnings').hidden = !messages.length;
  $('warnings').replaceChildren(...messages.map(message => {const p = document.createElement('p'); p.textContent = message; return p;}));
  const noText = active ? '逐字稿準備中。' : job.speech_status === 'no_audio' ? '這個檔案沒有音軌。你仍可查看畫面辨識結果。' : job.speech_status === 'failed' ? '語音轉錄未完成。請查看上方訊息。' : '沒有可顯示的逐字稿。';
  $('transcript').textContent = job.text || noText;
  $('word-count').textContent = job.text ? `${job.text.replace(/\s/g,'').length.toLocaleString()} 字元` : '口述原文';
  $('copy-text').disabled = !job.text;
  $('segments').replaceChildren();
  if (!job.segments.length) $('segments').textContent = '尚無時間分段。';
  for (const segment of job.segments) {
    const row = document.createElement('div'); row.className = 'segment';
    const timestamp = document.createElement('button'); timestamp.type = 'button'; timestamp.textContent = timeLabel(segment.start);
    timestamp.setAttribute('aria-label',`播放 ${timeLabel(segment.start)} 的片段`);
    timestamp.addEventListener('click', () => {const player = $('player'); player.currentTime = segment.start; player.play().catch(() => toast('瀏覽器無法播放此格式，請下載原片查看。'));});
    const text = document.createElement('p'); text.textContent = segment.text; row.append(timestamp,text); $('segments').append(row);
  }
  renderFrames(job);
  const player = $('player');
  if (job.source_file) {
    const source = `/api/jobs/${job.id}/download/video`;
    if (player.getAttribute('src') !== source) player.src = source;
    player.hidden = false;
  } else {player.pause(); player.removeAttribute('src'); player.hidden = true;}
  setDownload('txt', job, !!job.text);
  setDownload('srt', job, !!job.text);
  setDownload('video', job, !!job.source_file);
  setDownload('frames', job, job.vision_status === 'complete');
  $('delete-job').disabled = active; $('delete-confirm').hidden = true;
  if (changed) selectTab('text');
  renderHistory();
}
function renderFrames(job) {
  $('frames').replaceChildren();
  if (!job.frames.length) {
    $('frames').textContent = job.vision_status === 'skipped' ? '這次沒有開啟畫面辨識。' : job.vision_status === 'no_video' ? '這個檔案只有音訊。' : activeStates.has(job.status) ? '畫面會在辨識後出現在這裡。' : '沒有可顯示的畫面。';
    return;
  }
  for (const frame of job.frames) {
    const figure = document.createElement('figure'); figure.className = 'frame';
    const image = document.createElement('img'); image.src = `/api/jobs/${job.id}/frames/${frame.index}`; image.alt = `影片 ${timeLabel(frame.time)} 的代表畫面`; image.loading = 'lazy';
    const caption = document.createElement('figcaption'); caption.textContent = `${timeLabel(frame.time)} · 畫面 ${frame.index + 1}`;
    const text = document.createElement('pre'); text.textContent = frame.text || '未辨識到清楚的畫面文字。';
    const labels = document.createElement('div'); labels.className = 'labels';
    for (const label of frame.labels) {const chip = document.createElement('span'); chip.className = 'label'; chip.textContent = `${label.name} · ${Math.round(label.confidence * 100)}%`; chip.title = '分類模型信心分數，不代表經過驗證的準確率'; labels.append(chip);}
    figure.append(image,caption,text,labels); $('frames').append(figure);
  }
}
function selectTab(name) {
  for (const tab of document.querySelectorAll('[role=tab]')) {
    const selected = tab.dataset.tab === name;
    tab.setAttribute('aria-selected',String(selected)); tab.tabIndex = selected ? 0 : -1;
    $(`panel-${tab.dataset.tab}`).hidden = !selected;
  }
}
function refresh({afterMutation=false} = {}) {
  if (polling) return afterMutation ? polling.then(() => refresh({afterMutation:true})) : polling;
  polling = (async () => {
    try {
      const previous = jobs.find(job => job.id === currentId);
      libraryState = await api('/api/library');
      jobs = libraryState.jobs.filter(job => !job.deleted_at);
      $('connection').textContent = '已連線';
      const current = jobs.find(job => job.id === currentId);
      if (current && view === 'result' && JSON.stringify(current) !== JSON.stringify(previous)) showJob(current);
      else if (!current && currentId && view === 'result') newJob();
      renderHistory();
    } catch { $('connection').textContent = '連線中斷，請確認 Mac 上的片語仍在執行'; }
  })().finally(() => {polling = null;});
  return polling;
}
$('source-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (submitting) return;
  const url = $('source-url').value.trim();
  if (!url && !selectedFile) { $('form-error').textContent = '先貼上影片連結，或選擇一個檔案。'; $('form-error').hidden = false; $('source-url').focus(); return; }
  if (url && selectedFile) { $('form-error').textContent = '請移除已選檔案，或清空連結，保留一種輸入。'; $('form-error').hidden = false; return; }
  submitting = true; $('submit').disabled = true; $('submit').textContent = selectedFile ? '正在傳入影片…' : '正在建立工作…'; $('form-error').hidden = true;
  try {
    let created;
    if (selectedFile) {
      const body = new FormData(); body.append('file',selectedFile);
      body.append('language',$('language').value); body.append('analyze',String($('analyze').checked));
      created = [await api('/api/jobs',{method:'POST',body})];
    } else {
      const result = await api('/api/batches',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({text:url,language:$('language').value,analyze:$('analyze').checked})});
      created = result.jobs;
    }
    // Show the accepted job before a potentially slow full-library refresh.
    showJob(jobs.find(job => job.id === created[0].id) || created[0]);
    await refresh({afterMutation:true});
    chooseFile(null); $('source-url').value = '';
    if (created.length > 1) toast(`已加入 ${created.length} 支影片，將依序處理。`);
  }
  catch (error) {$('form-error').textContent = error.message; $('form-error').hidden = false;}
  finally {submitting = false; renderHistory();}
});
$('source-url').addEventListener('input',renderIntake);
$('source-file').addEventListener('change', event => chooseFile(event.target.files[0] || null));
$('clear-file').addEventListener('click', () => chooseFile(null));
for (const name of ['dragenter','dragover']) $('drop-zone').addEventListener(name,event => {event.preventDefault(); $('drop-zone').classList.add('dragging');});
for (const name of ['dragleave','drop']) $('drop-zone').addEventListener(name,event => {event.preventDefault(); $('drop-zone').classList.remove('dragging');});
$('drop-zone').addEventListener('drop',event => {if(event.dataTransfer.files.length !== 1) return toast('一次請選擇一個檔案。'); chooseFile(event.dataTransfer.files[0]);});
for (const id of ['new-job','another']) $(id).addEventListener('click',newJob);
$('cancel').addEventListener('click',async () => {try {await api(`/api/jobs/${$('cancel').dataset.jobId}/cancel`,{method:'POST'}); await refresh();} catch(error){toast(error.message);}});
$('copy-text').addEventListener('click',async () => {try {await navigator.clipboard.writeText($('transcript').textContent); toast('全文已複製。');} catch {toast('無法存取剪貼簿，請選取文字複製，或下載 TXT。');}});
for (const tab of document.querySelectorAll('[role=tab]')) {
  tab.addEventListener('click',() => selectTab(tab.dataset.tab));
  tab.addEventListener('keydown',event => {
    const keys = ['ArrowRight','ArrowLeft','Home','End']; if(!keys.includes(event.key)) return;
    event.preventDefault(); const tabs = [...document.querySelectorAll('[role=tab]')]; const i = tabs.indexOf(tab);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length-1 : (i + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
    selectTab(tabs[next].dataset.tab); tabs[next].focus();
  });
}
$('delete-job').addEventListener('click',() => {$('delete-confirm').hidden = false; $('confirm-delete').focus();});
$('keep-job').addEventListener('click',() => {$('delete-confirm').hidden = true; $('delete-job').focus();});
$('confirm-delete').addEventListener('click',async () => {try {await api(`/api/jobs/${currentId}`,{method:'DELETE'}); await refresh({afterMutation:true}); newJob(); toast('已移到回收筒，可從左側還原。');} catch(error){toast(error.message);}});
async function start() {
  if (matchMedia('(max-width:650px)').matches) $('history-details').open = false;
  try {
    const config = await api('/api/config'); token = config.token; maxBatchLinks = config.max_batch_links || 20;
    if (!config.model_ready) {$('form-error').textContent = '語音模型尚未準備好。請先執行專案內的 scripts/setup.sh。'; $('form-error').hidden = false;}
    await refresh();
    const active = jobs.find(job => activeStates.has(job.status)); if(active) showJob(active);
  } catch {$('connection').textContent = '無法連接，請重新開啟片語。';}
  setInterval(refresh,2000);
}
const libraryPanel = new LibraryPanel({api, openJob:showJob, changed:() => refresh({afterMutation:true}), notify:toast});
start();
