# Log Simple

[日本語](README.md)

### [⬇ Download (latest exe)](https://github.com/nqf18003/log-simple/releases/latest)
On that page, click `Log_Simple.exe` under **Assets** to download it.

A simple logging program for home (fixed) stations, for Windows. Logs are saved as **ADIF** (`.adi`), and the frequency and mode are read automatically from an FTDX10 or IC-9700 over CAT.

![Screen (English)](screenshot_en.png)

## Features
- Opens the last log file at startup. Each QSO is saved as soon as you log it (a `.adi.bak` copy is made when a file is opened).
- Opens ADIF files from other programs (HAMRS, CTESTWIN, etc.). Fields this program does not show are kept as they are.
- When you type a callsign, your **Last QSO** with that station is shown. If it is the same day (UTC), band and mode, a red **dupe** appears (you can still log it).
- All dates and times are UTC. A UTC / JST clock is shown at the bottom right.
- Use the "English" menu to switch the screen to English (and "日本語" to switch back).

## How to use
1. Start `Log_Simple.exe`. The first time, choose "Yes" to open an existing ADIF or "No" to create a new one. A new file is named after today's date (e.g. `20261129.adi`).
2. Enter the callsign, RST and comment, then press **Enter** (or "Log"). The QSO is logged with the current time (UTC).
   - RST is in the order "Rcvd → Sent". Tab moves Call → RST R → RST S → Comment.
   - "Clear" (or Esc) clears the input.
3. The **template buttons** next to the comment field (default POTA, SOTA, WWFF, TNX QSO) add that text to the end of the comment. Example: press "POTA" and type `JP-1000` to get "POTA JP-1000".
4. Double-click a row in the log to **edit** it (the edit window has the template buttons too). Right-click or press Delete to delete it.
5. Right-click the callsign or comment field to cut, copy and paste.

### Input rules
- Callsigns are converted to upper case automatically.
- Comments accept **ASCII letters, digits and symbols only** (as the ADIF specification expects; full-width characters are converted and Japanese is removed).
- A QSO is not logged if the band and frequency do not match, or if the frequency is outside the amateur bands (to avoid errors in TQSL).

### Notes
- The same log file cannot be opened in two Log Simple windows at once (to avoid losing QSOs).
- **If you edit the date, time, band or mode of a QSO after uploading it to LoTW and upload it again, LoTW counts it as a new QSO.** Edit before uploading.
- **Satellite QSOs**: PROP_MODE and SAT_NAME cannot be entered. Write the satellite name in the comment and add these fields by hand before sending to LoTW.

## Connecting a radio
1. In **Settings > Radio**, you can set up to 6 radios (name, model, COM port, baud rate, and CI-V addresses for ICOM). Rows with a blank name are not used. The defaults are below (the names are in Japanese; you can rename them).
   - FTDX10 direct: 38400 / FTDX10 via CW Simple: COM21, 38400
   - IC-9700 direct: 115200 / IC-9700 via CW Simple: COM23, 115200
   - The COM port for direct connections is blank. Connect the radio by USB, press "Refresh" and choose it from the list.
2. Choose one in "Radio" at the bottom of the window and check **Connect**. When it shows something like "COM5: 7.0235 MHz CW" in green, it is connected.
3. While connected, the band, mode and frequency are filled in automatically. Fields you change by hand are not overwritten until you log the QSO.

- **Direct USB**: for the FTDX10, choose the "Enhanced COM Port" and match the radio's CAT RATE. For the IC-9700, choose the lower-numbered COM port (CI-V address A2, PC address E1).
- **Via CW Simple**: connects through the relay (com0com virtual COM ports) of CW Simple FTDX10 or CW Simple IC-9700, so both programs can be used at the same time.
- A COM port can be opened by only one program. With a direct connection, other programs cannot connect to the same radio.
- This program only **reads** from the radio and never changes its settings. If the radio does not respond, "no response from the radio" is shown in orange and it keeps trying every second.
- DATA modes (FT8, etc.) are not filled in automatically. Choose the mode by hand.

### Which frequency is logged
- The program logs the **frequency shown large on the radio's display**. In ADIF, FREQ should be your **transmit frequency**, so it may differ slightly when RX and TX are offset.
  - FTDX10 with TX CLAR on: the receive frequency is logged.
  - IC-9700 with RIT on: the transmit frequency is logged.
- On the FTDX10, when you are using VFO-B, the VFO-B frequency and mode are read.
- The offset is usually tens of Hz to a few kHz and does not change the band, so LoTW matching is not affected. To keep the exact transmit frequency, correct the frequency by hand before logging.

## Settings (Settings > General)
- **My callsign**: written to STATION_CALLSIGN of every QSO. It must match your TQSL Station Location (otherwise TQSL reports an error). Leave blank to omit it.
- **QSL message** (default TNX QSO): written to QSLMSG of every QSO. Leave blank to omit it.
- **Comment template buttons**: the text of the 4 buttons.
- Grid locator and TX power are not recorded. Set them in your TQSL Station Location.

## ADIF fields written
CALL, STATION_CALLSIGN, BAND, MODE, SUBMODE, FREQ, QSO_DATE, TIME_ON, RST_RCVD, RST_SENT, COMMENT, QSLMSG (only those with a value)
- USB/LSB → MODE=SSB, SUBMODE=USB/LSB; FT4 → MODE=MFSK, SUBMODE=FT4; DSTAR → MODE=DIGITALVOICE, SUBMODE=DSTAR.
- If the frequency is empty, only BAND is written.
- Files are written in UTF-8. A Shift_JIS ADIF (e.g. from CTESTWIN) becomes UTF-8 when saved.

## Where data goes
- The program writes only to the ADIF file you choose (and its `.bak`), the settings file `log_simple_settings.json` in the same folder as the exe, and the radio's COM port.
- Nothing is sent over the Internet.

## Run from source / build the exe
Python 3 is required.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install pyserial pyinstaller
.\.venv\Scripts\python.exe log_simple.py --selftest
.\.venv\Scripts\python.exe log_simple.py
.\.venv\Scripts\pyinstaller.exe --noconfirm --onefile --windowed --icon icon.ico --name Log_Simple log_simple.py
```

`--selftest` runs a self-test against simulated radios (no radio needed).

## Notes
- This is an unofficial program made by an individual. It is not affiliated with YAESU or ICOM.
- Use at your own risk. Keep a backup of important logs elsewhere.
- License: MIT ([LICENSE](LICENSE))
- Copyright notices and licenses of the components included in the exe (Python, pyserial, etc.) are in [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt).
