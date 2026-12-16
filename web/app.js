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
let overview, selected, polling, generation = 0;
function finish() {
  clearTimeout(idle);
  clearTimeout(polling);
  generation++;
  overview = null;
  session = state = null;
  $('modal').close();
  $('fields').replaceChildren();
  $('rows').replaceChildren();
  for (const id of ['choices', 'install', 'access', 'trial', 'outcome', 'health', 'notice']) $(id).replaceChildren();
  $('search').value = '';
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
  if (path !== 'observe') {
    clearTimeout(idle);
    idle = setTimeout(finish, 900000);
  }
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
    await page(login.guide);
  } catch (error) {
    form.querySelector('.error').textContent = error.message;
  } finally {
    form.querySelector('button').disabled = false;
  }
};
$('exit').onclick = async () => { try { await api('exit'); } finally { finish(); } };
async function refresh() {
  const id = ++generation;
  clearTimeout(polling);
  try {
    const snapshot = await api('list');
    if (id !== generation) return;
    state = snapshot;
    render();
    if (!$('clients').hidden) await loadGuide(id);
  }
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
    const service = state.services[row.service];
    const head = el('div', null, 'account'), title = el('div');
    title.append(el('strong', row.title), el('small', service.title + ' · ' + row.detail));
    head.append(el('div', service.badge, 'badge ' + row.service), title);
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
    if (Object.values(service.fields).some(field => !field.fixed)) {
      actions.append(button('编辑', () => edit(row), ''));
    }
    actions.append(button('移除', () => remove(row), 'link remove'));
    card.append(head, credentials, actions);
    list.append(card);
  }
  if (!list.childElementCount) {
    const empty = el('div', null, 'panel empty');
    empty.append(el('p', state.rows.length ? '没有匹配的配置' : '还没有配置', 'muted'));
    if (!state.rows.length) empty.append(button('导入本机映射', legacy, ''));
    else empty.append(button('清除筛选', () => { filter = ''; $('search').value = ''; render(); }));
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
    $('submit').disabled = $('cancel').disabled = true;
    try {
      const payload = await task();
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
      if (!$('clients').hidden) await refresh();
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
function remove(row) {
  dialog('移除配置', 'remove', '确认移除', () => ({service:row.service, key:row.key}));
  fields.append(el('p', row.title + ' · ' + row.key), el('p', '密文和查询授权会保留。若要停用，请先在「客户端接入」撤销授权。', 'muted'));
  modal.showModal();
}
function legacy() {
  dialog('导入本机映射', 'legacy', '导入', () => ({}));
  fields.append(el('p', '复制当前用户的 GitHub 账号与 Cloudflare 域名配置。凭据需另行录入，原工具保持不变。'));
  modal.showModal();
}

function page(clients) {
  $('clients').hidden = !clients;
  $('accounts').hidden = clients;
  $('clientsTab').setAttribute('aria-pressed', clients);
  $('accountsTab').setAttribute('aria-pressed', !clients);
  return refresh();
}
$('clientsTab').onclick = $('next').onclick = () => page(true);
$('accountsTab').onclick = () => page(false);

const note = text => el('p', text, 'muted');
const clientArgs = client => ({client:client.id, preview:client.preview});
async function loadGuide(id) {
  for (const key of ['choices', 'access', 'install', 'trial', 'health', 'outcome']) $(key).replaceChildren();
  $('choices').textContent = '正在检查客户端…';
  const data = await api('overview');
  if (generation !== id) return;
  overview = data;
  selected ??= data.clients.find(c => c.repair)?.id ||
               data.clients.find(c => !c.error && !c.changes.length)?.id ||
               data.clients.find(c => c.detected)?.id || data.clients[0].id;
  renderClient();
  renderAccess();
  $('health').append(note(data.user + ' · CredPort ' + data.version), note('正在检查本机环境…'));
  const result = await api('environment');
  if (generation !== id) return;
  const health = $('health');
  health.lastChild.remove();
  function check(name, value) {
    const row = el('div', null, 'check');
    row.append(el('strong', name), note(value));
    health.append(row);
  }
  check('本地映射', result.mapping);
  check('运行环境', 'Python ' + result.python + (result.missing.length ? ' · 请安装 ' + result.missing.join('、') : ''));
  check('凭据加解密', result.crypto === '通过' ? '随机数据自检通过' :
    result.crypto + '。请在同一用户的可信终端检查 systemd 256+ 和用户凭据服务。本地查询不受影响。');
  if (result.ssh.length) check('GitHub SSH', result.ssh.join('。'));
  if (result.sshHint) {
    const link = el('a', '查看 GitHub 官方指纹');
    link.href = 'https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints';
    link.target = '_blank';
    link.rel = 'noreferrer';
    health.append(note('请核对官方指纹并检查 ~/.ssh/known_hosts。自定义 SSH 配置不会生效。'), link);
  }
  check('API 与 SSH 登录', '在第 3 步按需联网核验。');
  health.append(button('管理凭据', () => page(false)));
}

function renderClient() {
  $('choices').replaceChildren();
  for (const item of overview.clients) {
    const status = item.error ? '需处理' : !item.changes.length ? '已配置' :
      item.repair ? '可更新' : item.detected ? '检测到客户端环境' : '未检测到客户端环境';
    const b = button(item.title, () => { selected = item.id; renderClient(); }, 'choice');
    b.setAttribute('aria-pressed', selected === item.id);
    b.append(el('small', status));
    $('choices').append(b);
  }
  const client = overview.clients.find(c => c.id === selected);
  const install = $('install');
  install.replaceChildren();
  if (client.error) install.append(el('p', client.error, 'error'));
  else if (client.changes.length) {
    const label = client.repair ? '更新接入配置' : '配置 ' + client.title;
    install.append(note('为 ' + overview.user + ' 的所有项目安装用户规则和本地 MCP。'),
      button(label, () => {
        dialog(label, 'connect', '确认配置', () => clientArgs(client), async result => {
          await refresh();
          if (result.reload) $('install').append(note('服务副本已更新，请在 Hub 重新加载 CredPort。'));
        });
        fields.append(el('p', '将写入以下文件。保留其他服务和已有授权。'));
        for (const path of client.changes) fields.append(note(path));
        modal.showModal();
      }, 'primary'));
  } else install.append(note('配置已就绪。按下方步骤验证查询和客户端调用。'));
  renderTrial(client);
}

function actionFor(item, action) {
  const {kind, service, name} = item;
  return {kind, service, name, action};
}
function changeAccess(items, title) {
  dialog(title, 'permissions', '确认', () => ({
    revision:overview.policy.revision, changes:items.map(({item, action}) => actionFor(item, action))
  }), refresh);
  fields.append(note('对 ' + overview.user + ' 的所有 CredPort 客户端生效。'));
  for (const {item, action} of items) {
    const verb = {revoke:'撤销', grant:'允许本地查询', replace:'按当前身份更新'}[action];
    fields.append(el('p', verb + ' · ' + state.services[item.service].title + ' · ' + item.name));
    if (item.detail) fields.append(note(item.detail));
    if (item.verify) fields.append(note('同时撤销此目标的远端核验权限。'));
  }
  modal.showModal();
}
function renderAccess() {
  const box = $('access');
  box.replaceChildren();
  if (!overview.policy) return box.append(el('p', overview.policyError, 'error'));
  const {items, excluded} = overview.policy;
  box.append(note(overview.user + ' 的所有客户端共用授权。新增授权仅允许查询本地身份，不开放密钥或写权限。'));
  const choices = [];
  const save = button('保存选择', () => {
    const changes = choices.filter(({input, item}) => input.checked !== item.active)
      .map(({input, item}) => ({item, action:input.checked ? 'grant' : 'revoke'}));
    if (changes.length) changeAccess(changes, '确认查询范围');
  }, 'primary');
  save.disabled = true;
  for (const item of items) {
    const line = el('div', null, 'permission');
    const group = el('div');
    const label = item.kind === 'scope' ? (item.service === 'github' ? '名下的个人仓库' : '及匹配该 Zone 的子域') : '仅此目标';
    group.append(el('strong', state.services[item.service].title + ' · ' + item.name),
      note(label + (item.verify ? ' · 已授权远端只读核验' : '')));
    if (item.detail) group.append(note(item.detail));
    if (item.changed || (item.kind === 'target' && item.active)) {
      line.append(group);
      if (item.changed) group.append(el('small', '绑定已变化，查询已暂停', 'unsafe'));
      if (item.changed && item.available && item.kind === 'scope') {
        line.append(button('更新绑定', () => changeAccess([{item, action:'replace'}], '确认新身份')));
      }
      line.append(button('撤销', () => changeAccess([{item, action:'revoke'}], '撤销目标授权'), 'link remove'));
    } else {
      const input = el('input'), field = el('label');
      input.type = 'checkbox';
      input.checked = item.active;
      choices.push({input, item});
      input.onchange = () => { save.disabled = !choices.some(c => c.input.checked !== c.item.active); };
      field.append(input, group);
      line.append(field);
    }
    box.append(line);
  }
  if (excluded.length) box.append(note('已排除 · ' + excluded.map(i => i.name).join('、')));
  const controls = el('div', null, 'controls');
  if (choices.length) controls.append(save);
  if (!items.length) box.append(note('可配置 GitHub.com 个人账号、Cloudflare Zone 或 GitLab.com 项目。'));
  if (items.some(i => i.service !== 'gitlab' && i.kind === 'scope' && i.available)) {
    controls.append(button('指定仓库或域名', exact, ''));
  }
  controls.append(button('添加配置', () => edit()));
  box.append(controls);
}

function exact() {
  const service = el('select'), target = el('input'), user = el('select'), operation = el('select');
  const available = overview.policy.items.filter(i => i.kind === 'scope' && i.available);
  for (const key of new Set(available.map(i => i.service))) service.add(new Option(state.services[key].title, key));
  user.add(new Option('请选择仓库所用的账号', ''));
  for (const item of available.filter(i => i.service === 'github')) user.add(new Option(item.name, item.name));
  operation.add(new Option('仅允许查询这个目标', 'grant'));
  operation.add(new Option('撤销并从现有范围排除', 'revoke'));
  for (const select of [service, operation, user]) if (select.options.length) select.selectedIndex = 0;
  target.required = true;
  dialog('指定仓库或域名', 'permissions', '确认', () => {
    const item = {kind:'target', service:service.value, name:target.value.trim(), action:operation.value};
    if (item.service === 'github' && item.action === 'grant') item.user = user.value;
    return {revision:overview.policy.revision, changes:[item]};
  }, refresh);
  function field(title, input) {
    const label = el('label', title);
    label.append(input);
    fields.append(label);
    return label;
  }
  field('服务', service);
  field('仓库完整 URL 或完整域名', target);
  field('查询权限', operation);
  const account = field('使用账号', user);
  service.onchange = operation.onchange = () => {
    account.hidden = service.value !== 'github' || operation.value !== 'grant';
    user.required = !account.hidden;
    target.placeholder = service.value === 'github' ? 'https://github.com/team/site' : 'app.example.com';
  };
  service.onchange();
  fields.append(note('单独授权会解除该目标的排除。撤销会一并收回该目标的远端核验权限。'));
  modal.showModal();
}

function renderTrial(client) {
  const box = $('trial'), outcome = $('outcome');
  clearTimeout(polling);
  box.replaceChildren();
  outcome.replaceChildren();
  if (client.error || client.changes.length) return box.append(note('请先完成第 1 步的客户端配置。'));
  const items = overview.policy?.items.filter(i => i.active && !i.changed) || [];
  if (!items.length) return box.append(note('请先在第 2 步保存至少一项查询权限。'));
  const form = el('form'), service = el('select'), target = el('input');
  const suggestions = el('datalist');
  suggestions.id = 'targets';
  target.setAttribute('list', suggestions.id);
  const submit = el('button', '测试查询', 'primary');
  service.setAttribute('aria-label', '服务');
  target.setAttribute('aria-label', '查询目标');
  for (const key of new Set(items.map(i => i.service))) service.add(new Option(state.services[key].title, key));
  service.value = items[0].service;
  target.required = true;
  target.autocomplete = 'off';
  const reset = () => { clearTimeout(polling); outcome.replaceChildren(); };
  target.oninput = reset;
  service.onchange = () => {
    reset();
    const matches = items.filter(i => i.service === service.value);
    const names = matches.map(item => item.kind === 'scope' && item.service === 'github'
      ? 'https://github.com/' + item.name + '/credport-example' : item.name);
    suggestions.replaceChildren(...names.map(name => new Option(name, name)));
    target.value = names[0];
  };
  service.onchange();
  form.append(service, target, suggestions, submit);
  box.append(note('输入仓库 URL、域名或项目配置名。示例仓库仅用于本地匹配。'), form);
  form.onsubmit = async event => {
    event.preventDefault();
    const args = {...clientArgs(client), service:service.value, target:target.value.trim()};
    submit.disabled = target.disabled = service.disabled = true;
    reset();
    const progress = note('正在通过本地 MCP 查询…');
    outcome.append(progress);
    try {
      const {result, watching} = await api('test', args);
      if (progress.isConnected) showResult(client, result, watching);
    } catch (error) {
      if (progress.isConnected) outcome.replaceChildren(el('p', error.message, 'error'),
        note('请核对第 2 步的查询范围、精确目标和排除项。'));
    } finally { submit.disabled = target.disabled = service.disabled = false; }
  };
}

function showResult(client, result, watching) {
  const {service, target} = result;
  const details = {
    github:result.user + ' · ' + result.name + ' · ' + result.email,
    cloudflare:result.root_domain + ' · ' + result.zone_id,
    gitlab:result.profile + ' · 用户 ' + result.user_id + ' · 项目 ' + result.project_id
  };
  const question = {
    github:'给 ' + target + ' 提交时会用哪个账号和邮箱？',
    cloudflare:target + ' 属于哪个 Cloudflare Zone？',
    gitlab:'GitLab 配置 ' + target + ' 对应哪个用户和项目？'
  };
  const prompt = question[service] + '只查本机配置，不联网，不做修改。';
  const text = el('p', prompt, 'prompt');
  const copy = button('复制问题', async () => {
    try { await navigator.clipboard.writeText(prompt); copy.textContent = '已复制'; }
    catch { copy.textContent = '请手动复制上面的问题'; }
  });
  const status = el('p', watching ? '等待匹配的调用，最多 3 分钟…' : '无法自动检测，请在新会话中核对工具调用记录。', 'status');
  const outcome = $('outcome');
  outcome.replaceChildren(el('p', '本地查询通过', 'status saved'), el('strong', details[service]),
    note('在 ' + client.title + ' 新会话中提问。首次审批时核对 credport/resolve_target。'), text, copy, status);
  if (watching) {
    const poll = async () => {
      if (!status.isConnected) return;
      try {
        const result = await api('observe');
        if (!status.isConnected) return;
        if (result.status === 'waiting') polling = setTimeout(poll, 2000);
        else if (result.status === 'observed') {
          status.classList.add('saved');
          status.textContent = '已收到同一服务程序的匹配调用，请核对新会话中的回答。';
        } else {
          status.textContent = '未收到调用。请检查客户端工具审批，重新加载 CredPort 服务后再试。';
        }
      } catch (error) { status.textContent = error.message; }
    };
    polling = setTimeout(poll, 2000);
  }
  const remote = el('div', null, 'controls');
  for (const mode of service === 'github' ? ['api', 'ssh'] : ['api']) {
    const label = mode === 'api' ? 'API 读取' : 'SSH 登录';
    const test = button('核验 ' + label, () => {
      dialog('联网核验 ' + label, 'verify', '确认联网',
        () => ({...clientArgs(client), service, target, mode, confirm:true}), () => {
          test.textContent = label + '通过';
          test.disabled = true;
        });
      fields.append(el('p', target), note(details[service]), note(mode === 'ssh'
        ? '本次将用已保存的 SSH 私钥向 github.com 验证登录账号。'
        : '本次将用已保存的 Token 向服务商读取身份和资源，GitHub 请使用实际仓库。'),
        note('仅核验这一次，不增加客户端权限。'));
      modal.showModal();
    }, '');
    remote.append(test);
  }
  outcome.append(note('可选联网核验，结果不能证明写入或推送权限。'), remote);
}
