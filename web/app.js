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
let session, state, idle, filter = '';
function finish() {
  clearTimeout(idle);
  session = state = null;
  $('modal').close();
  $('fields').replaceChildren();
  $('rows').replaceChildren();
  $('gate').hidden = $('desk').hidden = $('exit').hidden = true;
  $('ended').hidden = false;
  $('connection').textContent = '已断开';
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
    session = (await api('login', {code})).session;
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
  try { state = await api('list'); render(); }
  catch (error) { $('notice').textContent = error.message; }
}
$('refresh').onclick = refresh;
$('search').oninput = () => { if (state) render(); };
$('add').onclick = () => { if (state) edit(); };
function render() {
  $('notice').textContent = '';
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
    if (!Object.values(row.values).join(' ').toLowerCase().includes(query)) continue;
    const card = el('article', null, 'row');
    const service = state.services[row.service].title;
    const head = el('div', null, 'account'), title = el('div');
    title.append(el('strong', row.title), el('small', service + ' · ' + row.detail));
    head.append(el('div', row.service === 'github' ? 'GH' : row.service === 'cloudflare' ? 'CF' : service.slice(0, 2),
                   'badge ' + row.service), title);
    const credentials = el('div', null, 'credentials');
    for (const item of row.credentials) {
      const line = el('div', null, 'credential');
      const status = el('span', {saved:'已保存', missing:'待录入', unsafe:'权限异常'}[item.state], 'status ' + item.state);
      if (item.updated) status.title = '保存于 ' + new Date(item.updated / 1e6).toLocaleString();
      line.append(el('span', item.name), status);
      if (item.state !== 'unsafe') line.append(button(item.state === 'saved' ? '替换' : '录入', () => put(row, item)));
      credentials.append(line);
    }
    const actions = el('div', null, 'bar small');
    actions.append(button('编辑', () => edit(row), ''), button('移除', () => remove(row), 'link remove'));
    card.append(head, credentials, actions);
    list.append(card);
  }
  if (!list.childElementCount) {
    const empty = el('div', null, 'panel empty');
    empty.append(el('p', state.rows.length ? '没有匹配的配置' : '还没有账号或域名', 'muted'));
    if (!state.rows.length) empty.append(button('导入本机映射', legacy, ''));
    else empty.append(button('清除筛选', () => { filter = ''; $('search').value = ''; render(); }));
    list.append(empty);
  }
}
const fields = $('fields'), modal = $('modal');
$('cancel').onclick = () => modal.close();
modal.onclose = () => { fields.replaceChildren(); $('editor').onsubmit = null; };
function dialog(title, action, submit, task) {
  const rev = state.revision;
  $('title').textContent = title;
  $('submit').textContent = submit;
  $('submit').className = action === 'remove' ? 'danger' : 'primary';
  const error = $('editor').querySelector('.error');
  error.textContent = '';
  fields.replaceChildren();
  $('editor').onsubmit = async event => {
    event.preventDefault();
    $('submit').disabled = $('cancel').disabled = true;
    try {
      const payload = await task();
      state = await api(action, {...payload, revision:rev});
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
    for (const [name, caption, hint, fixed] of state.services[select.value].fields) {
      const field = el('label', caption);
      const input = el(name === 'zones' ? 'textarea' : 'input');
      input.name = name;
      input.required = true;
      input.readOnly = Boolean(row && fixed);
      input.value = row?.values[name] ?? (name === 'host' || name === 'purpose' ? hint : '');
      input.placeholder = hint;
      input.spellcheck = false;
      field.append(input);
      group.append(field);
    }
  };
  select.onchange();
  modal.showModal();
}
function put(row, item) {
  const replace = item.state === 'saved', key = item.ref.startsWith('ssh/');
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
function remove(row) {
  dialog('移除配置', 'remove', '确认移除', () => ({service:row.service, key:row.key}));
  fields.append(el('p', row.title + ' · ' + row.key), el('p', '保留本机密文，重新添加相同引用后可以继续使用。', 'muted'));
  modal.showModal();
}
function legacy() {
  dialog('导入本机映射', 'legacy', '导入', () => ({}));
  fields.append(el('p', '复制当前用户的 GitHub 账号与 Cloudflare 域名配置。凭据需另行录入，原工具保持不变。'));
  modal.showModal();
}
