"""話者分離ワーカー（PC側）

Googleドライブ（パソコン版）で同期している SpeakerApp フォルダを見張り、
inbox/ に入った録音を pyannote で話者分離して results/ に書き出す。
labels/ に付けた名前から声を覚え（voices.json）、次の録音で名前を提案する。

PC で録音するときは http://localhost:8765 を開く（このプログラムがページを配信する）。

使い方:  python worker.py            （常駐して見張る）
         python worker.py --once     （1回だけ処理して終わる）
"""
import argparse
import base64
import hmac
import json
import re
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import math
import os
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
AUDIO_EXT = {".webm", ".mov", ".ogg", ".oga", ".mp4", ".m4a", ".mp3", ".wav", ".aac", ".flac", ".3gp", ".amr"}
SR = 16000
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


# ---------- 設定 ----------
def load_config():
    p = HERE / "config.json"
    if not p.exists():
        sys.exit("config.json がありません。config.example.json をコピーして作ってください。")
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.setdefault("threshold", 0.55)
    cfg.setdefault("poll_seconds", 20)
    cfg.setdefault("sample_seconds", 8)
    cfg.setdefault("port", 8765)
    cfg.setdefault("transcribe", True)
    cfg.setdefault("whisper_model", "large-v3-turbo")
    cfg["hf_token"] = cfg.get("hf_token") or os.environ.get("HF_TOKEN", "")
    root = Path(cfg["drive_root"])
    for sub in ("inbox", "meta", "results", "labels", "samples", "edits"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    cfg["root"] = root
    return cfg


# ---------- 入出力 ----------
def read_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(p, data):
    p = Path(p)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def decode_audio(path):
    """ffmpeg で 16kHz モノラル float32 に変換して numpy 配列で返す"""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
           "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True)
    if out.returncode != 0:
        raise RuntimeError("ffmpeg で読み込めません: " + out.stderr.decode(errors="ignore")[-300:])
    return np.frombuffer(out.stdout, dtype=np.float32).copy()


def write_wav(path, audio):
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


# ---------- 話者分離 ----------
_pipeline = None


def get_pipeline(cfg):
    global _pipeline
    if _pipeline is None:
        import torch
        from pyannote.audio import Pipeline
        print("pyannote のモデルを読み込み中…")
        _pipeline = Pipeline.from_pretrained(
            "pyannote/speaker-diarization-community-1", token=cfg["hf_token"])
        if torch.cuda.is_available():
            _pipeline.to(torch.device("cuda"))
            print("GPU で動かします")
    return _pipeline


def diarize(cfg, audio):
    """戻り値: (segments[(start,end,raw_label)], {raw_label: embedding or None})"""
    import torch
    out = get_pipeline(cfg)({"waveform": torch.from_numpy(audio)[None, :], "sample_rate": SR})
    ann = getattr(out, "exclusive_speaker_diarization", None) or getattr(out, "speaker_diarization", out)
    full = getattr(out, "speaker_diarization", ann)
    segs = [(float(t.start), float(t.end), str(s)) for t, _, s in ann.itertracks(yield_label=True)]
    embs = {}
    E = getattr(out, "speaker_embeddings", None)
    if E is not None:
        for i, lab in enumerate(full.labels()):
            if i < len(E):
                embs[str(lab)] = E[i]
    return segs, embs


# ---------- 文字起こし（faster-whisper） ----------
_whisper = None


def get_whisper(cfg):
    global _whisper
    if _whisper is None:
        import torch
        from faster_whisper import WhisperModel
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"文字起こしモデル（{cfg['whisper_model']}）を読み込み中…（初回はダウンロードに時間がかかります）")
        _whisper = WhisperModel(cfg["whisper_model"], device=dev,
                                compute_type="float16" if dev == "cuda" else "int8")
    return _whisper


def speaker_at(segs, s, e):
    """[s,e] と一番長く重なる話者。重ならなければ一番近い区間の話者"""
    best, over = None, 0.0
    for a, b, L in segs:
        o = min(b, e) - max(a, s)
        if o > over:
            best, over = L, o
    if best is None and segs:
        mid = (s + e) / 2
        best = min(segs, key=lambda x: 0 if x[0] <= mid <= x[1] else min(abs(x[0] - mid), abs(x[1] - mid)))[2]
    return best or "?"


def transcribe(cfg, audio, segs):
    """segs: [(start, end, letter)] → [{"s","e","sp","text"}]（同じ話者の続きはまとめる）"""
    parts, _ = get_whisper(cfg).transcribe(
        audio, language="ja", word_timestamps=True, vad_filter=True, beam_size=5,
        condition_on_previous_text=False)
    out = []
    for seg in parts:
        words = [(float(w.start), float(w.end), w.word) for w in (seg.words or [])] or [(float(seg.start), float(seg.end), seg.text)]
        for s, e, t in words:
            if not t.strip():
                continue
            L = speaker_at(segs, s, e)
            last = out[-1] if out else None
            if last and last["sp"] == L and s - last["e"] < 1.5:
                last["text"] += t
                last["e"] = round(e, 2)
            else:
                out.append({"s": round(s, 2), "e": round(e, 2), "sp": L, "text": t})
    for u in out:
        u["text"] = u["text"].strip()
    return [u for u in out if u["text"]]


def add_transcript(cfg, rp, audio=None):
    """解析済み（done）の結果に文字起こしを足す。失敗しても話者分離の結果はそのまま"""
    res = read_json(rp)
    if not res or res.get("status") != "done":
        return
    t0 = time.time()
    print(f"文字起こし開始: {rp.stem}")
    try:
        if audio is None:
            src = cfg["root"] / "inbox" / (res.get("file") or "")
            if not res.get("file") or not src.exists():
                raise FileNotFoundError("元の音声が見つかりません")
            audio = decode_audio(src)
        segs = [(x["s"], x["e"], x["sp"]) for x in res.get("segments", [])]
        tr = transcribe(cfg, audio, segs)
        upd = {"transcript": tr, "transcriptStatus": "done", "transcriptError": None}
        print(f"文字起こし完了: {rp.stem}（{len(tr)}発言, {time.time() - t0:.0f}秒）")
    except Exception as ex:
        upd = {"transcriptStatus": "error", "transcriptError": str(ex)[:300]}
        print(f"文字起こしエラー: {rp.stem}: {ex}")
    res = read_json(rp)  # 処理中に書き換わっていても最新に足す（削除されていたら何もしない）
    if res and res.get("status") == "done":
        res.update(upd)
        write_json(rp, res)


def needs_transcript(root):
    out = []
    for rp in sorted((root / "results").glob("*.json")):
        r = read_json(rp)
        if r and r.get("status") == "done" and r.get("transcriptStatus") not in ("done", "error"):
            out.append(rp)
    return out


# ---------- 声の照合 ----------
def unit(v):
    v = np.asarray(v, dtype=np.float64)
    if v.size == 0 or not np.all(np.isfinite(v)):
        return None
    n = np.linalg.norm(v)
    return v / n if n > 0 else None


def suggest(speakers, voices, threshold):
    """speakers: {letter: emb(list)} → {letter: {"name", "score"}}（1人の名前は1話者まで）"""
    cents = {}
    for name, lst in voices.items():
        vs = [u for u in (unit(e) for e in lst) if u is not None]
        if vs:
            c = unit(np.mean(vs, axis=0))
            if c is not None:
                cents[name] = c
    pairs = []
    for letter, emb in speakers.items():
        u = unit(emb) if emb is not None else None
        if u is None:
            continue
        for name, c in cents.items():
            pairs.append((float(u @ c), letter, name))
    pairs.sort(reverse=True)
    res, used_l, used_n = {}, set(), set()
    for score, letter, name in pairs:
        if score < threshold or letter in used_l or name in used_n:
            continue
        res[letter] = {"name": name, "score": round(score, 3)}
        used_l.add(letter)
        used_n.add(name)
    return res


def rebuild_voices(root):
    """labels/ と results/ から voices.json を作り直す（名前の変更・取り消しも反映）"""
    voices = {}
    for lp in sorted((root / "labels").glob("*.json")):
        labels = read_json(lp, {}) or {}
        res = read_json(root / "results" / lp.name, {}) or {}
        sp = res.get("speakers", {})
        for letter, name in labels.items():
            name = (name or "").strip()
            emb = (sp.get(letter) or {}).get("embedding")
            if name and emb is not None and unit(emb) is not None:
                voices.setdefault(name, []).append(emb)
    for name in voices:
        voices[name] = voices[name][-30:]
    write_json(root / "voices.json", voices)
    write_json(root / "voices_index.json", {"names": sorted(voices), "updated": time.time()})
    return voices


def refresh_suggestions(root, voices, threshold):
    for rp in (root / "results").glob("*.json"):
        res = read_json(rp)
        if not res or res.get("status") != "done":
            continue
        embs = {k: v.get("embedding") for k, v in res.get("speakers", {}).items()}
        new = suggest(embs, voices, threshold)
        if new != res.get("suggestions", {}):
            res["suggestions"] = new
            write_json(rp, res)


# ---------- 1件の処理 ----------
def process(cfg, path):
    root = cfg["root"]
    rid = path.stem
    rp = root / "results" / f"{rid}.json"
    meta = read_json(root / "meta" / f"{rid}.json", {}) or {}
    print(f"解析開始: {path.name}")
    write_json(rp, {"id": rid, "status": "processing", "started": time.time()})
    t0 = time.time()
    try:
        audio = decode_audio(path)
        segs, embs = diarize(cfg, audio)
        order = []
        for _, _, lab in sorted(segs):
            if lab not in order:
                order.append(lab)
        letter = {lab: (LETTERS[i] if i < 26 else f"S{i}") for i, lab in enumerate(order)}
        speakers = {}
        for lab in order:
            L = letter[lab]
            mine = sorted([s for s in segs if s[2] == lab], key=lambda s: s[1] - s[0], reverse=True)
            total = sum(e - s for s, e, _ in mine)
            # 名前付け用の試聴サンプル（長い発話から最大 sample_seconds 秒）
            clip, need = [], int(cfg["sample_seconds"] * SR)
            for s, e, _ in mine:
                if need <= 0:
                    break
                a = audio[int(s * SR):int(e * SR)][:need]
                clip.append(a)
                clip.append(np.zeros(int(0.3 * SR), dtype=np.float32))
                need -= len(a)
            if clip:
                write_wav(root / "samples" / f"{rid}_{L}.wav", np.concatenate(clip))
            emb = embs.get(lab)
            speakers[L] = {"total": round(total, 2),
                           "embedding": None if emb is None or unit(emb) is None else [round(float(x), 6) for x in emb]}
        voices = read_json(root / "voices.json", {}) or {}
        sugg = suggest({k: v["embedding"] for k, v in speakers.items()}, voices, cfg["threshold"])
        write_json(rp, {
            "id": rid, "status": "done", "title": meta.get("title", ""),
            "recordedAt": meta.get("recordedAt"), "file": path.name,
            "duration": round(len(audio) / SR, 2), "processedAt": time.time(),
            "elapsed": round(time.time() - t0, 1),
            "segments": [{"s": round(s, 2), "e": round(e, 2), "sp": letter[lab]} for s, e, lab in sorted(segs)],
            "speakers": speakers, "suggestions": sugg,
            "transcriptStatus": "pending" if cfg["transcribe"] else "off",
        })
        print(f"完了: {path.name}（{len(order)}人, {time.time() - t0:.0f}秒）")
    except Exception as ex:
        write_json(rp, {"id": rid, "status": "error", "error": str(ex)[:500]})
        print(f"エラー: {path.name}: {ex}")
        return
    if cfg["transcribe"]:
        add_transcript(cfg, rp, audio)


def pending(root):
    out = []
    for p in sorted((root / "inbox").iterdir()):
        if p.suffix.lower() not in AUDIO_EXT or p.name.startswith("."):
            continue
        res = read_json(root / "results" / f"{p.stem}.json")
        if res and res.get("status") in ("done", "error"):
            continue
        # 同期途中のファイルを避ける: 5秒間サイズが変わらないものだけ
        try:
            if time.time() - p.stat().st_mtime < 5:
                continue
        except FileNotFoundError:
            continue
        out.append(p)
    return out



# ---------- PC用のページとAPI（localhost のみ） ----------
_edit_lock = threading.Lock()

ID_RE = re.compile(r"^[\w.-]{1,80}$")


def _sid(x):
    if not ID_RE.match(str(x or "")):
        raise ValueError("bad id")
    return str(x)


def _b64file(p):
    p = Path(p)
    if not p.exists():
        return {"ok": False, "error": "ファイルがありません"}
    mime = {".wav": "audio/wav", ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".mp3": "audio/mpeg",
            ".ogg": "audio/ogg", ".webm": "audio/webm"}.get(p.suffix.lower(), "application/octet-stream")
    return {"ok": True, "mime": mime, "b64": base64.b64encode(p.read_bytes()).decode()}


def check_pass(cfg, req):
    want = str(cfg.get("password") or "")
    if not want:
        return "パスワードが未設定です（config.json の password を入れてください）"
    if not hmac.compare_digest(str(req.get("pass") or "").encode(), want.encode()):
        time.sleep(0.8)
        return "パスワードが違います"
    return None


def api(cfg, req):
    err = check_pass(cfg, req)
    if err:
        return {"ok": False, "error": err}
    root, a = cfg["root"], req.get("action")
    if a == "ping":
        return {"ok": True}
    if a == "upload":
        rid = _sid(req.get("id"))
        ext = re.sub(r"\W", "", str(req.get("ext") or "webm"))[:5]
        tmpdir = HERE / ".uploads"
        tmpdir.mkdir(exist_ok=True)
        part, parts = int(req.get("part", 0)), int(req.get("parts", 1))
        tmp = tmpdir / f"{rid}.{ext}"
        with open(tmp, "wb" if part == 0 else "ab") as f:
            f.write(base64.b64decode(req["b64"]))
        if part < parts - 1:
            return {"ok": True, "part": part}
        write_json(root / "meta" / f"{rid}.json", {"id": rid, "title": req.get("title", ""),
                   "recordedAt": req.get("recordedAt", ""), "device": req.get("device", ""), "ext": ext})
        shutil.move(str(tmp), root / "inbox" / f"{rid}.{ext}")
        return {"ok": True, "id": rid}
    if a == "list":
        items = {}
        for p in (root / "inbox").iterdir():
            if p.suffix.lower() in AUDIO_EXT and not p.name.startswith("."):
                st = p.stat()
                items[p.stem] = {"id": p.stem, "file": p.name, "size": st.st_size,
                                 "created": int(st.st_mtime * 1000), "status": "waiting"}
        for rid, it in items.items():
            it.update(read_json(root / "meta" / f"{rid}.json", {}) or {})
            r = read_json(root / "results" / f"{rid}.json")
            if r:
                it.update(status=r.get("status"), duration=r.get("duration"), error=r.get("error"),
                          nSpeakers=len(r["speakers"]) if r.get("speakers") else None)
        return {"ok": True, "items": sorted(items.values(), key=lambda x: -x.get("created", 0))}
    if a == "get":
        rid = _sid(req.get("id"))
        r = read_json(root / "results" / f"{rid}.json")
        if r and r.get("speakers"):
            for v in r["speakers"].values():
                v.pop("embedding", None)
        return {"ok": True, "result": r, "labels": read_json(root / "labels" / f"{rid}.json", {}),
                "meta": read_json(root / "meta" / f"{rid}.json", {}),
                "edits": read_json(root / "edits" / f"{rid}.json", {})}
    if a == "edit":  # 文字起こしの手直し（Apps Script の edit_ と同じ形）
        rid = _sid(req.get("id"))
        key = str(req.get("key") or "")
        if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", key):
            return {"ok": False, "error": "bad key"}
        with _edit_lock:
            ep = root / "edits" / f"{rid}.json"
            edits = read_json(ep, {}) or {}
            edits[key] = str(req.get("text") or "")[:5000]
            write_json(ep, edits)
        return {"ok": True, "edits": edits}
    if a == "label":
        rid = _sid(req.get("id"))
        labels = {re.sub(r"\W", "", k): str(v).strip()[:40] for k, v in (req.get("labels") or {}).items() if str(v).strip()}
        write_json(root / "labels" / f"{rid}.json", labels)
        if isinstance(req.get("title"), str):
            mp = root / "meta" / f"{rid}.json"
            meta = read_json(mp, {"id": rid}) or {"id": rid}
            meta["title"] = req["title"][:100]
            write_json(mp, meta)
        return {"ok": True}
    if a == "sample":
        return _b64file(root / "samples" / f"{_sid(req.get('id'))}_{re.sub(chr(92) + 'W', '', str(req.get('speaker')))}.wav")
    if a == "audio":
        rid = _sid(req.get("id"))
        for p in (root / "inbox").glob(f"{rid}.*"):
            return _b64file(p)
        return {"ok": False, "error": "音声がありません"}
    if a == "names":
        return {"ok": True, "names": (read_json(root / "voices_index.json", {}) or {}).get("names", [])}
    if a == "delete":
        rid = _sid(req.get("id"))
        for sub in ("inbox", "meta", "results", "labels", "samples", "edits"):
            for p in (root / sub).iterdir():
                if p.name.startswith(rid + ".") or p.name.startswith(rid + "_"):
                    p.unlink()
        return {"ok": True}
    return {"ok": False, "error": "unknown action"}


def start_server(cfg):
    page = HERE.parent / "index.html"

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, page.read_bytes(), "text/html; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path != "/api":
                return self._send(404, b"not found", "text/plain")
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                res = api(cfg, req)
            except Exception as ex:
                res = {"ok": False, "error": str(ex)}
            self._send(200, json.dumps(res, ensure_ascii=False).encode(), "application/json")

    srv = ThreadingHTTPServer(("127.0.0.1", cfg["port"]), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"PCで録音するページ: http://localhost:{cfg['port']}")
    return srv


def labels_stamp(root):
    return max([p.stat().st_mtime for p in (root / "labels").glob("*.json")] + [0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    root = cfg["root"]
    print(f"見張るフォルダ: {root}")
    if not args.once:
        start_server(cfg)
    last_labels = -1
    while True:
        st = labels_stamp(root)
        if st != last_labels:
            voices = rebuild_voices(root)
            refresh_suggestions(root, voices, cfg["threshold"])
            last_labels = st
        for p in pending(root):
            process(cfg, p)
        if cfg["transcribe"]:  # 前に解析した録音にも、1件ずつ文字起こしを足す
            for rp in needs_transcript(root)[:1]:
                add_transcript(cfg, rp)
        if args.once:
            break
        time.sleep(cfg["poll_seconds"])


if __name__ == "__main__":
    main()

