'use strict';

class LibraryPanel {
  constructor({api, openJob, changed, notify}) {
    this.api = api; this.openJob = openJob; this.changed = changed; this.notify = notify;
    this.state = {jobs:[], groups:[]}; this.selected = new Set(); this.managing = false;
    this.query = ''; this.filter = 'all'; this.status = 'all'; this.key = ''; this.busy = false;
    this.element = id => document.getElementById(id);
    const el = this.element;
    el('history-search').addEventListener('input', event => {this.query = event.target.value; this.selected.clear(); this.render();});
    el('history-filter').addEventListener('change', event => {this.filter = event.target.value; this.selected.clear(); this.render();});
    el('history-status').addEventListener('change', event => {this.status = event.target.value; this.selected.clear(); this.render();});
    el('manage-history').addEventListener('click', () => {this.managing = !this.managing; this.selected.clear(); this.render();});
    el('select-visible').addEventListener('change', event => {
      for (const job of this.visible().filter(job => !this.active(job))) {
        if (event.target.checked) this.selected.add(job.id); else this.selected.delete(job.id);
      }
      for (const checkbox of el('history').querySelectorAll('input[type=checkbox]')) checkbox.checked = this.selected.has(checkbox.value);
      this.renderSelection();
    });
    el('create-group').addEventListener('click', () => this.groupDialog());
    el('rename-group').addEventListener('click', () => this.groupDialog(this.state.groups.find(group => group.id === this.filter)));
    el('remove-group').addEventListener('click', () => {
      const group = this.state.groups.find(group => group.id === this.filter);
      if (!group) return;
      this.dialog({title:'移除分組', description:`移除「${group.name}」標記；影片與其他分組歸屬都會保留。`, confirm:'移除分組', action:async () => {
        await this.api(`/api/groups/${group.id}`, {method:'DELETE'}); this.filter = 'all';
      }});
    });
    el('move-selected').addEventListener('click', () => this.moveDialog([...this.selected]));
    el('remove-selected-groups').addEventListener('click', () => this.moveDialog([...this.selected], true));
    el('trash-selected').addEventListener('click', () => this.trashDialog([...this.selected]));
    el('restore-selected').addEventListener('click', () => this.restore([...this.selected]));
    el('library-dialog-cancel').addEventListener('click', () => el('library-dialog').close());
    el('library-dialog').addEventListener('keydown', event => {
      if (event.key === 'Escape') el('library-dialog').close();
    });
    el('library-dialog').addEventListener('close', () => {
      const target = this.returnFocus?.isConnected ? this.returnFocus : el('manage-history');
      target.focus();
    });
    el('library-dialog-form').addEventListener('submit', async event => {
      event.preventDefault();
      if (this.busy) return;
      if (!el('library-name').disabled) {
        el('library-name').value = el('library-name').value.trim();
        if (!el('library-dialog-form').reportValidity()) return;
      }
      const action = this.pendingAction;
      this.busy = true; el('library-dialog-submit').disabled = true;
      el('library-dialog-error').hidden = true;
      try {
        await action(); this.selected.clear(); await this.changed();
        el('library-dialog').close(); this.notify('已儲存管理變更。');
      } catch (error) {
        el('library-dialog-error').textContent = error.message; el('library-dialog-error').hidden = false;
      } finally {this.busy = false; el('library-dialog-submit').disabled = false; this.render();}
    });
  }

  active(job) {return ['uploading','queued','running','cancelling'].includes(job.status);}

  memberships(job) {return job.group_ids ?? (job.group_id ? [job.group_id] : []);}

  visible() {
    const query = this.query.trim().toLocaleLowerCase();
    return this.state.jobs.filter(job => {
      if (this.filter === 'trash' ? !job.deleted_at : job.deleted_at) return false;
      if (this.filter === 'ungrouped' && this.memberships(job).length) return false;
      if (!['all','trash','ungrouped'].includes(this.filter) && !this.memberships(job).includes(this.filter)) return false;
      if (this.status === 'active' ? !this.active(job) : this.status === 'failed' ? !['failed','interrupted'].includes(job.status) : this.status !== 'all' && job.status !== this.status) return false;
      return !query || job.title.toLocaleLowerCase().includes(query);
    });
  }

  update(state, currentId) {
    this.state = state; this.currentId = currentId;
    if (!['all','trash','ungrouped'].includes(this.filter) && !state.groups.some(group => group.id === this.filter)) this.filter = 'all';
    const available = new Set(this.visible().filter(job => !this.active(job)).map(job => job.id));
    for (const id of this.selected) if (!available.has(id)) this.selected.delete(id);
    this.render();
  }

  render() {
    const el = this.element;
    const groupsKey = JSON.stringify(this.state.groups.map(group => [group.id,group.name,this.state.jobs.filter(job => !job.deleted_at && this.memberships(job).includes(group.id)).length]));
    const counts = [this.state.jobs.filter(job => !job.deleted_at).length, this.state.jobs.filter(job => !job.deleted_at && !this.memberships(job).length).length, this.state.jobs.filter(job => job.deleted_at).length];
    const optionsKey = JSON.stringify([groupsKey, counts]);
    if (this.optionsKey !== optionsKey) {
      this.optionsKey = optionsKey;
      const option = (value, text) => {const node = document.createElement('option'); node.value = value; node.textContent = text; return node;};
      el('history-filter').replaceChildren(option('all',`全部影片（${counts[0]}）`), option('ungrouped',`未分組（${counts[1]}）`), ...this.state.groups.map(group => option(group.id,`${group.name}（${this.state.jobs.filter(job => !job.deleted_at && this.memberships(job).includes(group.id)).length}）`)), option('trash',`回收筒（${counts[2]}）`));
    }
    el('history-filter').value = this.filter;
    el('history-count').textContent = counts[0];
    el('group-actions').hidden = ['all','trash','ungrouped'].includes(this.filter);
    el('library-hint').hidden = this.filter !== 'trash';
    el('history-batch').hidden = !this.managing;
    el('manage-history').textContent = this.managing ? '完成管理' : '管理';
    el('manage-history').setAttribute('aria-expanded',String(this.managing));
    const visible = this.visible();
    const key = JSON.stringify([this.currentId,this.managing,this.query,this.filter,this.status,this.busy,groupsKey,visible.map(job => [job.id,job.title,job.status,this.memberships(job),job.deleted_at])]);
    if (key !== this.key) {
      this.key = key;
      const focus = el('history').contains(document.activeElement) ? document.activeElement.id : null;
      el('history').replaceChildren();
      if (!visible.length) {
        const empty = document.createElement('p'); empty.className = 'history-empty';
        empty.textContent = this.query || this.status !== 'all' ? '沒有符合條件的影片。' : this.filter === 'trash' ? '回收筒是空的。' : '這裡還沒有影片。';
        el('history').append(empty);
      }
      for (const job of visible) {
        const row = document.createElement('div'); row.className = 'history-row';
        if (this.managing) {
          const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.value = job.id;
          checkbox.id = `select-${job.id}`; checkbox.checked = this.selected.has(job.id); checkbox.disabled = this.busy || this.active(job);
          checkbox.setAttribute('aria-label',`選取「${job.title}」`);
          checkbox.addEventListener('change', () => {if (checkbox.checked) this.selected.add(job.id); else this.selected.delete(job.id); this.renderSelection();});
          const label = document.createElement('label'); label.className = 'history-select';
          label.append(checkbox); row.append(label);
        }
        const button = document.createElement('button'); button.type = 'button'; button.id = `open-${job.id}`;
        button.className = `history-item${this.currentId === job.id ? ' active' : ''}`; button.title = job.title;
        if (this.currentId === job.id) button.setAttribute('aria-current','true');
        const title = document.createElement('strong'); title.textContent = job.title;
        const detail = document.createElement('small');
        const status = {complete:'已完成',partial:'部分完成',failed:'未完成',interrupted:'已中斷',cancelled:'已取消'}[job.status] || '處理中';
        detail.textContent = `${job.deleted_at ? '回收筒' : status} · ${new Date(job.created_at).toLocaleDateString('zh-Hant',{month:'numeric',day:'numeric'})}`;
        button.append(title,detail);
        const groupNames = this.state.groups.filter(group => this.memberships(job).includes(group.id)).map(group => group.name);
        if (groupNames.length) {
          const groups = document.createElement('small'); groups.className = 'history-groups';
          groups.textContent = groupNames.join('、'); groups.title = groups.textContent; button.append(groups);
        }
        button.addEventListener('click', () => job.deleted_at ? this.restore([job.id]) : this.openJob(job));
        if (job.deleted_at) button.setAttribute('aria-label',`還原「${job.title}」`);
        row.append(button);
        const action = document.createElement('button'); action.type = 'button'; action.className = 'history-action';
        action.id = `edit-${job.id}`; action.textContent = job.deleted_at ? '還原' : '⋯';
        action.setAttribute('aria-label',`${job.deleted_at ? '還原影片' : '管理影片'}「${job.title}」`);
        action.disabled = this.busy || this.active(job);
        action.addEventListener('click', () => job.deleted_at ? this.restore([job.id]) : this.jobDialog(job));
        row.append(action); el('history').append(row);
      }
      if (focus) document.getElementById(focus)?.focus();
    }
    this.renderSelection();
  }

  renderSelection() {
    const el = this.element;
    const selectable = this.visible().filter(job => !this.active(job));
    el('selection-count').textContent = `已選 ${this.selected.size} 筆`;
    el('select-visible').checked = selectable.length > 0 && selectable.every(job => this.selected.has(job.id));
    el('select-visible').indeterminate = this.selected.size > 0 && !el('select-visible').checked;
    el('select-visible').disabled = this.busy || !selectable.length;
    for (const id of ['move-selected','remove-selected-groups','trash-selected','restore-selected']) el(id).disabled = this.busy || !this.selected.size;
    el('move-selected').hidden = el('remove-selected-groups').hidden = el('trash-selected').hidden = this.filter === 'trash';
    el('restore-selected').hidden = this.filter !== 'trash';
  }

  dialog({title, description, name, maxLength=200, groupIds, confirm='儲存', action}) {
    if (this.busy) return;
    const el = this.element;
    this.returnFocus = document.activeElement; this.pendingAction = action;
    el('library-dialog-title').textContent = title; el('library-dialog-description').textContent = description;
    el('library-name-field').hidden = name === undefined;
    el('library-name').required = name !== undefined; el('library-name').disabled = name === undefined;
    el('library-name').value = name ?? ''; el('library-name').maxLength = maxLength;
    el('library-group-field').hidden = groupIds === undefined;
    el('library-group-field').disabled = groupIds === undefined;
    el('library-groups').replaceChildren();
    for (const group of this.state.groups) {
      const label = document.createElement('label'); label.className = 'group-choice';
      const checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.value = group.id;
      checkbox.checked = (groupIds || []).includes(group.id);
      const text = document.createElement('span'); text.textContent = group.name;
      label.append(checkbox,text); el('library-groups').append(label);
    }
    if (!this.state.groups.length) {
      const empty = document.createElement('p'); empty.className = 'muted'; empty.textContent = '尚無分組，可先關閉並按左側「＋分組」。'; el('library-groups').append(empty);
    }
    el('library-dialog-submit').textContent = confirm; el('library-dialog-error').hidden = true;
    el('library-dialog').showModal();
    (name !== undefined ? el('library-name') : groupIds !== undefined ? el('library-groups').querySelector('input') || el('library-dialog-cancel') : el('library-dialog-cancel')).focus();
  }

  checkedGroups() {return [...this.element('library-groups').querySelectorAll('input:checked')].map(input => input.value);}

  groupDialog(group) {
    this.dialog({title:group ? '分組改名' : '建立分組', description:'分組只整理影片，不會更動原片或逐字稿。', name:group?.name ?? '', maxLength:60, action:async () => {
      await this.api(group ? `/api/groups/${group.id}` : '/api/groups', {method:group ? 'PATCH' : 'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:this.element('library-name').value})});
    }});
  }

  jobDialog(job) {
    this.dialog({title:'管理影片', description:'可同時勾選多個分組；取消某組只會移除該分類，全不勾選則為未分組。原片與逐字稿不變。', name:job.title, groupIds:this.memberships(job), action:async () => {
      await this.api(`/api/jobs/${job.id}`, {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({title:this.element('library-name').value,group_ids:this.checkedGroups()})});
    }});
  }

  batch(ids, action, groupIds) {
    return this.api('/api/library/jobs', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids,action,...(groupIds === undefined ? {} : {group_ids:groupIds})})});
  }

  moveDialog(ids, remove=false) {
    if (!ids.length) return;
    if (!this.state.groups.length) return this.notify('請先按「＋分組」建立分類。');
    this.dialog({title:remove ? '移出分組' : '加入分組', description:remove ? `從 ${ids.length} 筆影片取消勾選的分類；其他分組與影片都會保留。` : `將 ${ids.length} 筆影片加入勾選的分組，保留每支影片原有分類。`, groupIds:[], action:() => this.batch(ids,remove ? 'remove_groups' : 'add_groups',this.checkedGroups())});
  }

  trashDialog(ids) {
    if (!ids.length) return;
    this.dialog({title:'移到回收筒', description:`將 ${ids.length} 筆影片移到回收筒。檔案及文字會保留，可隨時還原。`, confirm:'移到回收筒', action:() => this.batch(ids,'trash')});
  }

  async restore(ids) {
    if (this.busy || !ids.length) return;
    this.busy = true; this.render();
    try {await this.batch(ids,'restore'); this.selected.clear(); await this.changed(); this.notify('已還原影片。'); this.element('history-filter').focus();}
    catch (error) {this.notify(error.message);}
    finally {this.busy = false; this.render();}
  }
}
