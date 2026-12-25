const state = {
  items: [],
  current: null,
  selectedAlarmId: null,
  batchStatus: null,
  pollGeneration: 0,
  selectionRevision: 0,
};

const $ = id => document.getElementById(id);
const labels = {positive: '正报', negative: '误报', uncertain: '存疑'};
const analysisLabels = {
  queued: '排队中', running: '分析中', completed: '已完成', failed: '失败', failed_final: '最终失败',
};
const queueLabels = {
  queued: '排队中', retrying: '等待重试', running: '分析中', completed: '已完成',
  failed_final: '最终失败', failed: '失败', ai_completed: 'AI 分析完成', cancelled: '已取消',
  cancelling: '取消中', not_queued: '未入队',
};
const humanReviewLabels = {pending: '待复核', completed: '已复核'};
const syncLabels = {
  pending: '待同步', syncing: '同步中', failed: '同步失败', synced: '已同步',
  not_required: '无需同步', not_started: '未同步',
};
const initialParams = new URLSearchParams(window.location.search);
const initialAlarmId = initialParams.get('alarm_id');
let initialSelectionPending = true;
let hasLoaded = false;

function humanReviewStatus(item) {
  return item.local_status?.human_review || (item.review?.verdict ? 'completed' : 'pending');
}

function isUnfinished(item) {
  return humanReviewStatus(item) !== 'completed';
}

function syncStatus(item) {
  return syncLabels[item.crip_sync_status] || item.crip_sync_status || '未同步';
}

function selectedItem() {
  return state.items.find(item => item.alarm_id === state.selectedAlarmId) || state.current;
}

function queueOptionId(alarmId) {
  return 'queue-option-' + encodeURIComponent(alarmId);
}

function queueButtonId(alarmId) {
  return 'queue-button-' + encodeURIComponent(alarmId);
}

function replaceItem(alarmId, update) {
  const index = state.items.findIndex(item => item.alarm_id === alarmId);
  if (index < 0) return null;
  const previous = state.items[index];
  const next = typeof update === 'function' ? update(previous) : {...previous, ...update};
  state.items[index] = next;
  if (state.selectedAlarmId === alarmId) state.current = next;
  return next;
}

function findNextUnfinished(items, previousAlarmId, previousItems = items) {
  if (!items.length) return null;
  const previousIndex = previousItems.findIndex(item => item.alarm_id === previousAlarmId);
  const remainingIds = new Set(items.map(item => item.alarm_id));
  const followingAlarmIds = previousIndex < 0
    ? []
    : previousItems.slice(previousIndex + 1).map(item => item.alarm_id);
  const nextFollowingId = followingAlarmIds.find(alarmId => remainingIds.has(alarmId));
  const start = nextFollowingId === undefined
    ? 0
    : items.findIndex(item => item.alarm_id === nextFollowingId);
  const ordered = [...items.slice(start), ...items.slice(0, start)];
  return ordered.find(isUnfinished) || null;
}

function renderQueue() {
  const focusedAlarmId = document.activeElement?.dataset?.alarmId || null;
  const focusAlarmId = focusedAlarmId
    ? (focusedAlarmId === state.selectedAlarmId ? focusedAlarmId : state.selectedAlarmId)
    : null;
  $('queue-count').textContent = state.items.length + ' 条';
  $('queue').replaceChildren(...state.items.map(item => {
    const selected = state.selectedAlarmId === item.alarm_id;
    const li = document.createElement('li');
    const button = document.createElement('button');
    const selection = document.createElement('span');
    const details = document.createElement('span');
    li.className = 'queue-entry';
    li.id = queueOptionId(item.alarm_id);
    li.setAttribute('role', 'option');
    li.setAttribute('aria-selected', String(selected));
    button.id = queueButtonId(item.alarm_id);
    button.dataset.alarmId = item.alarm_id;
    button.className = selected ? 'queue-item active' : 'queue-item';
    selection.className = 'queue-item-selection';
    selection.textContent = selected ? '当前选中' : '';
    details.className = 'queue-item-details';
    details.textContent = (item.alert_type || '告警') + ' · ' + (item.camera?.name || '未知摄像头') + '\n'
      + (analysisLabels[item.ai_status] || item.ai_status || '排队中') + ' · '
      + (queueLabels[item.queue_status] || item.queue_status || '—') + ' · 人工 '
      + (humanReviewLabels[humanReviewStatus(item)] || humanReviewStatus(item)) + ' · CRIP '
      + syncStatus(item) + ' · ' + (item.created_at || '');
    button.append(selection, details);
    button.onclick = () => select(item.alarm_id);
    li.append(button);
    return li;
  }));
  const selected = state.items.find(item => item.alarm_id === state.selectedAlarmId);
  $('queue').setAttribute('aria-activedescendant', selected ? queueOptionId(selected.alarm_id) : '');
  if (focusAlarmId) {
    document.getElementById(queueButtonId(focusAlarmId))?.focus({preventScroll: true});
  }
  $('batch-status').textContent = state.batchStatus || '未入队';
  $('queue-loading').hidden = true;
}

function renderCurrent(item, {preserveNote = false} = {}) {
  if (!item) {
    $('alarm-title').textContent = '选择告警';
    $('alarm-time').textContent = '';
    $('camera-name').textContent = '—';
    $('algorithm-name').textContent = '—';
    $('alert-type').textContent = '—';
    $('review-note').value = '';
    $('analyze').disabled = true;
    $('alarm-image').hidden = true;
    $('no-image').hidden = false;
    $('analysis-status').textContent = '未分析';
    $('queue-status').textContent = '—';
    $('human-review-status').textContent = '待复核';
    $('crip-sync-status').textContent = '未同步';
    $('crip-sync-error').textContent = '';
    $('retry-sync').hidden = true;
    $('ai-summary').textContent = '尚未运行 AI 分析';
    $('ai-reason').textContent = '';
    return;
  }
  $('alarm-title').textContent = item.alert_type || '告警';
  $('alarm-time').textContent = item.created_at || '';
  $('camera-name').textContent = item.camera?.name || '—';
  $('algorithm-name').textContent = item.algorithm?.name || '—';
  $('alert-type').textContent = item.alert_type || '—';
  if (!preserveNote) $('review-note').value = item.review?.note || '';
  $('analyze').disabled = false;
  const image = $('alarm-image');
  image.hidden = !item.image_available;
  $('no-image').hidden = Boolean(item.image_available);
  if (item.image_available) image.src = '/api/alarms/' + encodeURIComponent(item.alarm_id) + '/image';
  $('analysis-status').textContent = analysisLabels[item.ai_status] || item.ai_status || '排队中';
  $('queue-status').textContent = queueLabels[item.queue_status] || item.queue_status || '—';
  const localReviewStatus = humanReviewStatus(item);
  $('human-review-status').textContent = humanReviewLabels[localReviewStatus] || localReviewStatus;
  $('crip-sync-status').textContent = syncStatus(item);
  $('crip-sync-error').textContent = item.crip_sync_error || '';
  $('retry-sync').hidden = !['failed', 'pending'].includes(item.crip_sync_status);
  $('ai-summary').textContent = item.ai?.verdict
    ? '判断为' + (labels[item.ai.verdict] || item.ai.verdict)
    : (item.ai_error || '尚未运行 AI 分析');
  $('ai-reason').textContent = item.ai?.confidence == null
    ? '人工复核状态：' + (humanReviewLabels[localReviewStatus] || localReviewStatus)
    : '置信度 ' + (item.ai.confidence * 100).toFixed(1) + '% · 人工复核状态：'
      + (humanReviewLabels[localReviewStatus] || localReviewStatus);
}

function select(alarmId, {userInitiated = true, preserveNote = false} = {}) {
  const item = state.items.find(candidate => candidate.alarm_id === alarmId);
  if (!item) return;
  if (userInitiated) state.selectionRevision += 1;
  state.selectedAlarmId = item.alarm_id;
  state.current = item;
  renderCurrent(item, {preserveNote});
  renderQueue();
}

function clearSelection() {
  state.selectedAlarmId = null;
  state.current = null;
  renderCurrent(null);
  renderQueue();
}

function applyPoll(data) {
  const previousItems = state.items;
  const previousAlarmId = state.selectedAlarmId;
  state.items = Array.isArray(data.items) ? data.items : [];
  state.batchStatus = data.batch_status;

  if (initialSelectionPending) {
    initialSelectionPending = false;
    const requested = state.items.find(item => item.alarm_id === initialAlarmId);
    const first = requested || findNextUnfinished(state.items, null) || state.items[0];
    if (first) select(first.alarm_id, {userInitiated: false});
    else clearSelection();
    return;
  }

  const current = state.items.find(item => item.alarm_id === previousAlarmId);
  if (current && isUnfinished(current)) {
    select(current.alarm_id, {userInitiated: false, preserveNote: true});
    return;
  }
  const next = findNextUnfinished(state.items, previousAlarmId, previousItems);
  if (next) {
    select(next.alarm_id, {userInitiated: false});
    return;
  }
  if (current) {
    select(current.alarm_id, {userInitiated: false, preserveNote: true});
    return;
  }
  if (state.items.length) {
    select(state.items[0].alarm_id, {userInitiated: false});
    return;
  }
  clearSelection();
}

async function loadProvider() {
  try {
    const response = await fetch('/api/config');
    if (!response.ok) return;
    const config = await response.json();
    const saved = config.providers?.[config.provider];
    $('saved-provider').textContent = saved?.configured
      ? 'Provider：' + config.provider + ' · 模型：' + saved.model
      : 'Provider：未配置';
  } catch (error) {
    // Provider status is supplementary and should not block the workbench.
  }
}

async function loadWorkbench() {
  const requestGeneration = ++state.pollGeneration;
  const requestSelectionRevision = state.selectionRevision;
  try {
    const response = await fetch('/api/review-workbench?' + initialParams);
    if (!response.ok) throw new Error('load failed');
    const data = await response.json();
    if (requestGeneration !== state.pollGeneration
      || requestSelectionRevision !== state.selectionRevision) return;
    applyPoll(data);
    hasLoaded = true;
  } catch (error) {
    if (!hasLoaded && requestGeneration === state.pollGeneration) {
      $('queue-loading').hidden = true;
      $('workbench-error').hidden = false;
    }
  }
}

async function analyze() {
  const item = selectedItem();
  if (!item) return;
  const alarmId = item.alarm_id;
  const selectionRevision = state.selectionRevision;
  replaceItem(alarmId, previous => ({...previous, ai_status: 'running', ai_error: null}));
  if (state.selectedAlarmId === alarmId) renderCurrent(selectedItem(), {preserveNote: true});
  try {
    const response = await fetch('/api/alarms/' + encodeURIComponent(alarmId) + '/analyze', {method: 'POST'});
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      replaceItem(alarmId, previous => ({
        ...previous,
        ai_status: 'failed',
        ai_error: body.detail || 'AI 分析失败',
        queue_status: 'failed',
      }));
    } else {
      const result = await response.json();
      replaceItem(alarmId, previous => ({
        ...previous,
        ai: result.result || null,
        ai_status: result.status || 'completed',
        ai_error: null,
        queue_status: 'ai_completed',
      }));
    }
  } catch (error) {
    replaceItem(alarmId, previous => ({
      ...previous,
      ai_status: 'failed',
      ai_error: 'AI 分析失败',
      queue_status: 'failed',
    }));
  }
  if (state.selectedAlarmId === alarmId && state.selectionRevision === selectionRevision) {
    renderCurrent(selectedItem(), {preserveNote: true});
  }
  renderQueue();
}

async function save(verdict) {
  const item = selectedItem();
  if (!item) return;
  const alarmId = item.alarm_id;
  const selectionRevision = state.selectionRevision;
  const note = $('review-note').value;
  try {
    const response = await fetch('/api/alarms/' + encodeURIComponent(alarmId) + '/review', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({verdict, note}),
    });
    if (!response.ok) throw new Error('save failed');
    const review = await response.json();
    const updated = replaceItem(alarmId, previous => ({
      ...previous,
      review,
      local_status: {...previous.local_status, human_review: 'completed'},
      crip_sync_status: review.sync?.status || previous.crip_sync_status || 'pending',
      crip_sync_error: review.sync?.error || null,
    }));
    if (state.selectedAlarmId !== alarmId || state.selectionRevision !== selectionRevision) {
      renderQueue();
      return;
    }
    $('save-status').textContent = '已保存' + labels[verdict] + '结果';
    state.selectionRevision += 1;
    const next = findNextUnfinished(state.items, alarmId);
    if (next) select(next.alarm_id, {userInitiated: false});
    else renderCurrent(updated, {preserveNote: false});
    renderQueue();
  } catch (error) {
    if (state.selectedAlarmId === alarmId && state.selectionRevision === selectionRevision) {
      $('save-status').textContent = '保存失败';
    }
  }
}

async function retrySync() {
  const item = selectedItem();
  if (!item) return;
  const alarmId = item.alarm_id;
  const selectionRevision = state.selectionRevision;
  try {
    const response = await fetch('/api/alarms/' + encodeURIComponent(alarmId) + '/review/retry', {method: 'POST'});
    if (!response.ok) throw new Error('retry failed');
    const result = await response.json();
    replaceItem(alarmId, previous => ({
      ...previous,
      crip_sync_status: result.sync?.status || 'failed',
      crip_sync_error: result.sync?.error || null,
    }));
    if (state.selectedAlarmId === alarmId && state.selectionRevision === selectionRevision) {
      $('save-status').textContent = result.sync?.status === 'synced' ? 'CRIP 已同步' : 'CRIP 同步仍失败';
      renderCurrent(selectedItem(), {preserveNote: true});
    }
    renderQueue();
  } catch (error) {
    if (state.selectedAlarmId === alarmId && state.selectionRevision === selectionRevision) {
      $('save-status').textContent = 'CRIP 同步重试失败';
    }
  }
}

$('analyze').onclick = analyze;
document.querySelectorAll('[data-verdict]').forEach(button => {
  button.onclick = () => save(button.dataset.verdict);
});
$('retry-sync').onclick = retrySync;
loadProvider();
loadWorkbench();
setInterval(loadWorkbench, 2000);
