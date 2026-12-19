const state = {items: [], current: null};
const $ = id => document.getElementById(id);
const labels = {positive: '正报', negative: '误报', uncertain: '存疑'};
const analysisLabels = {queued: '排队中', running: '分析中', completed: '已完成', failed: '失败'};

function renderQueue() {
  $('queue-count').textContent = `${state.items.length} 条`;
  $('queue').replaceChildren(...state.items.map(item => {
    const li = document.createElement('li');
    const button = document.createElement('button');
    button.className = state.current?.alarm_id === item.alarm_id ? 'queue-item active' : 'queue-item';
    button.textContent = `${item.alert_type || '告警'} · ${item.camera?.name || '未知摄像头'}\n${analysisLabels[item.ai_status] || item.ai_status} · ${item.created_at || ''}`;
    button.onclick = () => select(item);
    li.append(button);
    return li;
  }));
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
  image.hidden = !item.image_url;
  $('no-image').hidden = Boolean(item.image_url);
  if (item.image_url) image.src = `/api/alarms/${encodeURIComponent(item.alarm_id)}/image`;
  $('analysis-status').textContent = analysisLabels[item.ai_status] || item.ai_status || '排队中';
  $('ai-summary').textContent = item.ai?.verdict ? `判断为${labels[item.ai.verdict] || item.ai.verdict}` : (item.ai_error || '尚未运行 AI 分析');
  $('ai-reason').textContent = item.ai?.confidence == null ? `人工状态：${item.review ? '已复核' : '待复核'}` : `置信度 ${(item.ai.confidence * 100).toFixed(1)}% · 人工状态：${item.review ? '已复核' : '待复核'}`;
  renderQueue();
}

async function load() {
  try {
    const configResponse = await fetch('/api/config');
    if (configResponse.ok) {
      const config = await configResponse.json();
      if (config.provider === 'typesafe' || config.provider === 'alibaba') {
        $('review-provider').value = config.provider;
      }
    }
    const response = await fetch('/api/review-workbench');
    if (!response.ok) throw new Error('load failed');
    state.items = (await response.json()).items || [];
    if (state.items.length) select(state.items[0]); else renderQueue();
  } catch (error) {
    $('queue-loading').hidden = true;
    $('workbench-error').hidden = false;
  }
}

async function analyze() {
  if (!state.current) return;
  $('analysis-status').textContent = '分析中';
  const provider = $('review-provider').value;
  const headers = {'X-Review-Provider': provider};
  const key = $('review-key').value;
  const endpoint = $('review-endpoint').value;
  const model = $('review-model').value;
  if (provider === 'alibaba') {
    if (key) headers['X-Alibaba-Key'] = key;
    if (endpoint) headers['X-Alibaba-Endpoint'] = endpoint;
    if (model) headers['X-Alibaba-Model'] = model;
  } else if (key) {
    headers['X-TypeSafe-Key'] = key;
  }
  const response = await fetch(`/api/alarms/${encodeURIComponent(state.current.alarm_id)}/analyze`, {method: 'POST', headers});
  if (!response.ok) { $('analysis-status').textContent = '分析失败'; return; }
  state.current.ai = await response.json();
  select(state.current);
}

async function save(verdict) {
  if (!state.current) return;
  const response = await fetch(`/api/alarms/${encodeURIComponent(state.current.alarm_id)}/review`, {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({verdict, note: $('review-note').value})
  });
  $('save-status').textContent = response.ok ? `已保存${labels[verdict]}结果` : '保存失败';
}

$('analyze').onclick = analyze;
document.querySelectorAll('[data-verdict]').forEach(button => { button.onclick = () => save(button.dataset.verdict); });
load();
