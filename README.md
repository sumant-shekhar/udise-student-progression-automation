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

3. Run the script you need:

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

## Files
- `app.py`: update student profile sections (GP, EP, FP, PP)
- `progression_bot.py`: update promotion/progression rows
- `login_cred.py`: local login credentials shared by the scripts; do not commit this file
- `login_cred.example.py`: safe template for creating the local credentials file
- `helper.py`: shared browser helper functions
- `get_xpaths.py`: scans the current page and SPA navigation, collecting visible text, tables, inputs, links, buttons, and XPath values
- `captcha_sol.py`: optional captcha solving helper

## Notes
- The script waits for captcha before continuing.
- Press ENTER only when you are on the correct page.
- This repo is old and was used locally; keep that in mind.
