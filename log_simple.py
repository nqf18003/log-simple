"""シンプルログ（Log Simple）— 家（固定局）用のログソフト。

ログは ADIF（.adi）。起動すると前回のファイルを開く。無線機（FTDX10・IC-9700）から周波数とモードを読む（読むだけ）。
CW最小限シリーズの中継（com0com）経由でも、USB 直結でもつなげる。

糸（スレッド）は 2 つ:
  - 画面の糸（tkinter）。ログ・入力・ファイルの保存はすべてここ。
  - 無線機の糸（RadioWorker）。1 秒ごとに周波数とモードを読み、結果を ui_q に積む。画面の糸が 50 ms ごとに受け取る。
データは ADIF ファイル（パソコンの中）と無線機の COM ポートにだけ書く。ネットには何も送らない。

自己テスト: python log_simple.py --selftest
"""
import copy
import datetime as dt
import hashlib
import json
import math
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import unicodedata
from tkinter import filedialog, messagebox, ttk

try:
    import serial
    import serial.tools.list_ports
except ImportError:      # 自己テストの ADIF の部分は pyserial なしでも動く
    serial = None

APP_VER = "0.1.1"
POLL_SEC = 1.0           # 無線機を読む間隔
NO_REPLY_COUNT = 3       # 続けて返事が無ければ「返事なし」と出す
GREEN, ORANGE, RED, GRAY = "#2e7d32", "#e65100", "#c62828", "#666666"
# 字はすべて Yu Gothic UI（Windows 10 以降にある。英語版 Windows でも同じ見た目にする）
FONT = "Yu Gothic UI"

# 無線機の一覧。足すときはここに書く（kind: yaesu = CAT、icom = CI-V）。
RADIOS = {
    "FTDX10": {"kind": "yaesu", "port": "COM21", "baud": 38400},
    "IC-9700": {"kind": "icom", "port": "COM23", "baud": 115200, "addr": 0xA2, "ctrl": 0xE1},
}
BAUDS = [4800, 9600, 19200, 38400, 57600, 115200]

# 無線機の登録（つなぎ方の組み合わせ）。設定の画面の「無線機」で PROFILE_SLOTS 台分まで登録できる。
# 名前が空の行は使わない。同じ機種を直結と CW最小限経由で 2 つ登録して、下のリストボックスで切り替える。
PROFILE_SLOTS = 6
DEFAULT_PROFILES = [
    {"name": "FTDX10（直結）", "model": "FTDX10", "port": "", "baud": 38400},      # 直結の COM ポートはパソコンごとに違うので空欄
    {"name": "FTDX10（CW最小限経由）", "model": "FTDX10", "port": "COM21", "baud": 38400},
    {"name": "IC-9700（直結）", "model": "IC-9700", "port": "", "baud": 115200, "addr": 0xA2, "ctrl": 0xE1},
    {"name": "IC-9700（CW最小限経由）", "model": "IC-9700", "port": "COM23", "baud": 115200, "addr": 0xA2, "ctrl": 0xE1},
]


def blank_profile():
    return {"name": "", "model": "FTDX10", "port": "", "baud": 38400, "addr": 0xA2, "ctrl": 0xE1}


def fill_profile(p):
    """足りない項目を機種の初めの値で埋める"""
    out = blank_profile()
    model = p.get("model") if p.get("model") in RADIOS else "FTDX10"
    out.update({k: v for k, v in RADIOS[model].items() if k != "kind"})
    out.update(p)
    out["model"] = model
    return out

# ADIF のバンド（MHz）
BANDS = [
    ("2190m", 0.1357, 0.1378), ("630m", 0.472, 0.479), ("160m", 1.8, 2.0), ("80m", 3.5, 4.0),
    ("60m", 5.06, 5.45), ("40m", 7.0, 7.3), ("30m", 10.1, 10.15), ("20m", 14.0, 14.35),
    ("17m", 18.068, 18.168), ("15m", 21.0, 21.45), ("12m", 24.89, 24.99), ("10m", 28.0, 29.7),
    ("6m", 50.0, 54.0), ("2m", 144.0, 148.0), ("1.25m", 222.0, 225.0), ("70cm", 420.0, 450.0),
    ("23cm", 1240.0, 1300.0), ("13cm", 2300.0, 2450.0),
]
BAND_NAMES = [b[0] for b in BANDS]

# 画面のモード → ADIF の (MODE, SUBMODE)
UI_MODES = ["CW", "USB", "LSB", "AM", "FM", "RTTY", "FT8", "FT4", "DSTAR"]
UI_TO_ADIF = {"USB": ("SSB", "USB"), "LSB": ("SSB", "LSB"), "FT4": ("MFSK", "FT4"),
              "DSTAR": ("DIGITALVOICE", "DSTAR")}
PHONE = {"USB", "LSB", "SSB", "AM", "FM", "DSTAR", "DIGITALVOICE"}

# 無線機のモード → 画面のモード（None = 自動で入れない。DATA など）
YAESU_MODES = {"1": "LSB", "2": "USB", "3": "CW", "4": "FM", "5": "AM", "6": "RTTY", "7": "CW",
               "8": None, "9": "RTTY", "A": None, "B": "FM", "C": None, "D": "AM", "E": None, "F": None}
ICOM_MODES = {0x00: "LSB", 0x01: "USB", 0x02: "AM", 0x03: "CW", 0x04: "RTTY", 0x05: "FM",
              0x07: "CW", 0x08: "RTTY", 0x17: "DSTAR"}

# ADIF の欄の順番
ADIF_ORDER = ["CALL", "STATION_CALLSIGN", "BAND", "MODE", "SUBMODE", "FREQ", "MY_GRIDSQUARE", "MY_SOTA_REF", "MY_SIG",
              "MY_SIG_INFO", "QSO_DATE", "TIME_ON", "RST_RCVD", "RST_SENT", "SOTA_REF", "SIG", "SIG_INFO", "GRIDSQUARE",
              "COMMENT", "QSLMSG", "TX_PWR"]

DEFAULT_TEMPLATES =["POTA", "SOTA", "WWFF", "TNX QSO"]

# 画面の文字（日本語, 英語）
TEXTS = {
    "app_name": ("シンプルログ", "Log Simple"),
    "m_file": ("ファイル", "File"),
    "m_new": ("新規…", "New..."),
    "m_open": ("開く…", "Open..."),
    "m_quit": ("終了", "Exit"),
    "m_settings_item": ("設定", "Settings"),
    "m_lang": ("English", "日本語"),
    "c_date": ("日付", "Date"),
    "c_time": ("時刻", "Time"),
    "c_call": ("コールサイン", "Call"),
    "c_rsts": ("RST送", "RST S"),
    "c_rstr": ("RST受", "RST R"),
    "c_band": ("バンド", "Band"),
    "c_mode": ("モード", "Mode"),
    "c_freq": ("周波数 (MHz)", "Freq (MHz)"),
    "c_comment": ("コメント", "Comment"),
    "b_log": ("登録 (Enter)", "Log (Enter)"),
    "b_clear": ("クリア (Esc)", "Clear (Esc)"),
    "past": ("前回 QSO", "Last QSO"),
    "first": ("初 QSO", "First QSO"),
    "radio": ("無線機", "Radio"),
    "connect": ("接続", "Connect"),
    "st_off": ("未接続", "Not connected"),
    "st_noprofile": ("無線機が未設定です（設定 → 無線機）", "No radio set up (Settings > Radio)"),
    "st_noport": ("COM ポートが未設定です（設定 → 無線機）", "No COM port set (Settings > Radio)"),
    "st_opening": ("{port} を開いています…", "Opening {port}..."),
    "st_open_fail": ("{port} を開けません（3 秒ごとに再試行）", "Cannot open {port} (retrying every 3 s)"),
    "st_noreply": ("{port}: 無線機の応答なし（CW最小限は接続中ですか）", "{port}: no response from the radio (is CW Simple connected?)"),
    "st_ok": ("{port}: {freq} MHz {mode}", "{port}: {freq} MHz {mode}"),
    "st_lost": ("{port} が切断されました。再試行します", "{port} disconnected. Retrying"),
    "clock": ("UTC {utc}（JST {jst}）", "UTC {utc} (JST {jst})"),
    "no_file": ("（ファイルなし）", "(no file)"),
    "qso_count": ("{n} QSO", "{n} QSOs"),
    # 設定の画面
    "s_title": ("設定", "Settings"),
    "s_station": ("全 QSO の STATION_CALLSIGN に入れます。TQSL の Station Location と同じにしてください（空欄なら入れません）。",
                  "Written to STATION_CALLSIGN of every QSO. Must match your TQSL Station Location (blank = not written)."),
    "s_mycall": ("自局コールサイン", "My callsign"),

    "s_qslmsg": ("QSL メッセージ（全 QSO の QSLMSG に入れます）", "QSL message (written to QSLMSG of every QSO)"),
    "s_templates": ("コメントの定型文ボタン（4 つ）", "Comment template buttons (4)"),

    "ok": ("OK", "OK"),
    "cancel": ("キャンセル", "Cancel"),
    # 無線機の設定
    "s_tab_general": ("一般", "General"),
    "s_tab_radio": ("無線機", "Radio"),
    "r_name": ("名前（空欄の行は使わない）", "Name (blank = unused)"),
    "r_model": ("機種", "Model"),
    "r_port": ("COM ポート", "COM port"),
    "r_refresh": ("更新", "Refresh"),
    "r_baud": ("速さ (bps)", "Baud rate"),
    "r_addr": ("CI-V", "CI-V"),
    "r_ctrl": ("PC 側", "PC"),
    "r_hint_addr": ("CI-V・PC 側 = ICOM の CI-V アドレス（16 進数）。IC-9700 は A2・E1。",
                    "CI-V / PC = ICOM CI-V addresses (hex). IC-9700: A2 / E1."),
    "r_hint_yaesu": ("FTDX10: USB 直結は「Enhanced COM Port」を選び、速さは本体の CAT RATE に合わせます。CW最小限経由は COM21（COM20 の相手）。",
                     "FTDX10: for direct USB choose the \"Enhanced COM Port\" and match CAT RATE. Via CW Simple: COM21 (pair of COM20)."),
    "r_hint_icom": ("IC-9700: USB 直結は番号の小さいほうの COM ポートを選びます。CW最小限経由は COM23（COM22 の相手）。",
                    "IC-9700: for direct USB choose the lower-numbered COM port. Via CW Simple: COM23 (pair of COM22)."),
    "e_addr": ("CI-V アドレスは 16 進数 2 桁（例 A2）で入れてください。", "Enter the CI-V address as 2 hex digits (e.g. A2)."),
    # 編集
    "ed_title": ("QSO の編集", "Edit QSO"),
    "ed_date": ("日付 UTC (YYYYMMDD)", "Date UTC (YYYYMMDD)"),
    "ed_time": ("時刻 UTC (HHMM か HHMMSS)", "Time UTC (HHMM or HHMMSS)"),
    "e_date": ("正しい日付を 8 桁の数字（例 20261129）で入れてください。", "Enter a valid date as 8 digits (e.g. 20261129)."),
    "e_time": ("正しい時刻を 4 桁か 6 桁の数字（例 2105）で入れてください。", "Enter a valid time as 4 or 6 digits (e.g. 2105)."),
    "menu_edit": ("編集…", "Edit..."),
    "menu_delete": ("削除…", "Delete..."),
    "menu_cut": ("切り取り", "Cut"),
    "menu_copy": ("コピー", "Copy"),
    "menu_paste": ("貼り付け", "Paste"),
    "menu_selall": ("すべて選択", "Select All"),
    "q_delete": ("この QSO を削除しますか？\n\n{desc}", "Delete this QSO?\n\n{desc}"),
    # お知らせ
    "m_need_call": ("コールサインを入れてください。", "Enter a callsign."),
    "m_need_band": ("バンドを選ぶか、周波数を入れてください。", "Choose a band or enter a frequency."),
    "m_freq_outside": ("周波数 {f} MHz はアマチュアバンドの外です。周波数を直してください。",
                       "{f} MHz is outside the amateur bands. Please correct the frequency."),
    "m_band_mismatch": ("バンドと周波数が合いません（{f} MHz は {fb}。バンドは {band}）。どちらかを直してください。",
                        "Band and frequency do not match ({f} MHz is {fb}, band is {band}). Please correct one."),
    "m_ascii_only": ("コメントには英数字と記号だけ入れられます（日本語は不可）。", "Comment accepts only ASCII letters, digits and symbols."),
    "m_need_mode": ("モードを選んでください。", "Choose a mode."),
    "m_bad_freq": ("周波数が読めません（例 7.0235 か 7023.5）: {f}", "Cannot read the frequency (e.g. 7.0235 or 7023.5): {f}"),
    "m_logged": ("登録しました: {qso}", "Logged: {qso}"),
    "m_saved_fail": ("保存できませんでした（ほかのソフトが開いているかもしれません）。\n{e}\n\n"
                     "QSO は画面に残っています。次の登録のときにもう一度保存します。",
                     "Could not save the file (another program may be using it).\n{e}\n\n"
                     "The QSO is kept and will be saved again with the next one."),
    "q_discard": ("保存できていない変更があります。このまま進めると消えます。\n\n保存せずに進めますか？",
                  "Some changes have not been saved and will be lost.\n\nContinue without saving?"),
    "m_in_use": ("このファイルは、もう 1 つのシンプルログで開いています。\n{path}",
                 "This file is already open in another Log Simple window.\n{path}"),
    "m_open_fail": ("ファイルを開けませんでした: {e}", "Could not open the file: {e}"),
    "m_opened": ("開きました: {path}（{n} QSO）", "Opened: {path} ({n} QSOs)"),
    "m_created": ("新しいログを作りました: {path}", "Created a new log: {path}"),
    "m_missing": ("前回のファイルが見つかりません:\n{path}", "The last file was not found:\n{path}"),
    "q_start": ("ログファイルを選んでください。\n\nはい: 今ある ADIF を開く\nいいえ: 新しく作る",
                "Choose a log file.\n\nYes: open an existing ADIF\nNo: create a new one"),
    "m_deleted": ("削除しました: {call}", "Deleted: {call}"),
    "m_edited": ("編集しました: {call}", "Edited: {call}"),
}


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


SETTINGS_PATH = os.path.join(app_dir(), "log_simple_settings.json")


# ================================================================ ADIF

def _decode(b):
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("cp932", errors="replace")


def _rest_is_blank(data, pos):
    """pos から次の '<' までが空白だけか"""
    j = data.find(b"<", pos)
    if j < 0:
        j = len(data)
    return not data[pos:j].strip()


def parse_adif(data):
    """ADIF のバイト列 → レコードの list（各レコードは {欄の名前（大文字）: 値} の dict。並びは元のまま）。
    長さはバイト数で数える。合わないとき（文字数で数えたソフト）は文字数でも試す。"""
    pos = 0
    low = data.lower()
    if not data.lstrip().startswith(b"<"):
        i = low.find(b"<eoh>")
        pos = i + 5 if i >= 0 else 0
    records, cur = [], {}
    n = len(data)
    while pos < n:
        i = data.find(b"<", pos)
        if i < 0:
            break
        j = data.find(b">", i)
        if j < 0:
            break
        tag = data[i + 1:j].decode("ascii", errors="replace")
        pos = j + 1
        parts = tag.split(":")
        name = parts[0].strip().upper()
        if name == "EOR":
            if cur:
                records.append(cur)
            cur = {}
            continue
        if name == "EOH":
            cur = {}
            continue
        if len(parts) < 2:
            continue
        try:
            ln = int(parts[1])
        except ValueError:
            continue
        if ln < 0:           # 壊れた長さ
            continue
        raw = data[pos:pos + ln]
        end = pos + ln
        if not _rest_is_blank(data, end):
            # 文字数で数えて書かれた（UTF-8 の日本語など）かもしれない
            txt = data[pos:pos + ln * 4].decode("utf-8", errors="ignore")
            if len(txt) >= ln:
                cand = txt[:ln].encode("utf-8")
                if data[pos:pos + len(cand)] == cand and _rest_is_blank(data, pos + len(cand)):
                    raw, end = cand, pos + len(cand)
        cur[name] = _decode(raw)
        pos = end
    if cur.get("CALL"):      # 最後の QSO に <EOR> が無いファイル
        records.append(cur)
    return records


def read_adif(path):
    with open(path, "rb") as f:
        return parse_adif(f.read())


def adif_field(name, value):
    v = str(value)
    return f"<{name}:{len(v.encode('utf-8'))}>{v} "


def default_file_name(folder, today=None):
    """新しいログの名前: 今日の年月日（20261129.adi）。同じ名前があれば 20261129(1).adi、(2)…"""
    d = (today or dt.date.today()).strftime("%Y%m%d")
    name, n = f"{d}.adi", 0
    while os.path.exists(os.path.join(folder, name)):
        n += 1
        name = f"{d}({n}).adi"
    return name


def ordered(r):
    """欄を ADIF_ORDER の順番に並べる。ほかの欄（QSLMSG・TX_PWR・知らない欄）はその後ろに元の順で。"""
    out = {k: r[k] for k in ADIF_ORDER if k in r}
    out.update((k, v) for k, v in r.items() if k not in out)
    return out


def format_adif(records):
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d %H%M%S")
    head = ("ADIF written by Log Simple\n" + adif_field("ADIF_VER", "3.1.4") + adif_field("PROGRAMID", "Log Simple")
            + adif_field("PROGRAMVERSION", APP_VER) + adif_field("CREATED_TIMESTAMP", stamp) + "<EOH>\n")
    lines = [head]
    for r in records:
        lines.append("".join(adif_field(k, v) for k, v in ordered(r).items() if v != "") + "<EOR>\n")
    return "".join(lines)


def write_adif(path, records):
    """一時ファイルに書いてから置きかえる（途中で止まっても元のファイルが壊れないように）。
    OneDrive などが一瞬つかんでいることがあるので、何回かやり直す。"""
    text = format_adif(records).encode("utf-8")
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".logsimple_", suffix=".tmp", dir=folder)
    with os.fdopen(fd, "wb") as f:
        f.write(text)
    last = None
    for _ in range(6):
        try:
            os.replace(tmp, path)
            return
        except OSError as e:
            last = e
            time.sleep(0.2)
    try:
        os.remove(tmp)
    except OSError:
        pass
    raise last


def lock_name(path):
    p = os.path.normcase(os.path.realpath(path))
    return "Local\\LogSimple_" + hashlib.sha1(p.encode("utf-8", "surrogatepass")).hexdigest()


def _kernel32():
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return ctypes, k


def lock_file(path):
    """同じログを 2 つの窓で開かないための印（Windows の名前付きミューテックス。落ちても Windows が片づける）。
    → 印（使えない環境では 0）。もう使われていれば None。"""
    try:
        ctypes, k = _kernel32()
        ctypes.set_last_error(0)
        h = k.CreateMutexW(None, False, lock_name(path))
        if h and ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
            k.CloseHandle(h)
            return None
        return h or 0
    except Exception:
        return 0


def unlock_file(h):
    if h:
        _kernel32()[1].CloseHandle(h)


# ================================================================ 周波数・バンド・モード

def band_of_mhz(mhz):
    for name, lo, hi in BANDS:
        if lo <= mhz <= hi:
            return name
    return None


def parse_freq(text):
    """入れた文字 → Hz（読めなければ None、空なら 0）。MHz として見てバンドに入ればそのまま、
    入らず kHz として見て入れば kHz。どちらにも入らなければ MHz として扱う。"""
    s = unicodedata.normalize("NFKC", text).strip().replace(",", "")
    if not s:
        return 0
    try:
        v = float(s)
    except ValueError:
        return None
    if not math.isfinite(v) or v <= 0:
        return None
    if band_of_mhz(v) is None and band_of_mhz(v / 1000) is not None:
        v /= 1000
    return int(round(v * 1e6))


def fmt_mhz(hz):
    """Hz → ADIF の FREQ（MHz。小数は 3〜6 けた）"""
    s = f"{hz / 1e6:.6f}".rstrip("0")
    whole, _, frac = s.partition(".")
    return f"{whole}.{frac.ljust(3, '0')}"


def band_freq_error(band, hz):
    """BAND と FREQ が合わなければ (お知らせのキー, 入れる値) を返す。合えば None。
    TQSL（LoTW）で止まる・まちがったバンドで入るのを防ぐ。"""
    if not hz:
        return None
    b = band_of_mhz(hz / 1e6)
    if b is None:
        return "m_freq_outside", {"f": fmt_mhz(hz)}
    if b != band.lower():
        return "m_band_mismatch", {"f": fmt_mhz(hz), "fb": b, "band": band.lower()}
    return None


def ascii_only(s):
    """ADIF に書く文字（COMMENT・QSLMSG・定型文）を英数字・記号だけにする。全角の英数字は半角に直し、日本語は取り除く
    （.adi の決まりは英数字）。"""
    s = unicodedata.normalize("NFKC", s)
    return "".join(ch for ch in s if " " <= ch <= "~")


def ui_to_adif(m):
    m = m.strip().upper()
    return UI_TO_ADIF.get(m, (m, ""))


def adif_to_ui(mode, submode):
    sub = (submode or "").upper()
    return sub or (mode or "").upper()


def default_rst(ui_mode):
    return "59" if ui_mode.upper() in PHONE else "599"


def norm_call(s):
    """半角・大文字にし、空白・改行・タブを消す（貼り付けた文字にも）"""
    return "".join(unicodedata.normalize("NFKC", s).upper().split())


def base_call(call):
    """JA1ABC/P → JA1ABC（'/' で区切った中で一番長いもの）"""
    parts = [p for p in call.upper().split("/") if p]
    return max(parts, key=len) if parts else call.upper()


# ================================================================ 無線機

def port_sort_key(name):
    digits = "".join(ch for ch in name if ch.isdigit())
    return (0 if name.upper().startswith("COM") else 1, int(digits) if digits else 0, name)


def registry_serial_ports():
    """HARDWARE\\DEVICEMAP\\SERIALCOMM の COM ポート（com0com の仮想 COM は pyserial の一覧に出ないことがある）"""
    try:
        import winreg
    except ImportError:
        return {}
    found = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as k:
            i = 0
            while True:
                try:
                    dev, port, _ = winreg.EnumValue(k, i)
                except OSError:
                    break
                found[str(port)] = str(dev)
                i += 1
    except OSError:
        pass
    return found


def list_serial_ports():
    desc = {}
    if serial:
        for p in serial.tools.list_ports.comports():
            desc[p.device] = p.description or ""
    for port, dev in registry_serial_ports().items():
        if port not in desc:
            desc[port] = "com0com (virtual COM)" if "com0com" in dev.lower() else dev
    return [f"{n}  {desc[n]}".strip() for n in sorted(desc, key=port_sort_key)]


def open_serial(port, baud, rts=False):
    s = serial.Serial()
    s.port = port if port.upper().startswith("COM") else "\\\\.\\" + port
    s.baudrate = baud
    s.timeout = 0.1
    s.write_timeout = 0.5     # com0com は相手が開いていないと書き込みが止まるので短く
    s.rtscts = False
    s.dsrdtr = False
    # DTR は下げたまま開く（本体の USB SEND・USB キーイング・PTT に割り当てていると送信してしまうため）。
    # RTS は YAESU だけ上げる: FTDX10 は RTS が下がっていると CAT に答えない（実機で確認。CW最小限 FTDX10 も上げている）。
    # ICOM は下げたまま（IC-9700 は下げたままで答える）。
    s.dtr = False
    s.rts = rts
    s.open()
    return s


def bcd_to_hz(b):
    hz, scale = 0, 1
    for x in b:
        hz += (x & 0x0F) * scale
        scale *= 10
        hz += (x >> 4) * scale
        scale *= 10
    return hz


class FrameParser:
    """届いたバイトを FE … FD のかたまりに分ける（頭の FE がいくつあっても FE FE にそろえる）"""

    def __init__(self):
        self.buf = bytearray()

    def push(self, data):
        out = []
        for b in data:
            self.buf.append(b)
            if b == 0xFD:
                i = self.buf.find(0xFE)
                if i >= 0:
                    j = i
                    while j < len(self.buf) and self.buf[j] == 0xFE:
                        j += 1
                    out.append(b"\xFE\xFE" + bytes(self.buf[j:]))
                self.buf = bytearray()
            if len(self.buf) > 512:
                self.buf = bytearray()
        return out


def _timeout_errors():
    errs = [TimeoutError]
    if serial:
        errs.append(serial.SerialTimeoutException)
    return tuple(errs)


class RadioWorker(threading.Thread):
    """無線機の糸。COM ポートを開き、POLL_SEC ごとに周波数とモードを読んで post(("…", …)) で知らせる。読むだけ。"""

    def __init__(self, name, cfg, post, opener=None):
        super().__init__(daemon=True)
        self.name_ = name
        self.cfg = dict(cfg)
        self.post = lambda m: post((self, m))   # どの糸からの知らせか分かるように
        self.opener = opener or open_serial
        self.stop_ev = threading.Event()
        self.ser = None
        self.parser = FrameParser()
        self.freq = None
        self.mode_code = None
        self.data_on = False
        self.data_seen = False       # DATA モードの問い合わせに答えたことがある
        self.data_miss = 0

    def stop(self):
        self.stop_ev.set()

    def run(self):
        miss = 0
        port = self.cfg["port"]
        while not self.stop_ev.is_set():
            if self.ser is None:
                self.post(("opening", port))
                try:
                    self.ser = self.opener(port, int(self.cfg["baud"]), self.cfg["kind"] == "yaesu")
                except Exception as e:
                    self.post(("open_fail", port, str(e)))
                    self.stop_ev.wait(3)
                    continue
                miss = 0
            try:
                res = self.query()
            except _timeout_errors():
                res = None
            except Exception as e:
                self._close()
                self.post(("lost", port, str(e)))
                self.stop_ev.wait(2)
                continue
            if res:
                miss = 0
                self.post(("data", port, res[0], res[1]))
            else:
                miss += 1
                if miss >= NO_REPLY_COUNT:
                    self.post(("noreply", port))
            self.stop_ev.wait(POLL_SEC)
        self._close()

    def _close(self):
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None

    def query(self):
        return self.query_icom() if self.cfg["kind"] == "icom" else self.query_yaesu()

    # ---- YAESU（CAT）
    def yaesu_ask(self, cmd, head, wait=0.6):
        """CAT の命令を送り、head で始まる返事（; の前まで）を返す。来なければ None。"""
        ser = self.ser
        ser.reset_input_buffer()
        ser.write(cmd)
        buf = b""
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline and not self.stop_ev.is_set():
            d = ser.read(ser.in_waiting or 1)
            if not d:
                continue
            buf += d
            while b";" in buf:
                msg, buf = buf.split(b";", 1)
                m = msg.decode("ascii", errors="ignore").strip()
                if m.startswith(head):
                    return m
        return None

    def query_yaesu(self):
        # FTDX10 の A/B ボタンは「使う VFO」を切り替える。IF はいつも VFO-A なので、
        # 先に VS（VS0＝A、VS1＝B）で聞き、B なら OI（VFO-B の情報。IF と同じ形）を読む。
        # VS に答えないときは、今までどおり IF（VFO-A）を読む。
        vs = self.yaesu_ask(b"VS;", "VS", 0.3)
        use_b = vs is not None and vs[2:3] == "1"
        m = self.yaesu_ask(b"OI;" if use_b else b"IF;", "OI" if use_b else "IF")
        # 返事: 周波数は 6〜14 文字目、モードは 22 文字目
        if m and len(m) >= 22 and m[5:14].isdigit():
            return int(m[5:14]), YAESU_MODES.get(m[21])
        return None

    # ---- ICOM（CI-V）
    def civ(self, *body):
        return bytes([0xFE, 0xFE, self.cfg["addr"], self.cfg["ctrl"], *body, 0xFD])

    def _take(self, f):
        """届いたかたまりを見る。本体が自分から知らせるもの（00・01）はいつでも使う。"""
        if len(f) < 6 or f[3] != self.cfg["addr"] or f[2] not in (0x00, self.cfg["ctrl"]):
            return False      # こだま（自分が送ったもの）やほかあては受け流す
        cmd = f[4]
        if cmd in (0x00, 0x03) and len(f) >= 11:
            self.freq = bcd_to_hz(f[5:10])
        elif cmd in (0x01, 0x04) and len(f) >= 7:
            self.mode_code = f[5]
        elif cmd == 0x1A and len(f) >= 8 and f[5] == 0x06:
            self.data_on = f[6] != 0x00
        return True

    def ask(self, body, cmds):
        """命令を送り、返事（cmds のどれかで始まる、または FA=できません）を待つ。来なければ False。"""
        ser = self.ser
        ser.write(self.civ(*body))
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline and not self.stop_ev.is_set():
            d = ser.read(ser.in_waiting or 1)
            if not d:
                continue
            got = False
            for f in self.parser.push(d):
                if self._take(f) and f[2] == self.cfg["ctrl"]:
                    if f[4] == 0xFA or bytes(f[4:4 + len(cmds[0])]) in cmds:
                        got = True
            if got:
                return True
        return False

    def query_icom(self):
        if not self.ask([0x03], [b"\x03"]):
            return None
        self.ask([0x04], [b"\x04"])
        if self.ask([0x1A, 0x06], [b"\x1A\x06"]):
            self.data_seen = True
        else:
            # DATA かどうか分からない回は、モードを入れない（DATA なのに USB などに変えてしまわないように）。
            # 一度も答えない無線機なら、あきらめて DATA でないとみなす。
            self.data_miss += 1
            if self.data_seen or self.data_miss < NO_REPLY_COUNT:
                return self.freq, None
        mode = None if self.data_on else ICOM_MODES.get(self.mode_code)
        return self.freq, mode


# ================================================================ 日本語入力

_IME_SAVED = {}   # 日本語入力を切り離したウィンドウ → 元の入力のしくみ（あとで戻す）


def _imm():
    import ctypes
    from ctypes import wintypes
    user32, imm32 = ctypes.windll.user32, ctypes.windll.imm32
    user32.GetFocus.restype = wintypes.HWND
    imm32.ImmAssociateContext.argtypes = [wintypes.HWND, ctypes.c_void_p]
    imm32.ImmAssociateContext.restype = ctypes.c_void_p
    return user32, imm32


def entry_menu(entry, t):
    """入力欄の右クリックのメニュー（切り取り・コピー・貼り付け・すべて選択）。t は言葉を引く関数。
    貼り付けは Tk の <<Paste>>（選んだ文字を置きかえる）。貼った文字は欄の見張り（コールサイン・COMMENT）が直す。"""
    def select_all():
        entry.select_range(0, "end")
        entry.icursor("end")

    def popup(e):
        entry.focus_set()
        m = tk.Menu(entry, tearoff=False)
        m.add_command(label=t("menu_cut"), command=lambda: entry.event_generate("<<Cut>>"))
        m.add_command(label=t("menu_copy"), command=lambda: entry.event_generate("<<Copy>>"))
        m.add_command(label=t("menu_paste"), command=lambda: entry.event_generate("<<Paste>>"))
        m.add_separator()
        m.add_command(label=t("menu_selall"), command=select_all)
        m.tk_popup(e.x_root, e.y_root)
        return "break"

    entry.bind("<Button-3>", popup)
    return popup


def ime_block():
    """今入力しているところ（メインの画面の欄すべてと QSO を直す画面。COMMENT も）では日本語入力を使わない。
    オン・オフを切り替えると、そのたびに「日本語入力オフ」のバーが出て前回 QSO の段に重なるので、
    切り替えずに日本語入力のしくみ（入力コンテキスト）をウィンドウから外す。Windows 以外では何もしない。"""
    try:
        user32, imm32 = _imm()
        hwnd = user32.GetFocus()
        if hwnd and hwnd not in _IME_SAVED:
            _IME_SAVED[hwnd] = imm32.ImmAssociateContext(hwnd, None)
    except Exception:
        pass


# ================================================================ 画面

def visible_geometry(g):
    """覚えていた窓の位置。タイトルバーがどのモニターにも出ないなら、大きさだけ返す。"""
    m = re.fullmatch(r"(\d+)x(\d+)(?:\+(-?\d+)\+(-?\d+))?", g if isinstance(g, str) else "")
    if not m:
        return "980x640"
    if m[3] is None:
        return g
    w, x, y = int(m[1]), int(m[3]), int(m[4])
    try:
        import ctypes
        from ctypes import wintypes
        f = ctypes.WinDLL("user32").MonitorFromRect
        f.argtypes, f.restype = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD], wintypes.HANDLE
        margin = min(60, w // 3)
        bar = wintypes.RECT(x + margin, y + 5, x + w - margin, y + 25)
        if not f(ctypes.byref(bar), 0):
            return f"{m[1]}x{m[2]}"
    except Exception:
        pass
    return g


class App(tk.Tk):
    def __init__(self, settings_path=SETTINGS_PATH, test=False):
        super().__init__()
        self.test = test
        self.settings_path = settings_path
        try:
            self.iconbitmap(default=sys.executable if getattr(sys, "frozen", False)
                            else os.path.join(app_dir(), "icon.ico"))
        except Exception:
            pass
        self.settings = self.load_settings()
        self.lang = "en" if self.settings.get("lang") == "en" else "ja"
        self.i18n = []                 # (部品, キー)。言語を切り替えたら書きかえる
        self.path = None
        self.records = []
        self.dirty = False             # 保存に失敗した記録がある
        self.lock = ("", 0)            # 開いているログの印（lock_file）
        self.test_answer = True        # 自己テストでの確認の答え
        self.worker = None
        self.radio_opener = None       # 自己テストでにせ無線機を入れる
        self.radio_state = {"freq": None, "mode": None}
        self.manual = set()            # 手で書きかえた欄（band・mode・freq）。登録するまで無線機で上書きしない
        self.ui_q = queue.Queue()
        self.status_key = ("st_off", {}, GRAY)
        self.msg_key = None
        self._call_busy = False
        self._comment_busy = False

        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):   # ふつうの字は Yu Gothic UI 9
            tkfont.nametofont(name).configure(family=FONT, size=9)
        self.title(self.t("app_name"))
        self.geometry(visible_geometry(self.settings.get("geometry")))
        self.minsize(820, 520)
        self.build()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.pump_job = self.after(50, self.pump)
        if not test:
            self.after(100, self.startup_open)
            if self.settings.get("connect"):
                self.after(300, lambda: (self.connect_var.set(True), self.connect_changed()))

    # ---------------- 設定
    def load_settings(self):
        s = {}
        try:
            with open(self.settings_path, encoding="utf-8") as f:
                s = json.load(f)
        except Exception:
            pass
        s.setdefault("templates", list(DEFAULT_TEMPLATES))
        s["templates"] = (list(s["templates"]) + [""] * 4)[:4]
        s.setdefault("qslmsg", "TNX QSO")
        s.setdefault("my_call", "")
        s.pop("my_grid", None)      # 前の版の設定（グリッド・送信出力）を消す。グリッドは TQSL の Station Location で決める
        s.pop("tx_pwr", None)
        s.pop("time_utc", None)     # 前の版の設定（UTC と JST の切り替え）を消す。表示は UTC だけ
        if "profiles" not in s:
            s["profiles"] = [dict(p) for p in DEFAULT_PROFILES]
            # 前の版（機種ごとに 1 つ）の設定から、選んでいた機種と COM ポートに合う登録を選ぶ
            old, olds = s.pop("radio", None), s.pop("radios", {})
            s["profile"] = 0
            if old in RADIOS:
                port = olds.get(old, {}).get("port")
                cands = [i for i, p in enumerate(s["profiles"]) if p["model"] == old]
                s["profile"] = next((i for i in cands if s["profiles"][i]["port"] == port), cands[0] if cands else 0)
        profs = [fill_profile(p) for p in s["profiles"][:PROFILE_SLOTS]]
        s["profiles"] = profs + [blank_profile() for _ in range(PROFILE_SLOTS - len(profs))]
        s.setdefault("profile", 0)
        return s

    def used_profiles(self):
        """名前のある登録の番号の list"""
        return [i for i, p in enumerate(self.settings["profiles"]) if p["name"].strip()]

    def refresh_radio_box(self):
        """下のリストボックスを登録に合わせる。選んでいた登録が無くなったら最初のものにする。"""
        self.prof_map = self.used_profiles()
        names = [self.settings["profiles"][i]["name"] for i in self.prof_map]
        self.radio_box["values"] = names
        cur = self.settings.get("profile", 0)
        if cur not in self.prof_map:
            cur = self.prof_map[0] if self.prof_map else -1
            self.settings["profile"] = cur
        self.radio_var.set(self.settings["profiles"][cur]["name"] if cur >= 0 else "")

    def current_profile(self):
        i = self.settings.get("profile", -1)
        return fill_profile(self.settings["profiles"][i]) if 0 <= i < len(self.settings["profiles"]) and i in self.used_profiles() else None

    def save_settings(self):
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    # ---------------- 言語
    def t(self, key, **kw):
        s = TEXTS[key][1 if self.lang == "en" else 0]
        return s.format(**kw) if kw else s

    def tw(self, widget, key, opt="text"):
        self.i18n.append((widget, key, opt))
        widget.config(**{opt: self.t(key)})
        return widget

    def toggle_lang(self):
        self.lang = "ja" if self.lang == "en" else "en"
        self.settings["lang"] = self.lang
        self.save_settings()
        for w, key, opt in self.i18n:
            try:
                w.config(**{opt: self.t(key)})
            except tk.TclError:
                pass
        self.build_menu()
        self.set_headings()
        self.refresh_tree()
        self.update_title()
        self.show_status(*self.status_key)
        self.update_dupe()
        if self.msg_key:
            self.say(self.msg_key[0], self.msg_key[1], self.msg_dupe_on, **self.msg_kw)

    # ---------------- 画面を作る
    def build(self):
        self.build_menu()
        root = ttk.Frame(self, padding=6)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        # ログ
        lf = ttk.Frame(root)
        lf.grid(row=0, column=0, sticky="nsew")
        lf.columnconfigure(0, weight=1)
        lf.rowconfigure(0, weight=1)
        self.cols = ("date", "time", "call", "rstr", "rsts", "band", "mode", "freq", "comment")   # RST は受 → 送（入力欄と同じ）
        self.tree = ttk.Treeview(lf, columns=self.cols, show="headings", selectmode="browse", takefocus=False)
        widths = {"date": 100, "time": 80, "call": 110, "rsts": 50, "rstr": 50, "band": 55, "mode": 60, "freq": 85, "comment": 300}
        for c in self.cols:
            self.tree.column(c, width=widths[c], stretch=(c == "comment"), anchor="w")
        self.set_headings()
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.bind("<Double-1>", lambda e: self.edit_selected())
        self.tree.bind("<Delete>", lambda e: self.delete_selected())
        self.tree.bind("<Button-3>", self.tree_menu)

        # 入力
        inp = ttk.Frame(root)
        inp.grid(row=1, column=0, sticky="w", pady=(6, 0))
        big = (FONT, 13)
        self.call_var = tk.StringVar()
        self.rsts_var = tk.StringVar(value="599")
        self.rstr_var = tk.StringVar(value="599")
        self.band_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="CW")
        self.freq_var = tk.StringVar()
        self.comment_var = tk.StringVar()
        # RST は 受 → 送 の順（相手のレポートを先にもらう順）。
        # Tab の順番は作った順なので、受 を先に作る。
        for i, key in enumerate(("c_call", "c_rstr", "c_rsts", "c_band", "c_mode", "c_freq")):
            self.tw(ttk.Label(inp), key).grid(row=0, column=i, sticky="w", padx=3)
        self.call_entry = ttk.Entry(inp, textvariable=self.call_var, width=13, font=big)
        self.rstr_entry = ttk.Entry(inp, textvariable=self.rstr_var, width=5, font=big)
        self.rsts_entry = ttk.Entry(inp, textvariable=self.rsts_var, width=5, font=big)
        self.band_box = ttk.Combobox(inp, textvariable=self.band_var, values=BAND_NAMES, width=6, font=big, takefocus=False)
        self.mode_box = ttk.Combobox(inp, textvariable=self.mode_var, values=UI_MODES, width=6, font=big, takefocus=False)
        self.freq_entry = ttk.Entry(inp, textvariable=self.freq_var, width=10, font=big, takefocus=False)
        for i, w in enumerate((self.call_entry, self.rstr_entry, self.rsts_entry, self.band_box, self.mode_box, self.freq_entry)):
            w.grid(row=1, column=i, sticky="w", padx=3)
        # 登録（大きめ）とクリアを入力の 1 段目の右に並べる
        # 登録の字は Yu Gothic UI Semibold（日本語もすっきり太い）
        ttk.Style(self).configure("Log.TButton", font=(FONT + " Semibold", 13), padding=(10, 4))
        bf = ttk.Frame(inp)
        bf.grid(row=1, column=6, sticky="w", padx=(8, 0))
        self.log_btn = self.tw(ttk.Button(bf, command=self.log_qso, takefocus=False, width=10, style="Log.TButton"), "b_log")
        self.log_btn.pack(side="left")
        self.clear_btn = self.tw(ttk.Button(bf, command=self.clear_input, takefocus=False, width=12), "b_clear")
        self.clear_btn.pack(side="left", padx=(6, 0))

        self.tw(ttk.Label(inp), "c_comment").grid(row=3, column=0, sticky="w", padx=3, pady=(6, 0))
        self.comment_entry = ttk.Entry(inp, textvariable=self.comment_var, width=34, font=big)
        self.comment_entry.grid(row=4, column=0, columnspan=4, sticky="ew", padx=3)
        tf = ttk.Frame(inp)
        tf.grid(row=4, column=4, columnspan=2, sticky="w", padx=3)
        self.tpl_buttons = []
        for i in range(4):
            b = ttk.Button(tf, takefocus=False, width=-8, command=lambda i=i: self.add_template(i))
            b.pack(side="left", padx=2)
            self.tpl_buttons.append(b)
        self.update_templates()

        # 前回 QSO（いちばん新しい 1 件だけ）と重複
        pf = ttk.Frame(inp)
        pf.grid(row=2, column=0, columnspan=7, sticky="w", padx=3, pady=(6, 0))   # コールサインの段とコメントの間
        self.tw(ttk.Label(pf, foreground=GRAY), "past").pack(side="left")
        self.past_lbl = tk.Label(pf, text="", anchor="w")
        self.past_lbl.pack(side="left", padx=(8, 0))
        self.dupe_lbl = tk.Label(pf, text="", fg=RED, font=(FONT, 10, "bold"))
        self.dupe_lbl.pack(side="left", padx=(8, 0))

        # 無線機
        rf = ttk.Frame(root)
        rf.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.tw(ttk.Label(rf), "radio").pack(side="left")
        self.radio_var = tk.StringVar()
        self.radio_box = ttk.Combobox(rf, textvariable=self.radio_var, width=26, state="readonly", takefocus=False)
        self.refresh_radio_box()
        self.radio_box.pack(side="left", padx=4)
        self.radio_box.bind("<<ComboboxSelected>>", lambda e: self.radio_changed())
        self.connect_var = tk.BooleanVar(value=False)
        self.tw(ttk.Checkbutton(rf, variable=self.connect_var, command=self.connect_changed, takefocus=False), "connect").pack(side="left", padx=8)
        self.status_lbl = tk.Label(rf, text="", anchor="w")
        self.status_lbl.pack(side="left", padx=10)
        # 右端に時計（UTC と日本時間の目安）
        self.clock_lbl = tk.Label(rf, text="", fg=GRAY)
        self.clock_lbl.pack(side="right")
        self.clock_job = None
        self.tick_clock()
        self.show_status(*self.status_key)

        # お知らせ
        mf = ttk.Frame(root)
        mf.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        self.msg_lbl = tk.Label(mf, text="", fg=GRAY, anchor="w")
        self.msg_lbl.pack(side="left")
        self.msg_dupe = tk.Label(mf, text="", fg=RED, font=(FONT, 10, "bold"))   # 登録した交信が重複なら「dupe」
        self.msg_dupe.pack(side="left", padx=(6, 0))

        # 入力の動き
        self.call_var.trace_add("write", lambda *a: self.call_changed())
        for w in (self.call_entry, self.rsts_entry, self.rstr_entry, self.freq_entry):
            w.bind("<FocusIn>", lambda e: self.after_idle(ime_block), add="+")
        self.comment_entry.bind("<FocusIn>", lambda e: self.after_idle(ime_block), add="+")   # COMMENT も日本語は使わない
        self.comment_var.trace_add("write", lambda *a: self.comment_changed())
        for w in (self.call_entry, self.comment_entry):        # 右クリックで切り取り・コピー・貼り付け
            entry_menu(w, self.t)
        for w in (self.call_entry, self.rsts_entry, self.rstr_entry, self.comment_entry, self.freq_entry, self.band_box, self.mode_box):
            w.bind("<Return>", lambda e: (self.log_qso(), "break")[1])
            w.bind("<KP_Enter>", lambda e: (self.log_qso(), "break")[1])
            w.bind("<Escape>", lambda e: (self.clear_input(), "break")[1])
        self.bind_typed(self.freq_entry, self.freq_var, self.freq_typed)
        self.bind_typed(self.band_box, self.band_var, self.band_typed)
        self.bind_typed(self.mode_box, self.mode_var, self.mode_typed)
        self.band_box.bind("<<ComboboxSelected>>", lambda e: self.band_typed())
        self.mode_box.bind("<<ComboboxSelected>>", lambda e: self.mode_typed())
        self.call_entry.focus_set()
        self.update_title()
        self.update_dupe()

    def bind_typed(self, widget, var, func):
        """キーで中身が変わったときだけ func を呼ぶ（矢印・Shift などでは呼ばない）"""
        def key(e):
            before = var.get()
            self.after_idle(lambda: func() if var.get() != before else None)
        widget.bind("<Key>", key)

    def build_menu(self):
        m = tk.Menu(self)
        fm = tk.Menu(m, tearoff=False)
        fm.add_command(label=self.t("m_new"), command=self.new_file)
        fm.add_command(label=self.t("m_open"), command=self.open_dialog)
        fm.add_separator()
        fm.add_command(label=self.t("m_quit"), command=self.on_close)
        m.add_cascade(label=self.t("m_file"), menu=fm)
        m.add_command(label=self.t("m_settings_item"), command=self.settings_dialog)   # 押すとすぐ設定の画面
        m.add_command(label=self.t("m_lang"), command=self.toggle_lang)
        self.config(menu=m)

    def set_headings(self):
        keys = {"date": "c_date", "time": "c_time", "call": "c_call", "rsts": "c_rsts", "rstr": "c_rstr",
                "band": "c_band", "mode": "c_mode", "freq": "c_freq", "comment": "c_comment"}
        for c in self.cols:
            label = self.t(keys[c])
            if c in ("date", "time"):
                label += " (UTC)"
            self.tree.heading(c, text=label)

    def tick_clock(self):
        """時計を 1 秒ごとに書きかえる。日本時間はパソコンの時刻設定に関係なく UTC+9。"""
        now = dt.datetime.now(dt.timezone.utc)
        self.clock_lbl.config(text=self.t("clock", utc=now.strftime("%H:%M"), jst=(now + dt.timedelta(hours=9)).strftime("%H:%M")))
        self.clock_job = self.after(1000, self.tick_clock)

    def update_templates(self):
        for b, txt in zip(self.tpl_buttons, self.settings["templates"]):
            b.config(text=txt or "—", state=("normal" if txt.strip() else "disabled"))

    def update_title(self):
        name = os.path.basename(self.path) if self.path else self.t("no_file")
        self.title(f"{self.t('app_name')} {APP_VER} — {name} ({self.t('qso_count', n=len(self.records))})")

    def say(self, key, color=GRAY, dupe=False, **kw):
        self.msg_key = (key, color)
        self.msg_kw = kw
        self.msg_dupe_on = dupe
        self.msg_lbl.config(text=self.t(key, **kw), fg=color)
        self.msg_dupe.config(text="dupe" if dupe else "")

    def show_status(self, key, kw, color):
        self.status_key = (key, kw, color)
        self.status_lbl.config(text=self.t(key, **kw), foreground=color)

    def alert(self, key, **kw):
        if self.test:
            self.last_alert = key
            return
        messagebox.showwarning(self.t("app_name"), self.t(key, **kw), parent=self)

    def confirm(self, key, **kw):
        if self.test:
            return self.test_answer
        return messagebox.askyesno(self.t("app_name"), self.t(key, **kw), parent=self)

    # ---------------- ファイル
    def startup_open(self):
        last = self.settings.get("last_file")
        if last and os.path.exists(last):
            self.open_file(last)
            return
        if last:
            messagebox.showinfo(self.t("app_name"), self.t("m_missing", path=last), parent=self)
        ans = messagebox.askyesnocancel(self.t("app_name"), self.t("q_start"), parent=self)
        if ans is True:
            self.open_dialog()
        elif ans is False:
            self.new_file()

    def open_dialog(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("ADIF", "*.adi *.adif"), ("*", "*.*")],
                                       initialdir=self.initial_dir())
        if p:
            self.open_file(p)

    def initial_dir(self):
        last = self.settings.get("last_file")
        return os.path.dirname(last) if last else os.path.expanduser("~")

    def new_file(self):
        folder = self.initial_dir()
        p = filedialog.asksaveasfilename(parent=self, defaultextension=".adi", initialdir=folder,
                                         initialfile=default_file_name(folder), filetypes=[("ADIF", "*.adi *.adif")])
        if not p:
            return False
        return self.create_file(p)

    def leave_ok(self):
        """今のログを離れてよいか。保存できていない変更があれば、もう一度保存し、だめなら確かめる。"""
        if not (self.dirty and self.path) or self.save():
            return True
        return self.confirm("q_discard")

    def get_lock(self, p):
        """→ (名前, 印)。別の窓が開いていれば知らせて None"""
        name = lock_name(p)
        if name == self.lock[0]:
            return self.lock
        h = lock_file(p)
        if h is None:
            self.alert("m_in_use", path=p)
            return None
        return name, h

    def drop_lock(self, lock):
        if lock is not self.lock:
            unlock_file(lock[1])

    def keep_lock(self, lock):
        old, self.lock = self.lock, lock
        self.drop_lock(old)

    def create_file(self, p):
        if not self.leave_ok():
            return False
        lock = self.get_lock(p)
        if lock is None:
            return False
        try:
            write_adif(p, [])
        except Exception as e:
            self.drop_lock(lock)
            self.alert("m_open_fail", e=e)
            return False
        self.keep_lock(lock)
        self.set_file(p, [])
        self.say("m_created", path=p)
        return True

    def open_file(self, p):
        if not self.leave_ok():
            return False
        lock = self.get_lock(p)
        if lock is None:
            return False
        try:
            recs = read_adif(p)
            shutil.copy2(p, p + ".bak")       # 開いたときの予備のコピー
        except Exception as e:
            self.drop_lock(lock)
            self.alert("m_open_fail", e=e)
            return False
        self.keep_lock(lock)
        self.set_file(p, recs)
        self.say("m_opened", path=p, n=len(recs))
        return True

    def set_file(self, p, recs):
        self.path = p
        self.records = recs
        self.dirty = False
        self.settings["last_file"] = p
        self.save_settings()
        self.refresh_tree()
        self.update_title()
        self.update_dupe()

    def save(self):
        if not self.path:
            return False
        try:
            write_adif(self.path, self.records)
            self.dirty = False
            return True
        except Exception as e:
            self.dirty = True
            self.alert("m_saved_fail", e=e)
            return False

    # ---------------- ログの表示
    def rec_time(self, r):
        """レコード → 表示用の (日付, 時刻)。UTC のまま。"""
        d, tm = r.get("QSO_DATE", ""), (r.get("TIME_ON", "") + "0000")[:6]
        try:
            t0 = dt.datetime.strptime(d + tm, "%Y%m%d%H%M%S")
        except ValueError:
            return d, r.get("TIME_ON", "")
        return t0.strftime("%Y-%m-%d"), t0.strftime("%H:%M")

    def row_values(self, r):
        d, tm = self.rec_time(r)
        band = r.get("BAND", "")
        if not band and r.get("FREQ"):
            try:
                band = band_of_mhz(float(r["FREQ"])) or ""
            except ValueError:
                pass
        return (d, tm, r.get("CALL", ""), r.get("RST_RCVD", ""), r.get("RST_SENT", ""), band.lower(),
                adif_to_ui(r.get("MODE"), r.get("SUBMODE")), r.get("FREQ", ""), r.get("COMMENT", ""))

    def refresh_tree(self):
        self.set_headings()
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.records):
            self.tree.insert("", "end", iid=str(i), values=self.row_values(r))
        self.scroll_end()

    def scroll_end(self):
        kids = self.tree.get_children()
        if kids:
            self.tree.see(kids[-1])

    def selected_index(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def tree_menu(self, e):
        iid = self.tree.identify_row(e.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        m = tk.Menu(self, tearoff=False)
        m.add_command(label=self.t("menu_edit"), command=self.edit_selected)
        m.add_command(label=self.t("menu_delete"), command=self.delete_selected)
        m.tk_popup(e.x_root, e.y_root)

    def desc(self, r):
        d, tm, call, *_ = self.row_values(r)
        return f"{d} {tm}  {call}  {r.get('BAND', '')} {adif_to_ui(r.get('MODE'), r.get('SUBMODE'))}"

    def delete_selected(self):
        i = self.selected_index()
        if i is None:
            return
        r = self.records[i]
        if not self.confirm("q_delete", desc=self.desc(r)):
            return
        del self.records[i]
        self.save()
        self.refresh_tree()
        self.update_title()
        self.update_dupe()
        self.say("m_deleted", call=r.get("CALL", ""))

    def edit_selected(self):
        i = self.selected_index()
        if i is not None:
            EditDialog(self, i)

    def apply_edit(self, i, vals):
        """EditDialog から。vals = {date,time,call,rsts,rstr,band,mode,freq,comment}（確かめ済み）"""
        r = self.records[i]
        ui = vals["mode"].strip().upper()
        if ui not in UI_TO_ADIF and ui == adif_to_ui(r.get("MODE"), r.get("SUBMODE")):
            mode, sub = r.get("MODE", ""), r.get("SUBMODE", "")      # 変えていなければ元のまま（PSK・PSK31 など）
        else:
            mode, sub = ui_to_adif(ui)
        new = {"QSO_DATE": vals["date"], "TIME_ON": vals["time"], "CALL": vals["call"], "BAND": vals["band"],
               "FREQ": vals["freq"], "MODE": mode, "SUBMODE": sub, "RST_SENT": vals["rsts"],
               "RST_RCVD": vals["rstr"], "COMMENT": vals["comment"]}
        for k, v in new.items():
            if v:
                r[k] = v
            else:
                r.pop(k, None)
        self.save()
        self.tree.item(str(i), values=self.row_values(r))
        self.update_dupe()
        self.say("m_edited", call=vals["call"])

    # ---------------- 入力
    def call_changed(self):
        if self._call_busy:
            return
        v = self.call_var.get()
        n = norm_call(v)
        if n != v:
            self._call_busy = True
            pos = self.call_entry.index("insert")
            self.call_var.set(n)
            self.call_entry.icursor(min(pos, len(n)))
            self._call_busy = False
        self.update_dupe()

    def comment_changed(self):
        """COMMENT は英数字だけ（貼り付けた日本語なども取り除いて知らせる）"""
        if self._comment_busy:
            return
        v = self.comment_var.get()
        n = ascii_only(v)
        if n != v:
            self._comment_busy = True
            pos = self.comment_entry.index("insert")
            self.comment_var.set(n)
            self.comment_entry.icursor(min(pos, len(n)))
            self._comment_busy = False
            if unicodedata.normalize("NFKC", v) != n:     # 全角の英数字を半角に直しただけなら知らせない
                self.say("m_ascii_only", RED)

    def freq_typed(self):
        self.manual.update({"freq", "band"})
        hz = parse_freq(self.freq_var.get())
        if hz:
            b = band_of_mhz(hz / 1e6)
            if b:
                self.band_var.set(b)
        self.update_dupe()

    def band_typed(self):
        hz = parse_freq(self.freq_var.get())
        if hz and band_of_mhz(hz / 1e6) == self.band_var.get().strip().lower():
            if "freq" not in self.manual:   # 無線機と同じバンドを選び直しただけなら、無線機に合わせ続ける
                self.manual.discard("band")
        else:
            self.freq_var.set("")           # バンドと周波数が食い違わないように
            self.manual.update({"band", "freq"})
        self.update_dupe()

    def mode_typed(self):
        self.manual.add("mode")
        self.mode_set_rst()
        self.update_dupe()

    def mode_set_rst(self):
        """モードが変わったら、RST が初めの値のままなら新しいモードの初めの値にする"""
        d = default_rst(self.mode_var.get())
        for var in (self.rsts_var, self.rstr_var):
            if var.get().strip() in ("", "599", "59"):
                var.set(d)

    def add_template(self, i):
        txt = self.settings["templates"][i].strip()
        if not txt:
            return
        cur = self.comment_var.get().rstrip()
        self.comment_var.set((cur + " " + txt if cur else txt) + " ")
        self.comment_entry.focus_set()
        self.comment_entry.icursor("end")

    def clear_input(self):
        self.call_var.set("")
        self.comment_var.set("")
        self.manual.clear()
        self.apply_radio()
        d = default_rst(self.mode_var.get())
        self.rsts_var.set(d)
        self.rstr_var.set(d)
        self.call_entry.focus_set()
        self.update_dupe()

    def current_band_mode(self):
        band = self.band_var.get().strip().lower()
        hz = parse_freq(self.freq_var.get())
        if not band and hz:
            band = band_of_mhz(hz / 1e6) or ""
        return band, ui_to_adif(self.mode_var.get())[0]

    def log_qso(self):
        call = norm_call(self.call_var.get())
        if not call:
            self.say("m_need_call", RED)
            self.call_entry.focus_set()
            return
        ftxt = self.freq_var.get()
        hz = parse_freq(ftxt)
        if hz is None:
            self.say("m_bad_freq", RED, f=ftxt)
            return
        band = self.band_var.get().strip().lower() or (band_of_mhz(hz / 1e6) if hz else "") or ""
        if not band:
            self.say("m_need_band", RED)
            return
        bad = band_freq_error(band, hz)
        if bad:
            self.say(bad[0], RED, **bad[1])
            return
        ui_mode = self.mode_var.get().strip().upper()
        if not ui_mode:
            self.say("m_need_mode", RED)
            return
        if not self.path and not self.new_file():
            return
        now = dt.datetime.now(dt.timezone.utc)
        mode, sub = ui_to_adif(ui_mode)
        s = self.settings
        r = {"QSO_DATE": now.strftime("%Y%m%d"), "TIME_ON": now.strftime("%H%M%S"), "CALL": call,
             "BAND": band, "FREQ": fmt_mhz(hz) if hz else "",
             "MODE": mode, "SUBMODE": sub, "RST_SENT": self.rsts_var.get().strip(),
             "RST_RCVD": self.rstr_var.get().strip(), "COMMENT": " ".join(self.comment_var.get().split()),
             "QSLMSG": ascii_only(s.get("qslmsg", "")).strip(), "STATION_CALLSIGN": norm_call(s.get("my_call", ""))}
        r = {k: v for k, v in r.items() if v}
        _, dupe = self.find_past(call, band, mode)      # 登録する前に調べる
        self.records.append(r)
        self.save()
        i = len(self.records) - 1
        self.tree.insert("", "end", iid=str(i), values=self.row_values(r))
        self.scroll_end()
        self.update_title()
        # 登録しました: 日付 時刻 コールサイン バンド モード（重複なら赤で dupe）
        self.say("m_logged", GREEN, dupe=dupe, qso=self.short(r))
        self.clear_input()

    # ---------------- 重複チェック
    def short(self, r):
        """表示用の 1 行: 日付 時刻 コールサイン バンド モード"""
        d, tm, c, _, _, b, m, _, _ = self.row_values(r)
        return f"{d} {tm}  {c}  {b} {m}"

    def find_past(self, call, band, mode):
        """→ (同じ局（/P などを除いた元のコールサイン）との、いちばん新しい交信 か None, 重複か)。
        重複 = 同じコールサイン・同じ日（UTC）・同じバンド・同じ ADIF の MODE。"""
        base = base_call(call)
        today = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")
        latest, dupe = None, False
        for r in self.records:
            rc = r.get("CALL", "").upper()
            if not rc or base_call(rc) != base:
                continue
            if latest is None or (r.get("QSO_DATE", ""), r.get("TIME_ON", "")) >= (latest.get("QSO_DATE", ""), latest.get("TIME_ON", "")):
                latest = r
            if (rc == call and r.get("QSO_DATE") == today and r.get("BAND", "").lower() == band
                    and r.get("MODE", "").upper() == mode):
                dupe = True
        return latest, dupe

    def update_dupe(self):
        call = norm_call(self.call_var.get())
        if not call:
            self.past_lbl.config(text="")
            self.dupe_lbl.config(text="")
            return
        band, mode = self.current_band_mode()
        latest, dupe = self.find_past(call, band, mode)
        if latest:
            cm = latest.get("COMMENT", "")
            self.past_lbl.config(text=self.short(latest) + (f"  {cm}" if cm else ""), fg="black")
        else:
            self.past_lbl.config(text=self.t("first"), fg=GREEN)
        self.dupe_lbl.config(text="dupe" if dupe else "")

    # ---------------- 無線機
    def radio_changed(self):
        i = self.radio_box.current()
        if 0 <= i < len(self.prof_map):
            self.settings["profile"] = self.prof_map[i]
        self.save_settings()
        if self.connect_var.get():
            self.start_worker()

    def connect_changed(self):
        self.settings["connect"] = bool(self.connect_var.get())
        self.save_settings()
        if self.connect_var.get():
            self.start_worker()
        else:
            self.stop_worker()
            self.show_status("st_off", {}, GRAY)

    def start_worker(self):
        self.stop_worker()
        prof = self.current_profile()
        if not prof:
            self.show_status("st_noprofile", {}, RED)
            return
        if not prof["port"]:
            self.show_status("st_noport", {}, RED)
            return
        cfg = dict(RADIOS[prof["model"]])
        cfg.update({k: prof[k] for k in ("port", "baud", "addr", "ctrl")})
        self.worker = RadioWorker(prof["name"], cfg, self.ui_q.put, self.radio_opener)
        self.worker.start()

    def stop_worker(self):
        if self.worker:
            self.worker.stop()
            self.worker = None
        self.radio_state = {"freq": None, "mode": None}
        # 古い知らせを捨てる
        try:
            while True:
                self.ui_q.get_nowait()
        except queue.Empty:
            pass

    def pump(self):
        self.pump_job = self.after(50, self.pump)
        try:
            while True:
                w, msg = self.ui_q.get_nowait()
                if w is not self.worker:      # 止めた前の糸からの知らせは捨てる
                    continue
                self.radio_msg(msg)
        except queue.Empty:
            pass

    def radio_msg(self, msg):
        kind, port = msg[0], msg[1]
        if kind != "data":      # 読めていない間は、前に読んだ古い値を入れない
            self.radio_state = {"freq": None, "mode": None}
        if kind == "opening":
            self.show_status("st_opening", {"port": port}, GRAY)
        elif kind == "open_fail":
            self.show_status("st_open_fail", {"port": port}, RED)
        elif kind == "lost":
            self.show_status("st_lost", {"port": port}, RED)
        elif kind == "noreply":
            self.show_status("st_noreply", {"port": port}, ORANGE)
        elif kind == "data":
            hz, mode = msg[2], msg[3]
            self.radio_state = {"freq": hz, "mode": mode}
            self.show_status("st_ok", {"port": port, "freq": fmt_mhz(hz) if hz else "?", "mode": mode or "—"}, GREEN)
            self.apply_radio()

    def apply_radio(self):
        hz, mode = self.radio_state["freq"], self.radio_state["mode"]
        changed = False
        if hz and "freq" not in self.manual:
            f = fmt_mhz(hz)
            if self.freq_var.get() != f:
                self.freq_var.set(f)
                changed = True
            b = band_of_mhz(hz / 1e6)
            if b and "band" not in self.manual and self.band_var.get() != b:
                self.band_var.set(b)
                changed = True
        if mode and "mode" not in self.manual and self.mode_var.get() != mode:
            self.mode_var.set(mode)
            self.mode_set_rst()
            changed = True
        if changed:
            self.update_dupe()

    def settings_dialog(self):
        SettingsDialog(self)

    def settings_saved(self, radio_changed=False):
        self.save_settings()
        if radio_changed and self.connect_var.get():   # つないでいる無線機の設定が変わったら、つなぎ直す
            self.start_worker()
        self.update_templates()
        self.refresh_tree()
        self.update_dupe()

    # ---------------- 閉じる
    def on_close(self):
        if not self.leave_ok():
            return
        try:
            self.settings["geometry"] = self.geometry()
        except tk.TclError:
            pass
        self.save_settings()
        self.stop_worker()
        self.after_cancel(self.pump_job)
        if self.clock_job:
            self.after_cancel(self.clock_job)
        self.keep_lock(("", 0))
        self.destroy()


class Dialog(tk.Toplevel):
    """OK・キャンセルのある小さな窓の土台"""

    def __init__(self, app, title):
        super().__init__(app)
        self.app = app
        self.title(title)
        self.transient(app)
        self.resizable(False, False)
        self.body = ttk.Frame(self, padding=10)
        self.body.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda e: self.destroy())

    def buttons(self, row):
        bf = ttk.Frame(self.body)
        bf.grid(row=row, column=0, columnspan=4, sticky="e", pady=(10, 0))
        ttk.Button(bf, text=self.app.t("ok"), command=self.on_ok).pack(side="left", padx=4)
        ttk.Button(bf, text=self.app.t("cancel"), command=self.destroy).pack(side="left")
        if not self.app.test:
            self.grab_set()

    def err(self, key, **kw):
        if self.app.test:
            self.app.last_alert = key
            return
        messagebox.showwarning(self.app.t("app_name"), self.app.t(key, **kw), parent=self)


class ProfileRow:
    """設定の画面の「無線機」の表の 1 行（1 台分の登録）: 名前・機種・COM ポート・速さ・（ICOM は）アドレス 2 つ"""

    def __init__(self, parent, row, prof):
        self.name = tk.StringVar(value=prof["name"])
        self.model = tk.StringVar(value=prof["model"])
        self.port = tk.StringVar(value=prof["port"])
        self.baud = tk.StringVar(value=str(prof["baud"]))
        self.addr = tk.StringVar(value=f"{prof['addr']:02X}")
        self.ctrl = tk.StringVar(value=f"{prof['ctrl']:02X}")
        pad = {"padx": 2, "pady": 2}
        ttk.Entry(parent, textvariable=self.name, width=24).grid(row=row, column=0, **pad)
        mb = ttk.Combobox(parent, textvariable=self.model, values=list(RADIOS), width=9, state="readonly")
        mb.grid(row=row, column=1, **pad)
        mb.bind("<<ComboboxSelected>>", lambda e: self.model_changed())
        self.port_box = ttk.Combobox(parent, textvariable=self.port, width=30)
        self.port_box.grid(row=row, column=2, **pad)
        ttk.Combobox(parent, textvariable=self.baud, values=[str(x) for x in BAUDS], width=7, state="readonly").grid(
            row=row, column=3, **pad)
        self.addr_e = ttk.Entry(parent, textvariable=self.addr, width=4)
        self.addr_e.grid(row=row, column=4, **pad)
        self.ctrl_e = ttk.Entry(parent, textvariable=self.ctrl, width=4)
        self.ctrl_e.grid(row=row, column=5, **pad)
        self.show_addr()

    def kind(self):
        return RADIOS[self.model.get()]["kind"]

    def show_addr(self):
        st = "normal" if self.kind() == "icom" else "disabled"
        self.addr_e.config(state=st)
        self.ctrl_e.config(state=st)

    def model_changed(self):
        """機種を変えたら、速さ・アドレスをその機種の初めの値にする"""
        d = RADIOS[self.model.get()]
        self.baud.set(str(d["baud"]))
        if "addr" in d:
            self.addr.set(f"{d['addr']:02X}")
            self.ctrl.set(f"{d['ctrl']:02X}")
        self.show_addr()

    def set_ports(self, items):
        cur = self.port.get().split(" ")[0]
        self.port_box["values"] = items
        self.port.set(next((x for x in items if x.split(" ")[0] == cur), cur))

    def values(self):
        """→ 登録の dict。名前があって ICOM のアドレスがおかしければ None"""
        v = {"name": self.name.get().strip(), "model": self.model.get(), "port": self.port.get().split(" ")[0].strip(),
             "baud": int(self.baud.get()), "addr": 0xA2, "ctrl": 0xE1}
        try:
            v["addr"], v["ctrl"] = int(self.addr.get().strip(), 16), int(self.ctrl.get().strip(), 16)
            if not (0 <= v["addr"] <= 0xFF and 0 <= v["ctrl"] <= 0xFF):
                raise ValueError
        except ValueError:
            if v["name"] and self.kind() == "icom":
                return None
            d = RADIOS[v["model"]]
            v["addr"], v["ctrl"] = d.get("addr", 0xA2), d.get("ctrl", 0xE1)
        return v

class SettingsDialog(Dialog):
    """設定の画面。「一般」と「無線機」の 2 枚"""

    def __init__(self, app):
        super().__init__(app, app.t("s_title"))
        t, s = app.t, app.settings
        nb = ttk.Notebook(self.body)
        nb.grid(row=0, column=0, columnspan=4, sticky="nsew")
        self.nb = nb

        # ---- 一般
        b = ttk.Frame(nb, padding=10)
        nb.add(b, text=t("s_tab_general"))
        ttk.Label(b, text=t("s_station"), foreground=GRAY, wraplength=420, justify="left").grid(row=0, column=0, columnspan=4, sticky="w")
        self.vars = {}
        for i, (key, lab) in enumerate((("my_call", "s_mycall"),)):
            ttk.Label(b, text=t(lab)).grid(row=1 + i, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=str(s.get(key, "")))
            ttk.Entry(b, textvariable=v, width=14).grid(row=1 + i, column=1, sticky="w", pady=2)
            self.vars[key] = v
        ttk.Label(b, text=t("s_qslmsg")).grid(row=4, column=0, columnspan=4, sticky="w", pady=(10, 0))
        self.vars["qslmsg"] = tk.StringVar(value=s.get("qslmsg", ""))
        ttk.Entry(b, textvariable=self.vars["qslmsg"], width=50).grid(row=5, column=0, columnspan=4, sticky="w")
        ttk.Label(b, text=t("s_templates")).grid(row=6, column=0, columnspan=4, sticky="w", pady=(10, 0))
        self.tpl = []
        tf = ttk.Frame(b)
        tf.grid(row=7, column=0, columnspan=4, sticky="w")
        for i in range(4):
            v = tk.StringVar(value=s["templates"][i])
            ttk.Entry(tf, textvariable=v, width=14).pack(side="left", padx=(0, 4))
            self.tpl.append(v)


        # ---- 無線機（PROFILE_SLOTS 台分の登録の表）
        r = ttk.Frame(nb, padding=10)
        nb.add(r, text=t("s_tab_radio"))
        for c, key in enumerate(("r_name", "r_model", "r_port", "r_baud", "r_addr", "r_ctrl")):
            ttk.Label(r, text=t(key)).grid(row=0, column=c, sticky="w", padx=2)
        self.rows = [ProfileRow(r, 1 + i, p) for i, p in enumerate(s["profiles"])]
        n = 1 + len(self.rows)
        ttk.Button(r, text=t("r_refresh"), command=self.refresh_ports).grid(row=n, column=2, sticky="w", padx=2, pady=(4, 0))
        for j, key in enumerate(("r_hint_yaesu", "r_hint_icom", "r_hint_addr")):
            ttk.Label(r, text=t(key), foreground=GRAY, justify="left", wraplength=700).grid(
                row=n + 1 + j, column=0, columnspan=6, sticky="w", padx=2, pady=(6, 0))
        self.refresh_ports()
        self.buttons(1)

    def refresh_ports(self):
        items = list_serial_ports()
        for row in self.rows:
            row.set_ports(items)

    def on_ok(self):
        profs = []
        for row in self.rows:
            v = row.values()
            if v is None:
                self.nb.select(1)
                self.err("e_addr")
                return
            profs.append(v)
        s = self.app.settings
        for k, v in self.vars.items():
            s[k] = v.get().strip()
        s["my_call"] = norm_call(s["my_call"])
        s["templates"] = [ascii_only(v.get()).strip() for v in self.tpl]
        s["qslmsg"] = ascii_only(s["qslmsg"]).strip()
        before = self.app.current_profile()
        s["profiles"] = profs
        self.app.refresh_radio_box()
        radio_changed = self.app.current_profile() != before
        self.destroy()
        self.app.settings_saved(radio_changed)

class EditDialog(Dialog):
    def __init__(self, app, i):
        super().__init__(app, app.t("ed_title"))
        self.bind("<FocusIn>", lambda e: self.after_idle(ime_block))   # 日本語入力は使わない（COMMENT も英数字だけ）
        self.i = i
        r = app.records[i]
        t, b = app.t, self.body
        fields = [("date", "ed_date", r.get("QSO_DATE", "")), ("time", "ed_time", r.get("TIME_ON", "")),
                  ("call", "c_call", r.get("CALL", "")), ("rstr", "c_rstr", r.get("RST_RCVD", "")),
                  ("rsts", "c_rsts", r.get("RST_SENT", "")), ("band", "c_band", r.get("BAND", "").lower()),
                  ("mode", "c_mode", adif_to_ui(r.get("MODE"), r.get("SUBMODE"))), ("freq", "c_freq", r.get("FREQ", "")),
                  ("comment", "c_comment", r.get("COMMENT", ""))]
        self.vars = {}
        for row, (k, lab, val) in enumerate(fields):
            ttk.Label(b, text=t(lab)).grid(row=row, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=val)
            if k == "band":
                w = ttk.Combobox(b, textvariable=v, values=BAND_NAMES, width=10)
            elif k == "mode":
                w = ttk.Combobox(b, textvariable=v, values=UI_MODES, width=10)
            else:
                w = ttk.Entry(b, textvariable=v, width=44 if k == "comment" else 16)
                if k in ("call", "comment"):
                    entry_menu(w, t)
            w.grid(row=row, column=1, sticky="w", pady=2)
            self.vars[k] = v
            if k == "comment":
                self.comment_entry = w
        # コメントの下に定型文ボタン（メインの画面より小さく細い）
        ttk.Style(self).configure("Tpl.TButton", font=(FONT, 8), padding=(2, 0))
        tf = ttk.Frame(b)
        tf.grid(row=len(fields), column=1, sticky="w", pady=(0, 4))
        self.tpl_buttons = []
        for k, txt in enumerate(app.settings["templates"]):
            btn = ttk.Button(tf, text=txt or "—", style="Tpl.TButton", takefocus=False, width=-6,   # マイナス＝最小の幅（長い文字は広がる）
                             state=("normal" if txt.strip() else "disabled"),
                             command=lambda k=k: self.add_template(k))
            btn.pack(side="left", padx=(0, 3))
            self.tpl_buttons.append(btn)
        self.buttons(len(fields) + 1)

    def add_template(self, i):
        txt = self.app.settings["templates"][i].strip()
        if not txt:
            return
        v = self.vars["comment"]
        cur = v.get().rstrip()
        v.set((cur + " " + txt if cur else txt) + " ")
        self.comment_entry.focus_set()
        self.comment_entry.icursor("end")

    def on_ok(self):
        v = {k: x.get().strip() for k, x in self.vars.items()}
        d, tm = v["date"], v["time"]
        try:
            if not re.fullmatch(r"[0-9]{8}", d):
                raise ValueError
            dt.date(int(d[:4]), int(d[4:6]), int(d[6:]))
        except ValueError:
            self.err("e_date")
            return
        try:
            if not re.fullmatch(r"[0-9]{4}([0-9]{2})?", tm):
                raise ValueError
            dt.time(int(tm[:2]), int(tm[2:4]), int(tm[4:] or 0))
        except ValueError:
            self.err("e_time")
            return
        v["call"] = norm_call(v["call"])
        if not v["call"]:
            self.err("m_need_call")
            return
        hz = parse_freq(v["freq"])
        if hz is None:
            self.err("m_bad_freq", f=v["freq"])
            return
        v["freq"] = fmt_mhz(hz) if hz else ""
        v["band"] = v["band"].lower() or (band_of_mhz(hz / 1e6) if hz else "") or ""
        if not v["band"]:
            self.err("m_need_band")
            return
        bad = band_freq_error(v["band"], hz)
        if bad:
            self.err(bad[0], **bad[1])
            return
        if not v["mode"]:
            self.err("m_need_mode")
            return
        v["comment"] = " ".join(ascii_only(v["comment"]).split())
        self.destroy()
        self.app.apply_edit(self.i, v)


# ================================================================ 自己テスト

class FakeSerial:
    """にせの COM ポート。answer(bytes) → 返すバイト列"""

    def __init__(self, answer):
        self.answer = answer
        self.out = b""
        self.lock = threading.Lock()
        self.closed = False
        self.sent = []

    @property
    def in_waiting(self):
        return len(self.out)

    def write(self, data):
        if self.closed:
            raise IOError("closed")
        self.sent.append(bytes(data))
        with self.lock:
            self.out += self.answer(bytes(data))

    def read(self, n=1):
        with self.lock:
            d, self.out = self.out[:n], self.out[n:]
        if not d:
            time.sleep(0.01)
        return d

    def reset_input_buffer(self):
        with self.lock:
            self.out = b""

    def close(self):
        self.closed = True


class FakeFTDX10:
    def __init__(self):
        self.freq, self.mode, self.alive = 7023500, "3", True
        self.freq_b, self.mode_b, self.vfo, self.has_vs = 10120000, "2", "0", True

    def __call__(self, data):
        if not self.alive:
            return b""
        if data == b"IF;":
            return f"IF001{self.freq:09d}+000000{self.mode}0000000;".encode()
        if data == b"OI;":
            return f"OI001{self.freq_b:09d}+000000{self.mode_b}0000000;".encode()
        if data == b"VS;" and self.has_vs:
            return f"VS{self.vfo};".encode()
        return b""


class FakeIC9700:
    def __init__(self):
        self.freq, self.mode, self.data, self.alive = 144050000, 0x03, 0x00, True
        self.pending_bcast = b""

    def bcd(self, hz):
        out = []
        for _ in range(5):
            lo = hz % 10
            hz //= 10
            hi = hz % 10
            hz //= 10
            out.append((hi << 4) | lo)
        return bytes(out)

    def __call__(self, data):
        if not self.alive:
            return b""
        echo = data                    # USB のこだま（本体のエコーバックの設定）もまねる
        to, frm, body = data[2], data[3], data[4:-1]
        if to != 0xA2:
            return echo
        hdr = bytes([0xFE, 0xFE, frm, 0xA2])
        if body == b"\x03":
            r = hdr + b"\x03" + self.bcd(self.freq) + b"\xFD"
        elif body == b"\x04":
            r = hdr + bytes([0x04, self.mode, 0x01]) + b"\xFD"
        elif body == b"\x1A\x06":
            r = hdr + bytes([0x1A, 0x06, self.data, 0x00 if not self.data else 0x01]) + b"\xFD"
        else:
            r = hdr + b"\xFA\xFD"
        out = echo + self.pending_bcast + r
        self.pending_bcast = b""
        return out


def selftest():
    ok = True

    def check(cond, label):
        nonlocal ok
        print(("OK   " if cond else "NG   ") + label)
        ok = ok and bool(cond)

    # ---- ADIF
    recs = [{"QSO_DATE": "20261129", "TIME_ON": "120000", "CALL": "JA1ABC", "BAND": "40M", "FREQ": "7.0235",
             "MODE": "CW", "COMMENT": "POTA JP-1000 ありがとう", "MY_SIG_INFO": "keep"}]
    text = format_adif(recs).encode("utf-8")
    back = parse_adif(text)
    check(back == recs, "ADIF を書いて読み戻すと同じ（日本語・知らない欄も）")
    # 文字数で数えたファイル
    bad = "<CALL:6>JA1ABC <COMMENT:7>ありがとう!! <EOR>\n".encode("utf-8")
    check(parse_adif(bad)[0]["COMMENT"] == "ありがとう!!", "文字数で数えた日本語の COMMENT も読める")
    sj = "<CALL:6>JA1ABC <COMMENT:4>".encode() + "移動".encode("cp932") + b" <EOR>"
    check(parse_adif(sj)[0]["COMMENT"] == "移動", "Shift_JIS の COMMENT も読める")
    hdr = b"some header <ADIF_VER:5>3.1.4 <EOH>\n<call:5>JR1XX<band:3>20m<eor>"
    check(parse_adif(hdr) == [{"CALL": "JR1XX", "BAND": "20m"}], "ヘッダーと小文字のタグ")

    check(len(parse_adif(b"<CALL:5>JR1XX<EOR><CALL:5>JR1YY<BAND:3>20m")) == 2, "最後の QSO に <EOR> が無くても読む")
    check(parse_adif(b"<CALL:5>JR1XX<RST_SENT:-9>599<EOR>") == [{"CALL": "JR1XX"}], "長さが負の数でも止まらない")

    # ---- 周波数・モード
    check(parse_freq("7.0235") == 7023500, "7.0235 MHz")
    check(parse_freq("7023.5") == 7023500, "7023.5 kHz")
    check(parse_freq("1296.1") == 1296100000, "1296.1 MHz（kHz と読まない）")
    check(parse_freq("144100") == 144100000, "144100 kHz")
    check(parse_freq("") == 0 and parse_freq("abc") is None, "空と読めない文字")
    check(parse_freq("nan") is None and parse_freq("inf") is None, "nan・inf は読めない文字にする")
    check(fmt_mhz(7023500) == "7.0235" and fmt_mhz(7000000) == "7.000" and fmt_mhz(144050000) == "144.050", "FREQ の書き方")
    check(ui_to_adif("USB") == ("SSB", "USB") and adif_to_ui("SSB", "USB") == "USB" and adif_to_ui("CW", "") == "CW", "モードの直し方")
    check(base_call("JA1ABC/P") == "JA1ABC" and base_call("KH6/JA1ABC") == "JA1ABC", "コールサインの元")

    # ---- 無線機の糸
    q = queue.Queue()
    fy = FakeFTDX10()
    w = RadioWorker("FTDX10", RADIOS["FTDX10"], q.put, lambda *a: FakeSerial(fy))
    w.start()
    got = None
    t_end = time.time() + 3
    while time.time() < t_end:
        try:
            m = q.get(timeout=0.2)[1]
        except queue.Empty:
            continue
        if m[0] == "data":
            got = m
            break
    check(got and got[2] == 7023500 and got[3] == "CW", f"FTDX10 の周波数とモードを読む {got}")

    def wait_freq(hz, sec=4):
        last = None
        t_end = time.time() + sec
        while time.time() < t_end:
            try:
                m = q.get(timeout=0.2)[1]
            except queue.Empty:
                continue
            if m[0] == "data":
                last = m
                if m[2] == hz:
                    return m
        return last

    fy.vfo = "1"
    got = wait_freq(10120000)
    check(got and got[2] == 10120000 and got[3] == "USB", f"FTDX10 の VFO-B（A/B ボタンで B）を読む {got}")
    fy.vfo = "0"
    got = wait_freq(7023500)
    check(got and got[2] == 7023500 and got[3] == "CW", f"FTDX10 の VFO-A に戻すと A を読む {got}")
    fy.vfo, fy.has_vs = "1", False
    got = wait_freq(7023500)
    check(got and got[2] == 7023500, f"VS に答えないときは今までどおり IF（VFO-A）を読む {got}")
    fy.vfo, fy.has_vs = "0", True
    fy.alive = False
    t_end, nr = time.time() + 6, False
    while time.time() < t_end:
        try:
            m = q.get(timeout=0.2)[1]
        except queue.Empty:
            continue
        if m[0] == "noreply":
            nr = True
            break
    check(nr, "FTDX10 の返事が無いと「返事なし」")
    w.stop()

    q = queue.Queue()
    fi = FakeIC9700()
    fi.pending_bcast = bytes([0xFE, 0xFE, 0x00, 0xA2, 0x01, 0x05, 0x01, 0xFD])  # 本体の知らせ（FM）
    w = RadioWorker("IC-9700", RADIOS["IC-9700"], q.put, lambda *a: FakeSerial(fi))
    w.start()
    got = None
    t_end = time.time() + 3
    while time.time() < t_end:
        try:
            m = q.get(timeout=0.2)[1]
        except queue.Empty:
            continue
        if m[0] == "data":
            got = m
            break
    check(got and got[2] == 144050000 and got[3] == "CW", f"IC-9700 の周波数とモードを読む {got}")
    fi.data = 0x01
    fi.mode = 0x01
    t_end, gd = time.time() + 3, None
    while time.time() < t_end:
        try:
            m = q.get(timeout=0.2)[1]
        except queue.Empty:
            continue
        if m[0] == "data" and m[3] is None:
            gd = m
            break
    check(gd is not None, "IC-9700 が DATA モードならモードは自動で入れない")
    w.stop()

    def civ_worker(answer):
        x = RadioWorker("IC-9700", RADIOS["IC-9700"], lambda m: None)
        x.ser = FakeSerial(answer)
        return x
    lost = [False]
    w = civ_worker(lambda d: b"" if lost[0] and d[4:-1] == b"\x1A\x06" else fi(d))
    first = w.query()
    lost[0] = True
    miss = w.query()
    check(first == miss == (144050000, None), f"DATA モードの返事が欠けても、モードを変えない {first} {miss}")
    fi.data = 0x00
    w = civ_worker(lambda d: b"" if d[4:-1] == b"\x1A\x06" else fi(d))
    got = [w.query()[1] for _ in range(NO_REPLY_COUNT)]
    check(got[0] is None and got[-1] == "USB", f"DATA モードの問い合わせに答えない無線機でも、モードは読める {got}")

    # ---- 画面
    tmp = tempfile.mkdtemp(prefix="logsimple_test_")
    try:
        # 前の版（機種ごとに 1 つ）の設定から引き継ぐ
        with open(os.path.join(tmp, "old.json"), "w", encoding="utf-8") as f:
            json.dump({"radio": "IC-9700", "radios": {"IC-9700": {"port": "COM23"}, "FTDX10": {"port": "COM7"}}}, f)
        old = App(settings_path=os.path.join(tmp, "old.json"), test=True)
        check(old.settings["profile"] == 3 and old.radio_var.get() == "IC-9700（CW最小限経由）" and "radios" not in old.settings,
              "前の版の設定（IC-9700・COM23）から、合う登録を選ぶ")
        old.on_close()
        app = App(settings_path=os.path.join(tmp, "s.json"), test=True)
        app.update()
        p = os.path.join(tmp, "test.adi")
        with open(p, "wb") as f:
            f.write(format_adif([{"QSO_DATE": "20200101", "TIME_ON": "0000", "CALL": "JA1ABC", "BAND": "20M",
                                  "MODE": "SSB", "SUBMODE": "USB", "POTA_REF": "JA-0001"}]).encode())
        check(app.open_file(p) and len(app.records) == 1 and os.path.exists(p + ".bak"), "ADIF を開き、予備のコピーを作る")
        check(app.tree.item("0")["values"][6] == "USB", "表のモードは USB")
        check(app.cols[3:5] == ("rstr", "rsts"), "表の列は RST受 → RST送（入力欄と同じ）")
        check(app.rec_time(app.records[0]) == ("2020-01-01", "00:00") and app.tree.heading("time")["text"] == "時刻 (UTC)", "表示は UTC")
        ck = app.clock_lbl.cget("text")
        check(ck.startswith("UTC ") and "（JST " in ck, f"時計が出る {ck!r}")

        check(len(app.settings["profiles"]) == PROFILE_SLOTS >= 4 and list(app.radio_box["values"]) == [p["name"] for p in DEFAULT_PROFILES],
              "無線機は 6 台分登録でき、名前のある 4 つがリストボックスに出る")
        app.settings["profiles"][0]["port"] = "COM99"
        app.settings["profile"] = 0
        app.refresh_radio_box()
        fy = FakeFTDX10()
        app.radio_opener = lambda *a: FakeSerial(fy)
        app.connect_var.set(True)
        app.connect_changed()
        t_end = time.time() + 3
        while time.time() < t_end and app.freq_var.get() != "7.0235":
            app.update()
            time.sleep(0.05)
        check(app.freq_var.get() == "7.0235" and app.band_var.get() == "40m" and app.mode_var.get() == "CW",
              "無線機の周波数・バンド・モードが入る")
        check("COM99" in app.status_lbl.cget("text"), "状態に COM ポートが出る")

        app.call_var.set("ja1abc")
        app.update()
        check(app.call_var.get() == "JA1ABC", "コールサインは大文字になる")
        check(app.past_lbl.cget("text") == "2020-01-01 00:00  JA1ABC  20m USB" and app.dupe_lbl.cget("text") == "",
              f"前の交信は最新の 1 件 {app.past_lbl.cget('text')!r}")
        app.add_template(0)
        app.comment_var.set(app.comment_var.get() + "JP-1000")
        app.add_template(3)
        check(app.comment_var.get() == "POTA JP-1000 TNX QSO ", f"定型文ボタン {app.comment_var.get()!r}")
        app.settings["qslmsg"] = "TNX QSO"
        app.settings["my_call"] = "jr1zzz"
        app.settings["my_grid"] = "PM95"     # 前の版の設定が残っていても書かない
        app.log_qso()
        r = app.records[-1]
        check(r["CALL"] == "JA1ABC" and r["FREQ"] == "7.0235" and r["BAND"] == "40m" and r["MODE"] == "CW"
              and r["COMMENT"] == "POTA JP-1000 TNX QSO" and r["QSLMSG"] == "TNX QSO" and r["STATION_CALLSIGN"] == "JR1ZZZ"
              and r["RST_SENT"] == "599" and "MY_GRIDSQUARE" not in r and "TX_PWR" not in r, f"登録した記録 {r}")
        saved = read_adif(p)
        check(len(saved) == 2 and saved[0].get("POTA_REF") == "JA-0001", "すぐ保存し、知らない欄も残る")
        check(app.call_var.get() == "" and app.comment_var.get() == "", "登録したら入力が空になる")
        msg = app.msg_lbl.cget("text")
        check(msg.startswith("登録しました: ") and "JA1ABC  40m CW" in msg and app.msg_dupe.cget("text") == "",
              f"登録のお知らせに日付・時刻・コール・バンド・モード {msg!r}")
        with open(p, encoding="utf-8") as f:
            line = f.read().splitlines()[-1]
        pos = [line.find(f"<{k}:") for k in ("CALL", "STATION_CALLSIGN", "BAND", "MODE", "FREQ", "QSO_DATE", "TIME_ON",
                                              "RST_RCVD", "RST_SENT", "COMMENT", "QSLMSG")]
        check(all(x >= 0 for x in pos) and pos == sorted(pos), f"ADIF の欄の順番が ADIF_ORDER のとおり {line}")

        app.call_var.set("JA1ABC")
        app.update()
        check(app.dupe_lbl.cget("text") == "dupe" and "40m CW" in app.past_lbl.cget("text"), "同じ日・バンド・モードは dupe（赤）")
        app.mode_var.set("USB")
        app.mode_typed()
        check(app.dupe_lbl.cget("text") == "" and app.rsts_var.get() == "59", "モードを変えると重複でなく、RST は 59")
        # 手で変えたモードは無線機で上書きしない
        for _ in range(30):
            app.update()
            time.sleep(0.05)
        check(app.mode_var.get() == "USB", "手で変えたモードは無線機で上書きしない")
        app.band_var.set("20m")
        app.band_typed()
        check(app.freq_var.get() == "", "別のバンドを選ぶと無線機の周波数は消える")
        app.log_qso()
        r = app.records[-1]
        check(r["BAND"] == "20m" and "FREQ" not in r and r["MODE"] == "SSB" and r["SUBMODE"] == "USB", f"BAND だけの記録 {r}")
        for _ in range(30):
            app.update()
            time.sleep(0.05)
        check(app.mode_var.get() == "CW" and app.freq_var.get() == "7.0235", "登録したら無線機の値に戻る")

        app.freq_var.set("14062")
        app.freq_typed()
        check(app.band_var.get() == "20m", "周波数を手で入れるとバンドが変わる")
        # バンドと周波数の食い違い
        n0 = len(app.records)
        app.call_var.set("JH1AAA")
        app.freq_var.set("7.400")
        app.freq_typed()                     # バンドの外なのでバンドは 20m のまま
        app.log_qso()
        check(len(app.records) == n0 and app.msg_key[0] == "m_freq_outside", "アマチュアバンドの外の周波数は登録しない")
        app.freq_var.set("7.010")
        app.band_var.set("20m")              # 周波数をいじらずにバンドだけ（手で入れた周波数は消えない形で試す）
        app.log_qso()
        check(len(app.records) == n0 and app.msg_key[0] == "m_band_mismatch", "バンドと周波数が合わなければ登録しない")
        check(band_freq_error("40m", 7010000) is None and band_freq_error("40M", 7010000) is None
              and band_freq_error("20m", 0) is None, "合っているとき・周波数が空のときは通す")
        # COMMENT は英数字だけ
        app.comment_var.set("ＰＯＴＡ　ＪＰ－１０００")
        check(app.comment_var.get() == "POTA JP-1000" and app.msg_key[0] != "m_ascii_only", "全角の英数字は半角に直す（知らせない）")
        app.comment_var.set("POTA 移動 JP-1")
        check(app.comment_var.get() == "POTA  JP-1" and app.msg_key[0] == "m_ascii_only", "日本語は取り除いて知らせる")
        # Tab の順番: コールサイン → RST 受 → RST 送 → COMMENT
        check(app.call_entry.tk_focusNext() is app.rstr_entry and app.rstr_entry.tk_focusNext() is app.rsts_entry
              and app.rsts_entry.tk_focusNext() is app.comment_entry, "Tab は コールサイン → RST受 → RST送 → COMMENT")
        check(app.log_btn.winfo_parent() == app.clear_btn.winfo_parent(), "登録と消去が並んでいる")
        # 右クリックの貼り付け（Tk の <<Paste>>。選んだ文字は置きかえる）
        app.clear_input()
        check(app.call_entry.bind("<Button-3>") and app.comment_entry.bind("<Button-3>"), "コールサインと COMMENT に右クリックのメニュー")
        app.clipboard_clear()
        app.clipboard_append(" ja1abc\r\n")
        app.call_entry.event_generate("<<Paste>>")
        app.update()
        check(app.call_var.get() == "JA1ABC", "コールサインに貼ると大文字にし、空白・改行を消す: " + repr(app.call_var.get()))
        app.comment_var.set("TNX OLD")
        app.comment_entry.select_range(4, "end")
        app.clipboard_clear()
        app.clipboard_append("POTA 移動\tJP-1000")
        app.comment_entry.event_generate("<<Paste>>")
        app.update()
        check(app.comment_var.get() == "TNX POTA JP-1000", "COMMENT に貼ると選んだ文字を置きかえ、日本語・タブを取り除く: " + repr(app.comment_var.get()))
        app.clear_input()

        # 無線機に合わせ続ける・古い値に戻さない
        def key(w, keysym):
            w.focus_force()
            app.update()
            w.event_generate("<Key>", keysym=keysym)
            app.update()
        app.radio_msg(("data", "COM99", 7023500, "CW"))
        for w in (app.freq_entry, app.band_box, app.mode_box):
            key(w, "Left")
        check(not app.manual, f"矢印キーだけなら無線機に合わせ続ける {app.manual}")
        key(app.freq_entry, "1")
        check({"freq", "band"} <= app.manual, "周波数を打つと手入力になる")
        app.clear_input()
        app.radio_msg(("data", "COM99", 7023500, "CW"))
        app.band_typed()
        app.radio_msg(("data", "COM99", 14060000, "CW"))
        check(app.band_var.get() == "20m" and app.freq_var.get() == "14.060", "同じバンドを選び直しても、バンドは無線機に合わせる")
        app.radio_msg(("noreply", "COM99"))
        app.freq_var.set("21.010")
        app.freq_typed()
        app.clear_input()
        check(app.freq_var.get() == "21.010" and app.band_var.get() == "15m", "応答なしの間は、古い周波数に戻さない")
        app.radio_msg(("data", "COM99", 7023500, "CW"))      # 次のテストのために戻す

        # 直す・削除
        # QSO を直す画面でも、バンドと周波数が合わなければ直さない
        d = EditDialog(app, 1)
        d.vars["band"].set("20m")
        d.vars["comment"].set("ありがとう TNX")
        d.on_ok()
        check(app.last_alert == "m_band_mismatch" and d.winfo_exists() and app.records[1]["BAND"] == "40m",
              "直す画面でバンドだけ変えると止める")
        d.vars["band"].set("40m")
        d.on_ok()
        check(app.records[1].get("COMMENT") == "TNX", f"直す画面の COMMENT も英数字だけ {app.records[1].get('COMMENT')!r}")
        d = EditDialog(app, 1)
        tpls = app.settings["templates"]
        k = next((n for n, x in enumerate(tpls) if x.strip()), None)
        if k is not None:
            d.add_template(k)
        check(len(d.tpl_buttons) == 4 and (k is None or d.vars["comment"].get() == "TNX " + tpls[k].strip() + " ")
              and all((str(bt["state"]) == "disabled") == (not x.strip()) for bt, x in zip(d.tpl_buttons, tpls)),
              f"直す画面の定型文ボタンで COMMENT に足す {d.vars['comment'].get()!r}")
        d.destroy()
        for k, v, want in (("date", "20261399", "e_date"), ("date", "２０２６１１２９", "e_date"), ("time", "9999", "e_time"),
                           ("mode", "", "m_need_mode"), ("freq", "abc", "m_bad_freq")):
            app.last_alert = None
            d = EditDialog(app, 1)
            d.vars[k].set(v)
            d.on_ok()
            check(app.last_alert == want and d.winfo_exists(), f"直す画面で {k}={v!r} は止める")
            d.destroy()
        app.records.append({"QSO_DATE": "20200101", "TIME_ON": "0000", "CALL": "JR1YY", "BAND": "20m", "MODE": "PSK", "SUBMODE": "PSK31"})
        app.refresh_tree()
        d = EditDialog(app, len(app.records) - 1)
        d.vars["rstr"].set("579")
        d.on_ok()
        r = app.records.pop()
        app.refresh_tree()
        check((r["MODE"], r["SUBMODE"], r["RST_RCVD"]) == ("PSK", "PSK31", "579"), "モードを変えなければ MODE・SUBMODE は元のまま")
        app.tree.selection_set("1")
        # 日付は今日（UTC）にする（下の「重複を登録すると dupe」が同じ日の記録を前提にしているため）
        today_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")
        app.apply_edit(1, {"date": today_utc, "time": "1201", "call": "JA1ABC", "rsts": "579", "rstr": "559",
                           "band": "40M", "mode": "CW", "freq": "7.024", "comment": ""})
        r = read_adif(p)[1]
        check(r["RST_SENT"] == "579" and r["FREQ"] == "7.024" and "COMMENT" not in r and r.get("QSLMSG") == "TNX QSO",
              "直した記録が保存される（ほかの欄は残る）")
        app.tree.selection_set("2")
        app.delete_selected()
        check(len(read_adif(p)) == 2, "削除が保存される")
        # 重複を登録すると、お知らせの後ろに赤で dupe
        app.call_var.set("JA1ABC")
        app.log_qso()
        check(app.msg_dupe.cget("text") == "dupe" and app.msg_dupe.cget("fg") == RED, "重複を登録すると赤で dupe")
        app.say("m_need_call")
        check(app.msg_dupe.cget("text") == "", "次のお知らせで dupe は消える")
        # 新しいファイルの名前
        today = dt.date(2026, 11, 29)
        check(default_file_name(tmp, today) == "20261129.adi", "新しいファイルの名前は年月日")
        open(os.path.join(tmp, "20261129.adi"), "w").close()
        open(os.path.join(tmp, "20261129(1).adi"), "w").close()
        check(default_file_name(tmp, today) == "20261129(2).adi", "同じ名前があれば (1)(2)…")

        app.toggle_lang()
        check(app.tree.heading("call")["text"] == "Call" and "Log Simple" in app.title(), "英語に切り替わる")
        app.toggle_lang()
        check(app.tree.heading("call")["text"] == "コールサイン", "日本語に戻る")
        import string

        def names(s):
            return {x[1] for x in string.Formatter().parse(s) if x[1]}
        check(all(names(v[0]) == names(v[1]) for v in TEXTS.values()), "日本語と英語の { } がそろっている")

        # 設定の画面（一般・無線機）
        d = SettingsDialog(app)
        w0 = app.worker
        d.on_ok()
        check(app.worker is w0, "無線機の設定を変えなければ、つなぎ直さない")
        d = SettingsDialog(app)
        d.rows[2].addr.set("ZZ")
        d.on_ok()
        check(getattr(app, "last_alert", "") == "e_addr" and d.winfo_exists(), "CI-V アドレスのまちがいを知らせる")
        d.rows[2].addr.set("A4")
        d.rows[0].port.set("COM98")
        d.rows[4].name.set("IC-705（直結）")      # 5 台目を足す
        d.rows[4].model.set("IC-9700")
        d.rows[4].model_changed()
        d.rows[4].port.set("COM5")
        d.on_ok()
        pr = app.settings["profiles"]
        check(pr[2]["addr"] == 0xA4 and pr[0]["port"] == "COM98" and app.worker is not w0, "登録が残り、つないでいる無線機はつなぎ直す")
        check(list(app.radio_box["values"])[-1] == "IC-705（直結）" and pr[4]["baud"] == 115200 and pr[4]["ctrl"] == 0xE1,
              "5 台目を足すとリストボックスに出る（速さ・アドレスは機種の初めの値）")
        # リストボックスで別の登録に切り替えると、その COM ポートでつなぎ直す
        fi = FakeIC9700()
        app.radio_opener = lambda *a: FakeSerial(fi)
        app.radio_box.current(3)
        app.radio_changed()
        t_end = time.time() + 3
        while time.time() < t_end and app.freq_var.get() != "144.050":
            app.update()
            time.sleep(0.05)
        check(app.settings["profile"] == 3 and app.worker.cfg["port"] == "COM23" and app.freq_var.get() == "144.050"
              and "COM23" in app.status_lbl.cget("text"), "リストボックスで IC-9700（CW最小限経由）に切り替わる")
        # 名前を消した登録はリストボックスから消え、選んでいたら最初の登録になる
        d = SettingsDialog(app)
        d.rows[3].name.set("")
        d.on_ok()
        check("IC-9700（CW最小限経由）" not in app.radio_box["values"] and app.settings["profile"] == 0, "名前を消すと使わない")
        # COM ポートが空欄の登録につなぐと「未設定」と出す（直結の初めの登録は空欄）
        check(DEFAULT_PROFILES[0]["port"] == "" and DEFAULT_PROFILES[2]["port"] == "", "直結の初めの登録は COM ポートが空欄")
        app.settings["profiles"][0]["port"] = ""
        app.start_worker()
        check(app.worker is None and app.status_key[0] == "st_noport", "COM ポートが空欄なら「未設定」")
        d = EditDialog(app, 0)
        d.destroy()

        # 同じログを 2 つの窓で開かない
        app2 = App(settings_path=os.path.join(tmp, "s2.json"), test=True)
        app2.last_alert = None
        check(not app2.open_file(p) and app2.last_alert == "m_in_use" and app2.path is None, "ほかの窓で開いているログは開かない")
        check(app.open_file(p), "自分が開いているログは開き直せる")
        # 保存に失敗したまま閉じる・別のファイルを開くときは確かめる
        q2 = os.path.join(tmp, "other.adi")
        write_adif(q2, [])
        n0 = len(app.records)
        real = globals()["write_adif"]

        def fail(*a):
            raise PermissionError("test")
        globals()["write_adif"] = fail
        try:
            app.call_var.set("JH1AAA")
            app.band_var.set("40m")
            app.band_typed()
            app.log_qso()
            app.test_answer = False
            check(not app.open_file(q2) and app.path == p and app.dirty, "保存できていなければ、別のファイルを開く前に確かめる")
            app.on_close()
            check(app.winfo_exists() and len(app.records) == n0 + 1, "保存できていなければ、閉じる前に確かめる")
        finally:
            globals()["write_adif"] = real
            app.test_answer = True
        check(app.open_file(q2) and len(read_adif(p)) == n0 + 1, "保存できるようになったら、別のファイルを開く前に保存する")
        check(app2.open_file(p), "閉じたログは、ほかの窓で開ける")
        app2.on_close()
        # 窓の位置
        check(visible_geometry("980x640+30000+300") == "980x640" and visible_geometry("980x640+0+0") == "980x640+0+0"
              and visible_geometry(None) == visible_geometry("x") == "980x640", "画面の外の位置は使わない")
        app.on_close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("自己テスト: " + ("合格" if ok else "不合格"))
    return ok


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(0 if selftest() else 1)
    App().mainloop()
