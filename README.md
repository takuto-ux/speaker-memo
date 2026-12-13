# 話者メモ（録音 → 話者分離 → 名前付け）

スマホでもPCでも録音でき、自宅PCの pyannote で「Aさん・Bさん…」に分け、あとから名前を付けるアプリ。
付けた名前の声は覚えて、次の録音から「〇〇さんかも」と提案します。

```
スマホ/PCのブラウザ（index.html）
   ⇅  中継スクリプト（gas/Code.gs, Google Apps Script）
Googleドライブ「SpeakerApp」フォルダ（inbox / meta / results / labels / samples）
   ⇅  Googleドライブ（パソコン版）で同期
自宅PC（pc/worker.py, pyannote）
```

## 1. 中継スクリプト（最初に1回）
1. https://script.google.com で新しいプロジェクトを作り、`gas/Code.gs` の中身を貼る
2. 関数 `setup` を選んで実行 → 権限を許可 → 実行ログに出る「合言葉」を控える（マイドライブに SpeakerApp フォルダができる）
3. デプロイ → 新しいデプロイ → 種類「ウェブアプリ」、実行ユーザー「自分」、アクセス「全員」 → 出てきた `…/exec` のURLを控える
   （URLを知っていても合言葉がないと使えません）

## 2. PC（解析役）
1. Googleドライブ（パソコン版）で マイドライブ を同期（SpeakerApp が `G:\マイドライブ\SpeakerApp` などに見える状態）
2. Python 3.10 以上と ffmpeg を入れる（例: `winget install ffmpeg`）
   NVIDIA GPU があるなら、先に PyTorch の公式ページの手順で CUDA 版 torch を入れると速くなります
3. `cd pc` → `pip install -r requirements.txt`
4. Hugging Face で
   - アカウントを作る
   - https://huggingface.co/pyannote/speaker-diarization-community-1 で利用条件に同意
   - Settings → Access Tokens で Read トークンを作る
5. `config.example.json` を `config.json` にコピーし、`drive_root` と `hf_token` を書く
6. `python worker.py` を起動したままにする（20秒ごとに新しい録音を探して解析）

## 3. スマホ / PC（録音役）
1. このページ（GitHub Pages）を開き、「設定」に中継スクリプトのURLと合言葉を入れる
2. 「録音」で録る → 停止すると自動でドライブへ送信（電波がなくても端末に残り、あとで再送）
3. 「一覧」→ 録音を開く → ▶で声を聞いて名前を入れて「名前を保存」

スマホはホーム画面に追加しておくとアプリのように使えます。録音中は画面を消さないでください。

## 設定項目（pc/config.json）
- `threshold` 声の一致とみなす似ている度合い（0〜1、既定 0.55）。誤提案が多ければ上げる
- `sample_seconds` 名前付け用の試聴サンプルの長さ（秒）
