const state = {items: [], current: null, batchStatus: null};
const $ = id => document.getElementById(id);
const labels = {positive: '正报', negative: '误报', uncertain: '存疑'};
const analysisLabels = {queued: '排队中', running: '分析中', completed: '已完成', failed: '失败', failed_final: '最终失败'};
const queueLabels = {queued: '排队中', retrying: '等待重试', running: '分析中', completed: '已完成', failed_final: '最终失败', cancelled: '已取消', cancelling: '取消中', not_queued: '未入队'};
const syncLabels = {pending: '待同步', syncing: '同步中', failed: '同步失败', synced: '已同步', not_required: '无需同步', not_started: '未同步'};

function renderQueue() {
  $('queue-count').textContent = state.items.length + ' 条';
  $('queue').replaceChildren(...state.items.map(item => {
    const li = document.createElement('li');
    const button = document.createElement('button');
    button.className = state.current?.alarm_id === item.alarm_id ? 'queue-item active' : 'queue-item';
    button.setAttribute('aria-selected', String(state.current?.alarm_id === item.alarm_id));
    button.textContent = (item.alert_type || '告警') + ' · ' + (item.camera?.name || '未知摄像头') + '\n'
      + (analysisLabels[item.ai_status] || item.ai_status) + ' · '
      + (queueLabels[item.queue_status] || item.queue_status) + ' · CRIP '
      + (syncLabels[item.crip_sync_status] || item.crip_sync_status || '未同步') + ' · '
      + (item.created_at || '');
    button.onclick = () => select(item);
    li.append(button);
    return li;
  }));
  $('batch-status').textContent = state.batchStatus || '未入队';
  $('queue-loading').hidden = true;
}

function select(item) {
  state.current = item;
  $('alarm-title').textContent = item.alert_type || '告警';
  $('alarm-time').textContent = item.created_at || '';
  $('camera-name').textContent = item.camera?.name || '—';
  $('algorithm-name').textContent = item.algorithm?.name || '—';
  $('alert-type').textContent = item.alert_type || '—';
  $('review-note').value = item.review?.note || '';
  $('analyze').disabled = false;
  const image = $('alarm-image');
  image.hidden = !item.image_available;
  $('no-image').hidden = Boolean(item.image_available);
  if (item.image_available) image.src = '/api/alarms/' + encodeURIComponent(item.alarm_id) + '/image';
  $('analysis-status').textContent = analysisLabels[item.ai_status] || item.ai_status || '排队中';
  $('queue-status').textContent = queueLabels[item.queue_status] || item.queue_status || '—';
  $('crip-sync-status').textContent = syncLabels[item.crip_sync_status] || item.crip_sync_status || '未同步';
  $('crip-sync-error').textContent = item.crip_sync_error || '';
  $('retry-sync').hidden = !['failed', 'pending'].includes(item.crip_sync_status);
  $('ai-summary').textContent = item.ai?.verdict
    ? '判断为' + (labels[item.ai.verdict] || item.ai.verdict)
    : (item.ai_error || '尚未运行 AI 分析');
  $('ai-reason').textContent = item.ai?.confidence == null
    ? '人工状态：' + (item.review ? '已复核' : '待复核')
    : '置信度 ' + (item.ai.confidence * 100).toFixed(1) + '% · 人工状态：' + (item.review ? '已复核' : '待复核');
  renderQueue();
}

async function load() {
  try {
    const configResponse = await fetch('/api/config');
    if (configResponse.ok) {
      const config = await configResponse.json();
      const provider = config.provider;
      const saved = config.providers?.[provider];
      $('saved-provider').textContent = saved?.configured
        ? 'Provider：' + provider + ' · 模型：' + saved.model
        : 'Provider：未配置';
    }
    const params = new URLSearchParams(window.location.search);
    const response = await fetch('/api/review-workbench?' + params);
    if (!response.ok) throw new Error('load failed');
    const data = await response.json();
    state.items = data.items || [];
    state.batchStatus = data.batch_status;
    const requestedAlarm = params.get('alarm_id');
    const selected = state.items.find(item => item.alarm_id === requestedAlarm) || state.items[0];
    if (selected) select(selected); else renderQueue();
  } catch (error) {
    $('queue-loading').hidden = true;
    $('workbench-error').hidden = false;
  }
}

async function analyze() {
  if (!state.current) return;
  state.current.ai_status = 'running';
  select(state.current);
  const response = await fetch('/api/alarms/' + encodeURIComponent(state.current.alarm_id) + '/analyze', {method: 'POST'});
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    state.current.ai_status = 'failed';
    state.current.ai_error = body.detail || 'AI 分析失败';
    state.current.queue_status = 'failed';
    select(state.current);
    return;
  }
  const result = await response.json();
  state.current.ai = result.result || null;
  state.current.ai_status = result.status || 'completed';
  state.current.ai_error = null;
  state.current.queue_status = 'ai_completed';
  select(state.current);
}

async function save(verdict) {
  if (!state.current) return;
  const response = await fetch('/api/alarms/' + encodeURIComponent(state.current.alarm_id) + '/review', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({verdict, note: $('review-note').value})
  });
  if (response.ok) {
    state.current.review = await response.json();
    state.current.crip_sync_status = state.current.review.sync?.status || 'pending';
    state.current.crip_sync_error = state.current.review.sync?.error || null;
    state.current.queue_status = 'completed';
  }
  $('save-status').textContent = response.ok ? '已保存' + labels[verdict] + '结果' : '保存失败';
  select(state.current);
}

async function retrySync() {
  if (!state.current) return;
  const response = await fetch('/api/alarms/' + encodeURIComponent(state.current.alarm_id) + '/review/retry', {method: 'POST'});
  if (response.ok) {
    const result = await response.json();
    state.current.crip_sync_status = result.sync?.status || 'failed';
    state.current.crip_sync_error = result.sync?.error || null;
    $('save-status').textContent = state.current.crip_sync_status === 'synced' ? 'CRIP 已同步' : 'CRIP 同步仍失败';
    select(state.current);
  }
}

$('analyze').onclick = analyze;
document.querySelectorAll('[data-verdict]').forEach(button => { button.onclick = () => save(button.dataset.verdict); });
$('retry-sync').onclick = retrySync;
load();
setInterval(load, 2000);
