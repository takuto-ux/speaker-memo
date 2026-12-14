/**
 * 話者分離アプリ 中継スクリプト（Google Apps Script）
 * 録音ページを配信し、Googleドライブの SpeakerApp フォルダとやり取りする。
 * 初回だけ setup() を実行してフォルダを作り、ウェブアプリとして「自分のみ」でデプロイする。
 */
const ROOT_NAME = 'SpeakerApp';
const SUBS = ['inbox', 'meta', 'results', 'labels', 'samples', 'edits'];

function setup() {
  const root = root_();
  SUBS.forEach(s => sub_(s));
  Logger.log('フォルダ: ' + root.getUrl());
}

function root_() {
  const it = DriveApp.getRootFolder().getFoldersByName(ROOT_NAME);
  return it.hasNext() ? it.next() : DriveApp.getRootFolder().createFolder(ROOT_NAME);
}
function sub_(name) {
  const r = root_();
  const it = r.getFoldersByName(name);
  return it.hasNext() ? it.next() : r.createFolder(name);
}
function file_(folder, name) {
  const it = folder.getFilesByName(name);
  return it.hasNext() ? it.next() : null;
}
function readJson_(folder, name, def) {
  const f = file_(folder, name);
  if (!f) return def;
  try { return JSON.parse(f.getBlob().getDataAsString('UTF-8')); } catch (e) { return def; }
}
function writeJson_(folder, name, obj) {
  const s = JSON.stringify(obj);
  const f = file_(folder, name);
  if (f) f.setContent(s); else folder.createFile(name, s, 'application/json');
}
function safeId_(id) {
  if (!/^[\w.-]{1,80}$/.test(id || '')) throw new Error('bad id');
  return id;
}

function doGet() {
  return HtmlService.createHtmlOutputFromFile('index')
    .setTitle('話者メモ')
    .addMetaTag('viewport', 'width=device-width,initial-scale=1')
    .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.DEFAULT);
}

/**
 * パスワード: 家計簿・スケジュールと同じく、ページから毎回送られる pass を確かめる。
 * 値はコードに書かず、プロジェクトの設定 → スクリプト プロパティ の APP_PASSWORD に入れる。
 */
function checkPass_(req) {
  const want = PropertiesService.getScriptProperties().getProperty('APP_PASSWORD');
  if (!want) throw new Error('パスワードが未設定です（スクリプト プロパティ APP_PASSWORD を入れてください）');
  if (String(req.pass || '') !== want) { Utilities.sleep(800); throw new Error('パスワードが違います'); }
}

/** ページから google.script.run.rpc(action, data) で呼ぶ */
function rpc(action, req) {
  req = req || {};
  try {
    checkPass_(req);
    switch (action) {
      case 'ping': return { ok: true };
      case 'upload': return upload_(req);
      case 'list': return list_();
      case 'get': return get_(req);
      case 'label': return label_(req);
      case 'edit': return edit_(req);
      case 'sample': return blob_(sub_('samples'), safeId_(req.id) + '_' + String(req.speaker).replace(/\W/g, '') + '.wav');
      case 'audio': return audio_(req);
      case 'names': return { ok: true, names: (readJson_(root_(), 'voices_index.json', {}).names) || [] };
      case 'delete': return delete_(req);
    }
    return { ok: false, error: 'unknown action' };
  } catch (err) {
    return { ok: false, error: (err && err.message) || String(err) };
  }
}

/** GitHub Pages など別の場所に置いたページからは POST で呼ぶ（アクセスを「全員」にしたとき用） */
function doPost(e) {
  let res;
  try {
    const req = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    res = rpc(req.action, req);
  } catch (err) {
    res = { ok: false, error: String(err) };
  }
  return ContentService.createTextOutput(JSON.stringify(res)).setMimeType(ContentService.MimeType.JSON);
}

function upload_(req) {
  const id = safeId_(req.id);
  const ext = String(req.ext || 'webm').replace(/\W/g, '').slice(0, 5);
  const inbox = sub_('inbox');
  // チャンク送信: part=0..n-1 を一時ファイルに貯め、最後に結合
  const bytes = Utilities.base64Decode(req.b64);
  if (req.parts && req.parts > 1) {
    const tmp = sub_('meta');
    tmp.createFile(Utilities.newBlob(bytes, 'application/octet-stream', '.part_' + id + '_' + req.part));
    if (req.part < req.parts - 1) return { ok: true, part: req.part };
    let all = [];
    for (let i = 0; i < req.parts; i++) {
      const f = file_(tmp, '.part_' + id + '_' + i);
      if (!f) throw new Error('part ' + i + ' がありません');
      all = all.concat(f.getBlob().getBytes());
      f.setTrashed(true);
    }
    inbox.createFile(Utilities.newBlob(all, req.mime || 'audio/webm', id + '.' + ext));
  } else {
    inbox.createFile(Utilities.newBlob(bytes, req.mime || 'audio/webm', id + '.' + ext));
  }
  writeJson_(sub_('meta'), id + '.json', { id: id, title: req.title || '', recordedAt: req.recordedAt || '', device: req.device || '', ext: ext });
  return { ok: true, id: id };
}

function list_() {
  const metaF = sub_('meta'), resF = sub_('results'), inbox = sub_('inbox');
  const items = {};
  const it = inbox.getFiles();
  while (it.hasNext()) {
    const f = it.next();
    const m = f.getName().match(/^(.+)\.([A-Za-z0-9]+)$/);
    if (!m || m[1].indexOf('.') === 0) continue;
    items[m[1]] = { id: m[1], file: f.getName(), size: f.getSize(), created: f.getDateCreated().getTime(), status: 'waiting' };
  }
  const mi = metaF.getFiles();
  while (mi.hasNext()) {
    const f = mi.next(), n = f.getName();
    if (!/\.json$/.test(n)) continue;
    const id = n.replace(/\.json$/, '');
    if (!items[id]) continue;
    try { Object.assign(items[id], JSON.parse(f.getBlob().getDataAsString('UTF-8'))); } catch (e) {}
  }
  const ri = resF.getFiles();
  while (ri.hasNext()) {
    const f = ri.next(), n = f.getName();
    if (!/\.json$/.test(n)) continue;
    const id = n.replace(/\.json$/, '');
    if (!items[id]) continue;
    try {
      const r = JSON.parse(f.getBlob().getDataAsString('UTF-8'));
      items[id].status = r.status;
      items[id].duration = r.duration;
      items[id].nSpeakers = r.speakers ? Object.keys(r.speakers).length : null;
      items[id].error = r.error;
    } catch (e) {}
  }
  const arr = Object.keys(items).map(k => items[k]).sort((a, b) => (b.created || 0) - (a.created || 0));
  return { ok: true, items: arr };
}

function get_(req) {
  const id = safeId_(req.id);
  const r = readJson_(sub_('results'), id + '.json', null);
  if (r && r.speakers) Object.keys(r.speakers).forEach(k => delete r.speakers[k].embedding);
  return { ok: true, result: r, labels: readJson_(sub_('labels'), id + '.json', {}),
           meta: readJson_(sub_('meta'), id + '.json', {}), edits: readJson_(sub_('edits'), id + '.json', {}) };
}

/** 文字起こしの手直し: edits/{id}.json に {発言の開始秒: 直した文} を貯める */
function edit_(req) {
  const id = safeId_(req.id), key = String(req.key || '');
  if (!/^\d{1,6}(\.\d{1,2})?$/.test(key)) throw new Error('bad key');
  const lock = LockService.getScriptLock(); lock.waitLock(10000);
  try {
    const edits = readJson_(sub_('edits'), id + '.json', {});
    edits[key] = String(req.text == null ? '' : req.text).slice(0, 5000);
    writeJson_(sub_('edits'), id + '.json', edits);
    return { ok: true, edits: edits };
  } finally { lock.releaseLock(); }
}

function label_(req) {
  const id = safeId_(req.id);
  const labels = {};
  Object.keys(req.labels || {}).forEach(k => {
    const v = String(req.labels[k] || '').trim().slice(0, 40);
    if (v) labels[String(k).replace(/\W/g, '')] = v;
  });
  writeJson_(sub_('labels'), id + '.json', labels);
  if (typeof req.title === 'string') {
    const meta = readJson_(sub_('meta'), id + '.json', { id: id });
    meta.title = req.title.slice(0, 100);
    writeJson_(sub_('meta'), id + '.json', meta);
  }
  return { ok: true };
}

function blob_(folder, name) {
  const f = file_(folder, name);
  if (!f) return { ok: false, error: 'ファイルがありません' };
  const b = f.getBlob();
  return { ok: true, mime: b.getContentType(), b64: Utilities.base64Encode(b.getBytes()) };
}

function audio_(req) {
  const id = safeId_(req.id);
  const it = sub_('inbox').getFiles();
  while (it.hasNext()) {
    const f = it.next();
    if (f.getName().indexOf(id + '.') === 0) {
      if (f.getSize() > 40 * 1024 * 1024) return { ok: false, error: '音声が大きすぎて送れません' };
      return blob_(sub_('inbox'), f.getName());
    }
  }
  return { ok: false, error: '音声がありません' };
}

function delete_(req) {
  const id = safeId_(req.id);
  SUBS.forEach(s => {
    const it = sub_(s).getFiles();
    while (it.hasNext()) {
      const f = it.next(), n = f.getName();
      if (n.indexOf(id + '.') === 0 || n.indexOf(id + '_') === 0) f.setTrashed(true);
    }
  });
  return { ok: true };
}
