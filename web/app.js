'use strict';
const $ = id => document.getElementById(id);
const el = (tag, text, css) => {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (css) node.className = css;
  return node;
};
function button(text, action, css = 'link') {
  const node = el('button', text, css);
  node.type = 'button';
  node.onclick = action;
  return node;
}
const note = text => el('p', text, 'muted');
let session, state, idle, filter = '';
function finish() {
  clearTimeout(idle);
  session = state = null;
  $('modal').close();
  for (const id of ['fields', 'rows', 'tabs', 'notice', 'result']) $(id).replaceChildren();
  $('search').value = '';
  $('gate').hidden = $('desk').hidden = $('exit').hidden = true;
  $('ended').hidden = false;
  $('connection').hidden = true;
}
async function api(path, data = {}) {
  const headers = {'Content-Type': 'application/json'};
  if (session) headers.Authorization = 'Bearer ' + session;
  let res;
  try {
    res = await fetch('/api/' + path, {method: 'POST', headers, body: JSON.stringify(data), cache: 'no-store'});
  } catch {
    throw Error('无法连接，请确认终端中的服务仍在运行。');
  }
  const body = await res.json();
  if (res.status === 403 && session) finish();
  if (!res.ok) throw Error(body.error || '操作失败');
  clearTimeout(idle);
  idle = setTimeout(finish, 900000);
  return body;
}
$('login').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  form.querySelector('button').disabled = true;
  try {
    const code = $('code').value.trim();
    $('code').value = '';
    const login = await api('login', {code});
    session = login.session;
    $('gate').hidden = true;
    $('desk').hidden = $('exit').hidden = false;
    await refresh();
  } catch (error) {
    form.querySelector('.error').textContent = error.message;
  } finally {
    form.querySelector('button').disabled = false;
  }
};
$('exit').onclick = async () => { try { await api('exit'); } finally { finish(); } };
async function refresh() {
  $('refresh').disabled = true;
  try {
    const data = await api('list');
    if (!session) return;
    state = data;
    render();
  } catch (error) {
    $('notice').textContent = error.message;
  } finally {
    $('refresh').disabled = false;
  }
}
$('refresh').onclick = refresh;
$('search').oninput = () => { if (state) render(); };
$('add').onclick = () => { if (state) edit(); };
$('backup').onclick = () => { if (state) backup(); };
$('restore').onclick = () => { if (state) restore(); };
function render() {
  $('notice').textContent = '';
  $('result').textContent = '';
  $('restore').disabled = $('add').disabled = false;
  $('backup').disabled = !state.rows.some(row => row.credentials.some(item => item.state === 'saved'));
  const tabs = $('tabs'), list = $('rows');
  tabs.replaceChildren();
  list.replaceChildren();
  for (const id of ['', ...Object.keys(state.services)]) {
    const tab = button(id ? state.services[id].title : '全部', () => { filter = id; render(); }, '');
    tab.append(el('span', state.rows.filter(r => !id || r.service === id).length));
    tab.setAttribute('aria-pressed', String(id === filter));
    tabs.append(tab);
  }
  const query = $('search').value.toLowerCase().trim();
  for (const row of state.rows) {
    if (filter && row.service !== filter) continue;
    if (![row.service, row.key, ...Object.values(row.values)].join(' ').toLowerCase().includes(query)) continue;
    const card = el('article', null, 'row');
    const service = state.services[row.service];
    const head = el('div', null, 'account'), title = el('div');
    const provider = row.values.host || service.title;
    title.append(el('strong', row.title), el('small', provider + ' · ' + row.detail));
    head.append(el('div', service.badge, 'badge ' + row.service), title);
    const credentials = el('div', null, 'credentials');
    for (const item of row.credentials) {
      const line = el('div', null, 'credential');
      const status = el('span', {saved:'已保存', missing:'待录入', unsafe:'权限异常'}[item.state], 'status ' + item.state);
      if (item.updated) status.title = '保存于 ' + new Date(item.updated / 1e6).toLocaleString();
      line.append(el('span', item.name), status);
      const tools = el('div', null, 'credential-actions');
      if (item.state === 'saved') tools.append(button('核验', () => verify(row, item)));
      if (item.state !== 'unsafe') tools.append(button(item.state === 'saved' ? '轮换' : '录入', () => put(row, item)));
      line.append(tools);
      credentials.append(line);
    }
    const actions = el('div', null, 'bar small');
    if (Object.values(service.fields).some(field => !field.fixed)) {
      actions.append(button('编辑', () => edit(row), ''));
    }
    actions.append(button('删除', () => remove(row), 'link remove'));
    card.append(head, credentials, actions);
    list.append(card);
  }
  if (!list.childElementCount) {
    const empty = el('div', null, 'empty');
    empty.append(el('p', state.rows.length ? '没有匹配的配置' : '暂无配置，可添加配置或恢复备份。', 'muted'));
    if (state.rows.length) empty.append(button('清除筛选', () => { filter = ''; $('search').value = ''; render(); }));
    list.append(empty);
  }
}
const fields = $('fields'), modal = $('modal');
$('cancel').onclick = () => modal.close();
modal.onclose = () => { fields.replaceChildren(); $('editor').onsubmit = null; };
function dialog(title, action, submit, task, done) {
  const rev = state.revision;
  $('title').textContent = title;
  $('submit').textContent = submit;
  $('submit').className = action === 'remove' ? 'danger' : 'primary';
  const error = $('editor').querySelector('.error');
  error.textContent = '';
  fields.replaceChildren();
  $('editor').onsubmit = async event => {
    event.preventDefault();
    error.textContent = '';
    $('submit').disabled = $('cancel').disabled = true;
    try {
      const payload = await task();
      if (payload === null) return;
      const result = await api(action, {revision:rev, ...payload});
      if (done) {
        modal.close();
        await done(result);
        return;
      }
      state = result;
      if (action === 'save') { filter = payload.service; $('search').value = ''; }
      modal.close();
      render();
    } catch (problem) { error.textContent = problem.message; }
    finally { $('submit').disabled = $('cancel').disabled = false; }
  };
  modal.oncancel = e => { if ($('submit').disabled) e.preventDefault(); };
}
function edit(row) {
  const select = el('select'), group = el('div');
  dialog(row ? '编辑配置' : '添加配置', 'save', '保存配置', () => {
    const values = {};
    for (const input of group.querySelectorAll('[name]')) values[input.name] = input.value;
    return {service:select.value, key:row?.key, values};
  });
  for (const [id, service] of Object.entries(state.services)) select.add(new Option(service.title, id));
  select.value = row?.service || filter || select.options[0].value;
  select.disabled = Boolean(row);
  const label = el('label', '服务');
  label.append(select);
  fields.append(label, group);
  select.onchange = () => {
    group.replaceChildren();
    for (const [name, spec] of Object.entries(state.services[select.value].fields)) {
      const field = el('label', spec.label);
      const input = el(spec.multiline ? 'textarea' : 'input');
      input.name = name;
      input.required = true;
      input.readOnly = Boolean(row && spec.fixed);
      input.value = row?.values[name] ?? spec.default;
      input.placeholder = spec.hint;
      input.spellcheck = false;
      field.append(input);
      group.append(field);
    }
  };
  select.onchange();
  modal.showModal();
}
function put(row, item) {
  const replace = item.state === 'saved', key = item.kind === 'ssh_private_key';
  const input = el('input');
  input.type = key ? 'file' : 'password';
  input.autocomplete = 'new-password';
  input.required = true;
  dialog((replace ? '替换 ' : '录入 ') + item.name, 'put', replace ? '确认替换' : '加密保存', async () => {
    if (key && input.files[0].size > 65536) throw Error('密钥文件过大。');
    const value = key ? await input.files[0].text() : input.value;
    input.value = '';
    return {ref:item.ref, replace, value};
  });
  const label = el('label', key ? '选择无口令的 SSH 私钥' : '新 Token');
  label.append(input);
  fields.append(el('p', row.title + ' · ' + item.ref, 'muted'), label);
  if (replace) fields.append(el('p', '保存后将覆盖本机旧凭据。', 'muted'));
  modal.showModal();
}
function verify(row, item) {
  let target;
  dialog('联网核验', 'verify', '确认核验', () => ({
    service:row.service, key:row.key, kind:item.kind, target:target?.value.trim(), confirm:true
  }), () => {
    $('result').textContent = [row.title, item.name, target?.value.trim()].filter(Boolean).join(' · ') + ' 核验通过';
  });
  fields.append(el('p', row.title + ' · ' + item.name));
  if (row.service === 'cloudflare') {
    const label = el('label', '核对域名、Zone 和账户');
    target = el('select');
    for (const line of row.values.zones.split('\n')) {
      const name = line.split(' ')[0];
      target.add(new Option(name, name));
    }
    label.append(target);
    fields.append(label);
  } else if (row.service === 'github') {
    fields.append(note('主机 ' + row.values.host));
    if (item.kind === 'token') {
      target = transferField('仓库 URL（留空仅核验账号）', 'text');
      target.required = false;
    }
  } else {
    fields.append(note(row.detail));
  }
  modal.showModal();
}
function remove(row) {
  dialog('删除配置', 'remove', '确认删除', () => ({
    service:row.service, key:row.key, delete_credentials:true
  }));
  fields.append(el('p', row.title + ' · ' + row.key), note('将同时删除这条配置的本机密文，无法撤销。'));
  modal.showModal();
}

function transferField(title, type = 'password') {
  const label = el('label', title), input = el('input');
  input.required = true;
  input.type = type;
  if (type === 'password') input.autocomplete = 'new-password';
  label.append(input);
  fields.append(label);
  return input;
}
function chooseServices(counts) {
  const options = [];
  for (const [id, count] of Object.entries(counts)) {
    const line = el('div', null, 'service-option'), label = el('label'), box = el('input');
    box.type = 'checkbox';
    box.checked = true;
    box.value = id;
    label.append(box, state.services[id].title);
    const missing = count.missing ? ' · 缺 ' + count.missing + ' 项' : '';
    const totals = count.entries + ' 个配置 · ' + count.saved + ' 份凭据' + missing;
    line.append(label, el('small', totals, 'totals ' + (count.missing ? 'unsafe' : 'muted')));
    fields.append(line);
    options.push(box);
  }
  return () => {
    const services = options.filter(box => box.checked).map(box => box.value);
    if (!services.some(id => counts[id].saved)) throw Error('请选择至少一项含凭据的服务。');
    return services;
  };
}
function transferResult(counts, message) {
  const sum = key => Object.values(counts).reduce((total, item) => total + item[key], 0);
  const missing = sum('missing');
  const result = $('result');
  result.textContent = message + '共 ' + sum('saved') + ' 份凭据。' +
    (missing ? '有 ' + missing + ' 项凭据未包含在备份中。' : '');
}
function backup() {
  dialog('加密备份', 'backup', '下载加密备份', () => {
    const length = Array.from(password.value).length;
    if (!password.value.trim() || length < 12 || length > 1024) throw Error('密码需为 12 至 1024 个字符，不能全为空格。');
    if (password.value !== again.value) throw Error('两次输入的备份密码不一致。');
    const payload = {services:chosen(), password:password.value, code:code.value.trim()};
    code.value = '';
    return payload;
  }, result => {
    const link = el('a');
    link.href = URL.createObjectURL(new Blob([result.archive], {type:'application/octet-stream'}));
    link.download = 'credport-' + new Date().toISOString().slice(0, 10) + '.cpbak';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    transferResult(result.counts, '已生成加密备份，请检查下载文件。');
  });
  const counts = {};
  for (const row of state.rows) {
    const count = counts[row.service] ??= {entries:0, saved:0, missing:0};
    count.entries++;
    for (const item of row.credentials) count[item.state === 'saved' ? 'saved' : 'missing']++;
  }
  const chosen = chooseServices(counts);
  const password = transferField('备份密码（至少 12 个字符）');
  const again = transferField('再次输入密码');
  fields.append(note('密码丢失将无法恢复备份，请与文件分开保管。'));
  const code = el('input'), label = el('label', '终端确认码（3 分钟内有效）');
  label.htmlFor = code.id = 'backupCode';
  code.type = 'password';
  code.required = true;
  code.autocomplete = 'off';
  const group = el('div', null, 'code');
  const send = button('获取确认码', async () => {
    const error = $('editor').querySelector('.error');
    send.disabled = true;
    error.textContent = '';
    try {
      await api('backup-code');
      code.value = '';
      code.placeholder = '输入终端显示的确认码';
      send.textContent = '重新获取';
      code.focus();
    } catch (problem) { error.textContent = problem.message; }
    finally { send.disabled = false; }
  }, '');
  group.append(code, send);
  fields.append(label, group);
  modal.showModal();
}
function restore() {
  let chosen, payload;
  dialog('恢复备份', 'restore', '校验备份', async () => {
    if (!chosen) {
      const file = source.files[0];
      if (file.size > 8 * 1024 * 1024) throw Error('备份文件超过 8 MiB。');
      const input = {archive:await file.text(), password:password.value};
      password.value = '';
      const counts = await api('backup-preview', input);
      payload = input;
      fields.replaceChildren(note('备份校验通过。选择要恢复的服务。'));
      chosen = chooseServices(counts);
      fields.append(note('遇到配置冲突或已有凭据会停止。'));
      $('submit').textContent = '确认恢复';
      return null;
    }
    return {...payload, services:chosen()};
  }, result => {
    state = result.state;
    filter = $('search').value = '';
    render();
    transferResult(result.counts, '已恢复并核验本机密文。');
  });
  const source = transferField('选择加密备份文件', 'file');
  source.accept = '.cpbak';
  const password = transferField('备份密码');
  modal.showModal();
}
