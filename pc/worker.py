"""話者分離ワーカー（PC側）

Googleドライブ（パソコン版）で同期している SpeakerApp フォルダを見張り、
inbox/ に入った録音を pyannote で話者分離して results/ に書き出す。
labels/ に付けた名前から声を覚え（voices.json）、次の録音で名前を提案する。

使い方:  python worker.py            （常駐して見張る）
         python worker.py --once     （1回だけ処理して終わる）
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
AUDIO_EXT = {".webm", ".ogg", ".oga", ".mp4", ".m4a", ".mp3", ".wav", ".aac", ".flac", ".3gp", ".amr"}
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
    cfg["hf_token"] = cfg.get("hf_token") or os.environ.get("HF_TOKEN", "")
    root = Path(cfg["drive_root"])
    for sub in ("inbox", "meta", "results", "labels", "samples"):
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
        })
        print(f"完了: {path.name}（{len(order)}人, {time.time() - t0:.0f}秒）")
    except Exception as ex:
        write_json(rp, {"id": rid, "status": "error", "error": str(ex)[:500]})
        print(f"エラー: {path.name}: {ex}")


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


def labels_stamp(root):
    return max([p.stat().st_mtime for p in (root / "labels").glob("*.json")] + [0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    root = cfg["root"]
    print(f"見張るフォルダ: {root}")
    last_labels = -1
    while True:
        st = labels_stamp(root)
        if st != last_labels:
            voices = rebuild_voices(root)
            refresh_suggestions(root, voices, cfg["threshold"])
            last_labels = st
        for p in pending(root):
            process(cfg, p)
        if args.once:
            break
        time.sleep(cfg["poll_seconds"])


if __name__ == "__main__":
    main()
