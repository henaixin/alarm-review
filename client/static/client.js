const state = {items: [], itemsById: new Map(), selected: new Set(), page: 1, pageSize: 50,
  total: 0, candidateTotal: 0, totalPages: 0, hasNext: false, truncated: false};
const $ = id => document.getElementById(id);
let requestSequence = 0;

function populateOptions(selectId, values, emptyLabel) {
  const select = $(selectId);
  const selected = select.value;
  select.replaceChildren(new Option(emptyLabel, ''));
  (values || []).forEach(value => select.append(new Option(value.name, value.id)));
  if ([...select.options].some(option => option.value === selected)) select.value = selected;
}

async function loadOptions() {
  const response = await fetch('/api/options');
  if (!response.ok) throw new Error('options failed');
  const data = await response.json();
  populateOptions('camera', data.cameras, '全部摄像头');
  populateOptions('algorithm', data.algorithms, '全部算法');
  populateOptions('task', data.tasks, '全部任务');
}

function query() {
  const params = new URLSearchParams({current: state.page, page_size: state.pageSize});
  [['start_date', 'start-date'], ['end_date', 'end-date'], ['camera_id', 'camera'],
   ['algorithm_id', 'algorithm'], ['task_id', 'task'], ['alert_type', 'alert-type'],
   ['degree', 'degree'], ['handle_status', 'handle-status'], ['archived', 'archived'],
   ['human_review', 'human-review']].forEach(([key, id]) => {
    if ($(id).value) params.set(key, $(id).value.replace('T', ' '));
  });
  return params;
}

function refreshSummary() {
  $('summary').textContent = '共 ' + state.total + ' 条，第 ' + state.page + ' 页';
  $('selected').textContent = '已选择 ' + state.selected.size + ' 条';
  $('batch').disabled = !state.selected.size;
  $('previous-page').disabled = state.page === 1;
  $('next-page').disabled = !state.hasNext;
  $('page-number').value = state.page;
  $('page-number').max = Math.max(state.totalPages, 1);
  $('page-size').value = state.pageSize;
  $('page-status').textContent = '第 ' + state.page + ' 页，共 ' + Math.max(state.totalPages, 1) + ' 页';
  $('query-notice').hidden = !state.truncated;
  $('query-notice').textContent = state.truncated
    ? '匹配结果超过 10,000 条候选上限，仅加载前 ' + state.candidateTotal + ' 条，请缩小筛选范围。'
    : '';
}

function algorithmLabel(algorithm) {
  if (!algorithm) return '';
  const id = algorithm.id || '';
  const name = algorithm.name || '';
  if (!id) return name;
  if (!name) return id;
  return name.startsWith(id + ':') ? name : id + ':' + name;
}

function showDetail(item) {
  if (!item) return;
  $('detail-title').textContent = item.alert_type || '告警详情';
  $('detail-meta').textContent = (item.created_at || '未知时间') + ' · '
    + (item.camera?.name || '未知摄像头') + ' · ' + (algorithmLabel(item.algorithm) || '未知算法');
  $('detail-workbench').href = '/workbench?alarm_id=' + encodeURIComponent(item.alarm_id);
  const image = $('detail-image');
  const error = $('detail-image-error');
  image.hidden = !item.image_available;
  error.hidden = true;
  image.onload = () => { error.hidden = true; };
  image.onerror = () => { image.hidden = true; error.hidden = false; };
  if (item.image_available) image.src = '/api/alarms/' + encodeURIComponent(item.alarm_id) + '/image';
  $('detail-dialog').showModal();
}

function render() {
  const rows = $('rows');
  rows.replaceChildren(...state.items.map(item => {
    const tr = document.createElement('tr');
    const checked = state.selected.has(item.alarm_id);
    const addCell = (value, className = '') => {
      const cell = document.createElement('td');
      cell.textContent = value;
      if (className) cell.className = className;
      tr.append(cell);
    };
    const selectCell = document.createElement('td');
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.dataset.id = item.alarm_id;
    checkbox.checked = checked;
    selectCell.append(checkbox);
    tr.append(selectCell);
    addCell(item.created_at || '');
    addCell(item.camera?.name || '');
    addCell(algorithmLabel(item.algorithm));
    addCell(item.alert_type || '');
    const degreeCell = document.createElement('td');
    const degreeTag = document.createElement('span');
    degreeTag.className = 'tag';
    degreeTag.textContent = '等级 ' + (item.platform_status?.degree ?? '—');
    degreeCell.append(degreeTag);
    tr.append(degreeCell);
    const reviewCell = document.createElement('td');
    const reviewTag = document.createElement('span');
    reviewTag.className = 'tag';
    reviewTag.textContent = item.local_status?.human_review === 'pending' ? '待复核' : '已完成';
    reviewCell.append(reviewTag);
    tr.append(reviewCell);
    const actionCell = document.createElement('td');
    const detailButton = document.createElement('button');
    detailButton.className = 'muted';
    detailButton.dataset.detail = item.alarm_id;
    detailButton.textContent = '查看';
    actionCell.append(detailButton);
    tr.append(actionCell);
    return tr;
  }));
  $('loading').hidden = true;
  $('empty').hidden = state.items.length !== 0;
  $('table-wrap').hidden = !state.items.length;
  refreshSummary();
  rows.querySelectorAll('input[data-id]').forEach(input => {
    input.onchange = () => {
      input.checked ? state.selected.add(input.dataset.id) : state.selected.delete(input.dataset.id);
      refreshSummary();
    };
  });
  rows.querySelectorAll('button[data-detail]').forEach(button => {
    button.onclick = () => showDetail(state.items.find(item => item.alarm_id === button.dataset.detail));
  });
  $('select-all').checked = state.items.length > 0
    && state.items.every(item => state.selected.has(item.alarm_id));
}

async function load(resetSelection = false) {
  const sequence = ++requestSequence;
  $('loading').hidden = false;
  $('empty').hidden = true;
  $('error').hidden = true;
  try {
    const response = await fetch('/api/alarms?' + query());
    if (!response.ok) throw new Error('query failed');
    const data = await response.json();
    if (sequence !== requestSequence) return;
    state.items = data.items || [];
    state.items.forEach(item => state.itemsById.set(item.alarm_id, item));
    state.total = data.total || 0;
    state.candidateTotal = data.candidate_total || state.items.length;
    state.totalPages = data.total_pages || 0;
    state.page = data.page || state.page;
    state.pageSize = data.page_size || state.pageSize;
    state.hasNext = Boolean(data.has_next);
    state.truncated = Boolean(data.truncated);
    if (resetSelection) {
      state.selected.clear();
      state.itemsById.clear();
      state.items.forEach(item => state.itemsById.set(item.alarm_id, item));
    }
    render();
  } catch (error) {
    $('loading').hidden = true;
    $('error').hidden = false;
    $('summary').textContent = '查询失败';
  }
}

async function createBatch() {
  if (!state.selected.size) return;
  const name = '告警批次 ' + new Date().toLocaleString();
  const alarms = [...state.selected].map(alarmId => state.itemsById.get(alarmId)).filter(Boolean);
  const created = await fetch('/api/batches', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name})});
  if (!created.ok) throw new Error('batch create failed');
  const batch = await created.json();
  const added = await fetch('/api/batches/' + batch.batch_id + '/items', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({alarms})});
  if (!added.ok) throw new Error('batch add failed');
  window.location.href = '/workbench?batch_id=' + encodeURIComponent(batch.batch_id);
}

$('search').onclick = () => { state.page = 1; load(true); };
$('previous-page').onclick = () => { if (state.page > 1) { state.page -= 1; load(); } };
$('next-page').onclick = () => { if (state.hasNext) { state.page += 1; load(); } };
$('go-page').onclick = () => {
  const page = Number.parseInt($('page-number').value, 10);
  if (Number.isInteger(page)) {
    state.page = Math.max(1, Math.min(page, Math.max(state.totalPages, 1)));
    load();
  }
};
$('page-number').onkeydown = event => { if (event.key === 'Enter') $('go-page').click(); };
$('page-size').onchange = () => {
  state.pageSize = Number.parseInt($('page-size').value, 10);
  state.page = 1;
  load();
};
$('select-page').onclick = () => { state.items.forEach(item => state.selected.add(item.alarm_id)); render(); };
$('clear-selection').onclick = () => { state.selected.clear(); render(); };
$('select-all').onchange = () => {
  state.items.forEach(item => $('select-all').checked
    ? state.selected.add(item.alarm_id) : state.selected.delete(item.alarm_id));
  render();
};
$('batch').onclick = () => createBatch().catch(() => {
  $('error').hidden = false;
  $('error').textContent = '复核批次创建失败，请重试';
});
$('detail-close').onclick = () => $('detail-dialog').close();

const settingsDialog = $('settings-dialog');
$('settings').onclick = async () => {
  const response = await fetch('/api/config');
  const data = await response.json();
  $('config-provider').value = data.provider || 'typesafe';
  const providers = data.providers || {};
  for (const [name, ids] of Object.entries({
    typesafe: ['config-typesafe-model', 'config-typesafe-endpoint'],
    alibaba: ['config-alibaba-model', 'config-alibaba-endpoint']
  })) {
    const provider = providers[name] || {};
    $(ids[0]).value = provider.model || $(ids[0]).value;
    $(ids[1]).value = provider.endpoint || $(ids[1]).value;
  }
  $('config-message').textContent = data.configured ? '已配置，可更新连接' : '尚未配置连接';
  settingsDialog.showModal();
};
$('settings-form').onsubmit = async event => {
  event.preventDefault();
  const response = await fetch('/api/config', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      base_url: $('config-url').value, username: $('config-user').value,
      password: $('config-password').value, provider: $('config-provider').value,
      providers: {
        typesafe: {api_key: $('config-typesafe-key').value,
          model: $('config-typesafe-model').value, endpoint: $('config-typesafe-endpoint').value},
        alibaba: {api_key: $('config-alibaba-key').value,
          model: $('config-alibaba-model').value, endpoint: $('config-alibaba-endpoint').value}
      }
    })});
  const result = await response.json().catch(() => ({}));
  $('config-message').textContent = response.ok
    ? (result.configured ? '已保存，正在连接' : '已保存，但当前 Provider 未配置 Key')
    : (result.detail || '保存失败');
  if (response.ok) { settingsDialog.close(); state.page = 1; loadOptions().catch(() => {}); load(true); }
};
loadOptions().catch(() => {});
load(true);
