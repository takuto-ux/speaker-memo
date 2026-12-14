# 話者メモ（録音 → 話者分離 → 名前付け）

スマホでもPCでも録音でき、自宅PCの pyannote で「Aさん・Bさん…」に分け、あとから名前を付けるアプリ。
付けた名前の声は覚えて、次の録音から「〇〇さんかも」と提案します。

ページは次の場所から開けます。

- **スマホ:** GitHub Pages（https://takuto-ux.github.io/speaker-memo/ ）。その場でマイク録音できます
- **PC:** 解析プログラムが出す http://localhost:8765
- Apps Script の `…/exec` を直接開いても使えます（この場合はマイクが使えないので録音アプリのファイルを選ぶ）

コードは公開ですが、録音はGoogleドライブにあり、パスワードがないと読めません。

どちらも家計簿・スケジュールと同じくパスワードで開きます（端末ごとに一度入れれば覚えます）。
パスワードはコードには書かず、Apps Script は「スクリプト プロパティ」、PCは `config.json` に入れます。

```
スマホ ─ Apps Script（gas/Code.gs + index.html）─┐
                                                  Googleドライブ「SpeakerApp」（inbox / meta / results / labels / samples）
PC ── http://localhost:8765（pc/worker.py）──────┘   ⇅ Googleドライブ（パソコン版）で同期
```

Apps Script の `…/exec` を直接開いたときはGoogleの決まりでマイクを使えないため、録音アプリで録ってから追加します
（Androidは録音アプリが開く。iPhoneはボイスメモで録って「ファイルに保存」→ ページで選ぶ）。
GitHub Pages と PC のページはそのまま録音できます。

## 1. Apps Script（最初に1回）
1. https://script.google.com で新しいプロジェクトを作り、`Code.gs` に `gas/Code.gs` の中身を貼る
2. ファイルの「＋」→ HTML で `index` という名前のファイルを作り、`index.html` の中身を貼る
3. 関数 `setup` を選んで実行 → 権限を許可（マイドライブに SpeakerApp フォルダができる）
4. プロジェクトの設定（歯車）→ スクリプト プロパティを追加 → プロパティ `APP_PASSWORD`、値にパスワード → 保存
5. デプロイ → 新しいデプロイ → 種類「ウェブアプリ」、実行ユーザー「自分」、アクセスできるユーザーを選ぶ
   - 「全員」: パスワードだけで守る形（家計簿・スケジュールと同じ）。GitHub Pages から使うにはこれが必要
   - 「自分のみ」: さらにGoogleログインも必要。GitHub Pages からは使えず、複数アカウントでログインしたブラウザでは開けないことがある
6. 出てきた `…/exec` のURLをスマホで開き、ホーム画面に追加
   （index.html を直したら、Apps Script の index も貼り直して「デプロイを管理」→ 新バージョン）

### Apps Script の更新（clasp で自動）
`gas/Code.gs` や `index.html` を直したら、PCで次を実行すると Apps Script に反映され、いまのデプロイが新バージョンになります（URLは変わりません）。
```
powershell -ExecutionPolicy Bypass -File gas\deploy.ps1
```
最初に一度だけ `npm i -g @google/clasp` → `clasp login`、および https://script.google.com/home/usersettings で Apps Script API をオンにしておきます。

## 2. PC（解析とPCでの録音）
1. Googleドライブ（パソコン版）で マイドライブ を同期（SpeakerApp が `G:\マイドライブ\SpeakerApp` などに見える状態）
2. Python 3.10 以上と ffmpeg を入れる（例: `winget install ffmpeg`）
   NVIDIA GPU があるなら、先に PyTorch の公式ページの手順で CUDA 版 torch を入れると速くなります
3. `cd pc` → `pip install -r requirements.txt`
4. Hugging Face で
   - アカウントを作る
   - https://huggingface.co/pyannote/speaker-diarization-community-1 で利用条件に同意
   - Settings → Access Tokens で Read トークンを作る
5. `config.example.json` を `config.json` にコピーし、`drive_root`、`hf_token`、`password`（Apps Script と同じパスワード）を書く
6. `python worker.py` を起動したままにする（20秒ごとに新しい録音を探して解析）
7. PCで録音するときは http://localhost:8765 を開く

### PCをワンクリックで起動する
- `pc\make_shortcuts.ps1` を一度実行（右クリック →「PowerShell で実行」）すると、デスクトップに「話者メモ」と「話者メモを終了」ができます
- 「話者メモ」をダブルクリック → 黒い画面なしで解析が始まり、PCで録音するページがブラウザで開きます（動いていればページを開くだけ）
- 「話者メモを終了」で止めます。動作の記録は `pc\worker.log`
- 起動に使う Python はリポジトリ直下の `venv`（なければ通常の pythonw）

## 使い方
- 「録音」で録る（またはファイルを選ぶ）→ 自動でドライブへ送信（届かなかったら端末に残り、あとで再送）
- 「一覧」→ 録音を開く → ▶で声を聞いて名前を入れて「名前を保存」
- 名前を付けた声は覚え、次の録音から「〇〇さんかも」と提案します
- 「発言の流れ」には文字起こしが話者ごとに並びます（PCで話者分離のあとに作ります）
  - ▶でその発言の区間だけ再生、鉛筆ボタンで文字を直して「保存」（スマホ・PCどちらにも反映。ドライブの edits/ に保存）
  - 直すときはマイクボタンで声でも入力できます（使えない画面ではキーボードのマイクを使う）

## 設定項目（pc/config.json）
- `password` PCのページを開くパスワード（空だと開けません）
- `threshold` 声の一致とみなす似ている度合い（0〜1、既定 0.55）。誤提案が多ければ上げる
- `sample_seconds` 名前付け用の試聴サンプルの長さ（秒）
- `port` PCのページの番号（既定 8765）
- `transcribe` 文字起こしをするか（既定 true）。話者分離が終わったあとに続けて行い、前に解析した録音にも1件ずつ足します
- `whisper_model` 文字起こしのモデル（既定 `large-v3-turbo`、初回に約1.6GBをダウンロード）。CPUだと録音の長さと同じくらいかかるので、急ぐときは `small`（速いが精度は下がる）

## 別の場所（GitHub Pages など）にページを置くとき
`index.html` の `API_URL` に Apps Script の `…/exec` のURLを入れ、Apps Script のアクセスを「全員」にしてデプロイします。
ページは `doPost` 経由で同じパスワード付きで動きます。
