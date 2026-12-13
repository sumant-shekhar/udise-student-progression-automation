# Student Progression Bot

A small local automation script for Udise student progression and profile entry. This is an old repo for a friend and not actively maintained.

## Quick Start

1. Install dependencies:

```bash
make setup
```

If you do not want to use the helper, you can still install manually:

```bash
python3 -m pip install -r requirements.txt
python3 -m playwright install chromium
```

2. Create the local credentials file from the example, then set `USERNAME` and `PASSWORD` in it:

```bash
cp login_cred.example.py login_cred.py
```

`login_cred.py` is Git-ignored. Both automation scripts read credentials from this shared module.

3. Configure the class-based `height_cm` and `weight_kg` bounds in `helper.py` if they need adjustment. By default, the app uses measurements from `measurements.csv` or waits for verified measurements to be entered manually; it does not generate them.

4. Run the script you need:

```bash
make run-app
# or
make run-bot
```

If you do not want to use `make`, you can also run them directly:

```bash
.venv/bin/python app.py
.venv/bin/python progression_bot.py
```

The page scanner can be run with:

```bash
make find-xpaths
```

Navigate and scroll through all required pages in the browser. Press Enter in the terminal to finish. Results are saved continuously to `page_data.json` and `found_xpaths.txt`.
These files can contain student details and are Git-ignored; keep them local and do not share them publicly.
Login/password/CAPTCHA/token-like control values are redacted by the scanner.

To save a full HTML snapshot of the current browser page each time you press Enter, run:

```bash
make extract-html
```

Navigate to each page in the opened browser, then press Enter in the terminal to save it as a new numbered file under `html_extracts/`. Type `q` and press Enter to exit. You can also start at a different URL with `.venv/bin/python extract_html.py --url https://example.com`. HTML snapshots may contain private page data and are Git-ignored.

During profile updates, the bot detects class from the active page and uses configured bounds to flag entered height/weight values for review. It attempts to fill a red/invalid required dropdown only when an enabled option with value `1` exists. Otherwise, it asks for manual review and stops the step if the field is still unresolved. Missing optional controls are reported instead of raising an unhandled selector error.

For a private demo server only, set `DEMO_MEASUREMENTS = True` in `app.py`. The app then asks `helper.py` to generate randomized height and weight within the detected class bounds and fills those fields. This setting defaults to `False`, and demo generation is blocked on `udiseplus.gov.in` hosts.

## Files
- `app.py`: update student profile sections (GP, EP, FP, PP)
- `progression_bot.py`: update promotion/progression rows
- `login_cred.py`: local login credentials shared by the scripts; do not commit this file
- `login_cred.example.py`: safe template for creating the local credentials file
- `page_data.json`: local structured scan output; may contain student details and is Git-ignored
- `helper.py`: shared browser helper functions
- `get_xpaths.py`: scans the current page and SPA navigation, collecting visible text, tables, inputs, links, buttons, and XPath values; records clicked element XPaths
- `extract_html.py`: saves the current page HTML to a new numbered file on each Enter press

## Notes
- CAPTCHA is entered manually in the browser; no CAPTCHA image recognition or auto-solving is used.
- Press ENTER only when you are on the correct page.
- This repo is old and was used locally; keep that in mind.
