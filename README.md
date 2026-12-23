# シンプルログ（Log Simple）

[English version](README.en.md)

### [⬇ ダウンロード（最新版の exe）](https://github.com/nqf18003/log-simple/releases/latest)
リンク先のページの下にある **Assets** の `Log_Simple.exe` を押すとダウンロードできます。

固定局向けのシンプルなロギングソフトです（Windows）。ログは **ADIF**（`.adi`）で保存し、FTDX10・IC-9700 の CAT から周波数とモードを自動で取り込みます。

![画面（日本語）](screenshot.png)

## 特長
- 起動すると前回のログファイルを開きます。1 QSO 登録するたびにすぐ保存します（開いたときに `.adi.bak` を作ります）。
- ほかのソフト（HAMRS・CTESTWIN など）の ADIF も開けます。このソフトで表示しない項目も消さずに残します。
- コールサインを入れると、その局との**前回 QSO** を表示します。同じ日（UTC）・同じバンド・同じモードなら赤で **dupe** と出ます（登録はできます）。
- 日付・時刻はすべて UTC です。右下に UTC と JST の時計を表示します。

## 使い方
1. `Log_Simple.exe` を起動します。初回は「既存の ADIF を開く（はい）／新規作成（いいえ）」を選びます。新規のファイル名は今日の日付（例 `20261129.adi`）です。
2. コールサイン・RST・コメントを入れて **Enter**（または「登録」）。登録した時刻（UTC）で記録します。
   - RST は「受 → 送」の順です。Tab で コールサイン → RST受 → RST送 → コメント と進みます。
   - 「クリア」（または Esc）で入力を消します。
3. コメント欄の横の**定型文ボタン**（初期値 POTA・SOTA・WWFF・TNX QSO）で、その言葉をコメントの終わりに足します。例: 「POTA」を押して `JP-1000` と打つと「POTA JP-1000」。
4. 一覧の行をダブルクリックすると**編集**できます（編集画面にも定型文ボタンがあります）。右クリック・Delete キーで削除します。
5. コールサインとコメントの欄は右クリックで切り取り・コピー・貼り付けができます。

### 入力の決まり
- コールサインは自動で半角・大文字にします。
- コメントは**英数字と記号だけ**です（ADIF の規格に合わせるため。全角英数字は半角に直し、日本語は取り除きます）。
- バンドと周波数が合わないとき、周波数がアマチュアバンドの外のときは登録しません（TQSL でのエラーを防ぐため）。

### 注意
- 同じログファイルを 2 つのシンプルログで同時に開くことはできません（記録が消えるのを防ぐため）。
- **LoTW にアップロードした後で日時・バンド・モードを編集して送り直すと、LoTW では別の QSO として増えます。** 編集はアップロード前にしてください。
- **衛星 QSO** の PROP_MODE・SAT_NAME は入れられません。コメントに衛星名を書いておき、LoTW に送る前に手で追加してください。

## 無線機との接続
1. メニューの「**設定**」→「**無線機**」で、6 台分まで設定できます（名前・機種・COM ポート・速さ・ICOM は CI-V アドレス）。名前が空欄の行は使いません。初期値は次の 4 つです。
   - FTDX10（直結）38400 ／ FTDX10（CW最小限経由）COM21・38400
   - IC-9700（直結）115200 ／ IC-9700（CW最小限経由）COM23・115200
   - 直結の COM ポートは空欄です。無線機を USB でつないで「更新」を押し、一覧から選んでください。
2. 画面下の「無線機」で選び、「**接続**」にチェックを入れます。緑で「COM5: 7.0235 MHz CW」のように出れば接続できています。
3. 接続中はバンド・モード・周波数が自動で入ります。手で書きかえた欄は、登録するまで上書きしません。

- **USB 直結**: FTDX10 は「Enhanced COM Port」を選び、速さを本体の CAT RATE に合わせます。IC-9700 は番号の小さいほうの COM ポートです（CI-V アドレス A2、PC 側 E1）。
- **CW最小限経由**: CW最小限 FTDX10・CW最小限 IC-9700 の「中継」（com0com の仮想 COM ポート）を通して接続します。CW最小限と同時に使えます。
- 1 つの COM ポートは 1 つのソフトしか開けません。直結のときは、ほかのソフトから同じ無線機に接続できません。
- このソフトは無線機から**読むだけ**です。無線機の設定は変えません。応答がないときはオレンジで「無線機の応答なし」と出し、1 秒ごとに読み直します。
- DATA モード（FT8 など）は自動では入れません。モードを手で選んでください。

### 記録される周波数
- 記録するのは**無線機の画面に大きく表示されている周波数**です。ADIF の FREQ は本来**送信周波数**なので、送受信をずらしているときは少し違うことがあります。
  - FTDX10 の TX CLAR 使用中: 受信周波数が記録されます。
  - IC-9700 の RIT 使用中: 送信周波数が記録されます。
- FTDX10 で VFO-B を使っているときは、VFO-B の周波数とモードを読みます。
- ずれは通常数十 Hz〜数 kHz で、バンドは変わらないため、LoTW の照合には影響しません。正確な送信周波数を残したいときは、登録前に周波数を手で直してください。

## 設定（メニュー「設定」→「一般」）
- **自局コールサイン**: 全 QSO の STATION_CALLSIGN に入れます。TQSL の Station Location と同じにしてください（違うと TQSL がエラーになります）。空欄なら入れません。
- **QSL メッセージ**（初期値 TNX QSO）: 全 QSO の QSLMSG に入れます。空欄なら入れません。
- **コメントの定型文ボタン** 4 つの言葉。
- グリッドロケーター・送信出力は入れません。TQSL の Station Location で設定してください。
- メニューの「English」で英語表示に切り替わります。

## ADIF に書く項目
CALL, STATION_CALLSIGN, BAND, MODE, SUBMODE, FREQ, QSO_DATE, TIME_ON, RST_RCVD, RST_SENT, COMMENT, QSLMSG（値があるものだけ）
- USB・LSB は MODE=SSB・SUBMODE=USB/LSB、FT4 は MODE=MFSK・SUBMODE=FT4、DSTAR は MODE=DIGITALVOICE・SUBMODE=DSTAR。
- 周波数が空のときは BAND だけを書きます。
- 文字コードは UTF-8 です。Shift_JIS の ADIF（CTESTWIN など）を開いて保存すると UTF-8 になります。

## データの保存先
- 書き込むのは、選んだ ADIF ファイル（と `.bak`）、exe と同じフォルダの設定ファイル `log_simple_settings.json`、無線機の COM ポートだけです。
- インターネットには何も送りません。

## ソースから動かす・exe を作る
Python 3 が必要です。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install pyserial pyinstaller
.\.venv\Scripts\python.exe log_simple.py --selftest
.\.venv\Scripts\python.exe log_simple.py
.\.venv\Scripts\pyinstaller.exe --noconfirm --onefile --windowed --icon icon.ico --name Log_Simple log_simple.py
```

`--selftest` は、にせの無線機を相手にした自己テストです（無線機は要りません）。

## ご注意
- 八重洲無線（YAESU）・アイコム（ICOM）とは関係のない、個人が作った非公式のソフトです。
- 使用は自己責任でお願いします。大切なログは別の場所にもバックアップしてください。
- ライセンス: MIT（[LICENSE](LICENSE)）
- exe に入っている部品（Python・pyserial など）の著作権表示とライセンスは [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt) にあります。
