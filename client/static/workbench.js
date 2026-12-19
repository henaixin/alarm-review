const state = {items: [], current: null, batchStatus: null};
const $ = id => document.getElementById(id);
const labels = {positive: '正报', negative: '误报', uncertain: '存疑'};
const analysisLabels = {queued: '排队中', running: '分析中', completed: '已完成', failed: '失败', failed_final: '最终失败'};
const queueLabels = {queued: '排队中', retrying: '等待重试', running: '分析中', completed: '已完成', failed_final: '最终失败', cancelled: '已取消', cancelling: '取消中', not_queued: '未入队'};

function renderQueue() {
  $('queue-count').textContent = state.items.length + ' 条';
  $('queue').replaceChildren(...state.items.map(item => {
    const li = document.createElement('li');
    const button = document.createElement('button');
    button.className = state.current?.alarm_id === item.alarm_id ? 'queue-item active' : 'queue-item';
    button.textContent = (item.alert_type || '告警') + ' · ' + (item.camera?.name || '未知摄像头') + '\n'
      + (analysisLabels[item.ai_status] || item.ai_status) + ' · '
      + (queueLabels[item.queue_status] || item.queue_status) + ' · ' + (item.created_at || '');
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
      if (config.provider === 'typesafe' || config.provider === 'alibaba') $('review-provider').value = config.provider;
      $('review-endpoint').value = config.alibaba_endpoint || '';
      $('review-model').value = config.alibaba_model || '';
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
  const provider = $('review-provider').value;
  const headers = {'X-Review-Provider': provider};
  const key = $('review-key').value;
  const endpoint = $('review-endpoint').value;
  const model = $('review-model').value;
  if (provider === 'alibaba') {
    if (key) headers['X-Alibaba-Key'] = key;
    if (endpoint) headers['X-Alibaba-Endpoint'] = endpoint;
    if (model) headers['X-Alibaba-Model'] = model;
  } else if (key) headers['X-TypeSafe-Key'] = key;
  const response = await fetch('/api/alarms/' + encodeURIComponent(state.current.alarm_id) + '/analyze', {method: 'POST', headers});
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
    state.current.queue_status = 'completed';
  }
  $('save-status').textContent = response.ok ? '已保存' + labels[verdict] + '结果' : '保存失败';
  select(state.current);
}

$('analyze').onclick = analyze;
document.querySelectorAll('[data-verdict]').forEach(button => { button.onclick = () => save(button.dataset.verdict); });
load();
setInterval(load, 2000);
