# デスクトップに「話者メモ」（起動）と「話者メモを終了」のショートカットを作る
# 使い方: pc フォルダで右クリック →「PowerShell で実行」、または  powershell -ExecutionPolicy Bypass -File make_shortcuts.ps1
$pc = $PSScriptRoot
$root = Split-Path $pc -Parent
$pyw = Join-Path $root 'venv\Scripts\pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = (Get-Command pythonw.exe -ErrorAction Stop).Source }
$ico = Join-Path $pc 'speaker-memo.ico'
$desk = [Environment]::GetFolderPath('Desktop')
$sh = New-Object -ComObject WScript.Shell

function New-Link($name, $script, $desc) {
  $l = $sh.CreateShortcut((Join-Path $desk "$name.lnk"))
  $l.TargetPath = $pyw
  $l.Arguments = '"' + (Join-Path $pc $script) + '"'
  $l.WorkingDirectory = $pc
  $l.IconLocation = "$ico,0"
  $l.Description = $desc
  $l.Save()
}
New-Link '話者メモ' 'launch.pyw' '解析を起動して、PCで録音するページを開く'
New-Link '話者メモを終了' 'stop.pyw' '話者メモの解析を終了する'
Write-Host "デスクトップにショートカットを作りました: $desk"
