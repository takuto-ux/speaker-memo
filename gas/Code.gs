/**
 * 話者分離アプリ 中継スクリプト（Google Apps Script）
 * スマホ/PCのWebアプリ ⇔ Googleドライブの SpeakerApp フォルダ をつなぐ。
 * 初回だけ setup() を実行し、表示された合言葉をWebアプリの設定に入れる。
 */
const ROOT_NAME = 'SpeakerApp';
const SUBS = ['inbox', 'meta', 'results', 'labels', 'samples'];

function setup() {
  const props = PropertiesService.getScriptProperties();
  let key = props.getProperty('KEY');
  if (!key) {
    key = Utilities.getUuid().replace(/-/g, '').slice(0, 20);
    props.setProperty('KEY', key);
  }
  const root = root_();
  SUBS.forEach(s => sub_(s));
  Logger.log('フォルダ: ' + root.getUrl());
  Logger.log('合言葉: ' + key);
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
function out_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
function safeId_(id) {
  if (!/^[\w.-]{1,80}$/.test(id || '')) throw new Error('bad id');
  return id;
}

function doGet() {
  return out_({ ok: true, app: 'speaker-app' });
}

function doPost(e) {
  try {
    const req = JSON.parse(e.postData.contents);
    const key = PropertiesService.getScriptProperties().getProperty('KEY');
    if (!key || req.key !== key) return out_({ ok: false, error: '合言葉が違います' });
    switch (req.action) {
      case 'ping': return out_({ ok: true });
      case 'upload': return out_(upload_(req));
      case 'list': return out_(list_());
      case 'get': return out_(get_(req));
      case 'label': return out_(label_(req));
      case 'sample': return out_(blob_(sub_('samples'), safeId_(req.id) + '_' + String(req.speaker).replace(/\W/g, '') + '.wav'));
      case 'audio': return out_(audio_(req));
      case 'names': return out_({ ok: true, names: (readJson_(root_(), 'voices_index.json', {}).names) || [] });
      case 'delete': return out_(delete_(req));
    }
    return out_({ ok: false, error: 'unknown action' });
  } catch (err) {
    return out_({ ok: false, error: String(err) });
  }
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
           meta: readJson_(sub_('meta'), id + '.json', {}) };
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
  ['inbox', 'meta', 'results', 'labels', 'samples'].forEach(s => {
    const it = sub_(s).getFiles();
    while (it.hasNext()) {
      const f = it.next(), n = f.getName();
      if (n.indexOf(id + '.') === 0 || n.indexOf(id + '_') === 0) f.setTrashed(true);
    }
  });
  return { ok: true };
}
