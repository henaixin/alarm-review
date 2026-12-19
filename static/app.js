const $ = id => document.getElementById(id);
const labels = {positive: "正报", negative: "误报", uncertain: "存疑"};
const scenes = {target_visible: "目标可见", normal_activity: "正常活动", low_quality: "画质不足", wrong_scene: "场景不符"};
let items = [], total = null, current = null, configured = {typesafe: false, alibaba: false}, busy = false;
let provider = 'typesafe';
const route = (row, action) => '/api/alarms/' + encodeURIComponent(row.key) + '/' + action;

async function api(url, method = 'GET', body, headers = {}) {
    if (body) headers['Content-Type'] = 'application/json';
    const response = await fetch(url, {method, headers, body: JSON.stringify(body)});
    const data = await response.json();
    if (!response.ok) {
        const error = data.error || data.detail?.error || data.detail;
        throw Error(error === 'TYPESAFE_KEY_REQUIRED' ? '请在设置中输入 TypeSafe Key' :
            typeof error === 'string' ? error : '请求参数无效');
    }
    return data;
}

function renderList() {
    $('stats').textContent = `共 ${items.length} 条${total == null ? '' : `（平台 ${total}）`} · AI ${items.filter(x => x.ai).length} · 人工 ${items.filter(x => x.review).length}`;
    $('list').replaceChildren(...items.map(row => {
        const entry = document.createElement('li');
        const button = document.createElement('button');
        const thumb = document.createElement('img');
        const caption = document.createElement('span');
        thumb.src = route(row, 'image');
        thumb.alt = '';
        thumb.loading = 'lazy';
        caption.textContent = [
            row.created_at || row.timepoint, row.camera_name || row.camera_id, row.alert_type,
            `等级 ${row.degree ?? '—'} · ${row.archived ? '已归档' : '未归档'}`,
            row.ai && `AI · ${labels[row.ai.verdict]}`, row.review && `人工 · ${labels[row.review.verdict]}`,
        ].filter(Boolean).join('\n');
        button.setAttribute('aria-pressed', String(current === row));
        button.append(thumb, caption);
        button.onclick = () => select(row);
        entry.append(button);
        return entry;
    }));
}

function renderAI() {
    const result = current?.ai;
    const box = $('box');
    box.hidden = !result?.box;
    $('ai').textContent = result ? `AI ${labels[result.verdict]} · 置信度 ${(result.confidence * 100).toFixed(1)}% · ${scenes[result.scene] || '场景未知'}` : '';
    if (result?.box) {
        const {left, top, right, bottom} = result.box;
        Object.assign(box.style, {left: left * 100 + '%', top: top * 100 + '%',
            width: (right - left) * 100 + '%', height: (bottom - top) * 100 + '%'});
        box.classList.toggle('tentative', !result.box_used);
        box.textContent = result.box_used ? '' : '不作为依据';
    }
}

function select(row) {
    current = row;
    $('detail').hidden = !row;
    if (row) {
        $('photo').src = route(row, 'image');
        const {key, ai, review, ...raw} = row;
        $('meta').textContent = [row.created_at, row.camera_name, row.alert_type, row.analysis_job_name].filter(Boolean).join(' · ');
        $('note').value = review?.note || '';
        $('raw').textContent = JSON.stringify(raw, null, 2);
    }
    renderAI();
    renderList();
}

async function load() {
    const query = {limit: Number($('limit').value)};
    for (const [field, id] of Object.entries({start_date: 'start', end_date: 'end', camera: 'camera', algorithm_id: 'algorithm', task_id: 'task'})) {
        if ($(id).value.trim()) query[field] = $(id).value.trim();
    }
    for (const [field, id] of Object.entries({algorithm_name: 'algorithm', task_name: 'task'})) {
        const option = $(id).selectedOptions[0];
        if (option && option.value && option.dataset.name) query[field] = option.dataset.name;
    }
    const data = await api('/api/alarms/search', 'POST', query);
    items = data.items;
    total = data.total;
    select(items[0] || null);
    $('status').textContent = '平台已连接';
}

async function run(action) {
    if (busy) return;
    busy = true;
    $('message').textContent = '';
    try {
        await action();
    } catch (error) {
        $('message').textContent = error.message;
    } finally {
        busy = false;
    }
}

async function analyzeRows(rows) {
    const key = sessionStorage.getItem(provider);
    const keyHeader = provider === 'alibaba' ? 'X-Alibaba-Key' : 'X-TypeSafe-Key';
    for (const row of rows) {
        const headers = {'X-Review-Provider': provider};
        if (key) headers[keyHeader] = key;
        if (provider === 'alibaba') {
            if ($('endpoint').value.trim()) headers['X-Alibaba-Endpoint'] = $('endpoint').value.trim();
            if ($('model').value.trim()) headers['X-Alibaba-Model'] = $('model').value.trim();
        }
        row.ai = await api(route(row, 'analyze'), 'POST', undefined, headers);
        renderAI();
        renderList();
    }
}

async function review(verdict) {
    if (!current) return;
    const row = current;
    row.review = await api(route(row, 'review'), 'POST', {verdict, note: $('note').value});
    renderList();
    $('message').textContent = '人工复核已保存';
}

function keyStatus() {
    $('key-status').textContent = configured[provider] || sessionStorage.getItem(provider) ? `${provider} 已配置` : `${provider} 未配置`;
    const alibaba = provider === 'alibaba';
    $('endpoint-setting').hidden = !alibaba;
    $('model-setting').hidden = !alibaba;
}

function fillSelect(id, values) {
    const rows = values.map(v => typeof v === 'string' ? {id: v, name: v} : v).filter(v => v && v.id);
    $(id).replaceChildren(new Option('全部', ''), ...rows.map(v => {
        const name = v.name || v.id;
        const option = new Option(name === v.id ? name : `${name} (${v.id})`, v.id);
        option.dataset.name = name;
        return option;
    }));
    return rows.length;
}

$('fetch').onclick = () => run(load);
$('single').onclick = () => run(() => analyzeRows(current ? [current] : []));
$('batch').onclick = () => run(() => analyzeRows(items.filter(row => !row.ai).slice(0, 5)));
document.querySelectorAll('[data-verdict]').forEach(button => {
    button.onclick = () => run(() => review(button.dataset.verdict));
});
$('settings').onclick = () => {
    const key = prompt(`${provider} API Key（留空清除会话设置）`);
    if (key !== null) {
        if (key.trim()) sessionStorage.setItem(provider, key.trim());
        else sessionStorage.removeItem(provider);
        keyStatus();
    }
};
$('provider').onchange = () => {
    provider = $('provider').value;
    keyStatus();
};
run(async () => {
    const health = await api('/api/health');
    provider = health.provider;
    $('provider').value = provider;
    configured = {typesafe: health.typesafe_configured, alibaba: health.alibaba_configured};
    $('endpoint').value = health.alibaba_endpoint || '';
    $('model').value = health.alibaba_model || '';
    keyStatus();
    $('status').textContent = health.platform_configured ? '平台已配置' : '平台未配置';
    if (!health.platform_configured) return;
    const options = await api('/api/options');
    const counts = [
        ['摄像头', fillSelect('camera', options.cameras)],
        ['算法', fillSelect('algorithm', options.algorithms)],
        ['任务', fillSelect('task', options.tasks)],
    ];
    $('option-counts').textContent = counts.map(([n, c]) => `${n} ${c}`).join(' · ');
});
