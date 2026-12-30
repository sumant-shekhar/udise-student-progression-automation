import json
import random
import re
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import (
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)
import extractor
import helper  # our helper functions
from login_cred import PASSWORD, USERNAME


SAVE_SELECTORS = [
    "button.btn21.btn-save[type='submit']",
    "button.btn-save[type='submit']",
    "xpath=//button[not(ancestor::*[contains(@class,'swal2-popup')]) and normalize-space(span/text())='Save']",
    "xpath=//button[not(ancestor::*[contains(@class,'swal2-popup')]) and normalize-space(.)='Save']",
    "xpath=/html/body/app-root/app-admin-dashboard/div[2]/div[2]/main/div/div/div/app-edit-student-new-ac/div[3]/div/app-general-info-edit-new-ac/div[1]/div/div/div/div/form/div[4]/div/div/div/button[1]",
]
NEXT_SELECTORS = [
    "button.btn21.btn-next[type='button']:not(:has-text('Back To School Dashboard'))",
    "button.btn-next[type='button']:not(:has-text('Back To School Dashboard'))",
    "button[matsteppernext]:not(:has-text('Back To School Dashboard'))",
    "xpath=//button[@type='button' and @matsteppernext and not(contains(normalize-space(.),'Back To School Dashboard'))]",
    "xpath=//button[not(ancestor::*[contains(@class,'swal2-popup')]) and normalize-space(.)='Next']",
    "xpath=/html/body/app-root/app-admin-dashboard/div[2]/div[2]/main/div/div/div/app-edit-student-new-ac/div[3]/div/app-general-info-edit-new-ac/div[1]/div/div/div/div/form/div[4]/div/div/div/button[2]",
]
NEXT_STUDENT_SELECTORS = [
    ".swal2-popup button.swal2-cancel.swal2-styled:text-is('Next Student')",
    ".swal2-popup button.swal2-cancel:has-text('Next Student')",
    ".swal2-popup button:has-text('Next Student')",
    "button:has-text('Next Student')",
    "xpath=//button[normalize-space(.)='Next Student']",
]
RUNTIME_SELECTORS = {}
PENDING_ADMISSION_NUMBERS = {}
ADMISSION_COUNTER_FILE = Path(__file__).resolve().parent / "admission_counter.txt"
ERROR_LOG_FILE = Path(__file__).resolve().parent / "error_log.json"


def _log_error_event(section_name, popup_text, invalid_fields, action_taken):
    """Append a lightweight diagnostic entry (no sensitive field values) to error_log.json."""
    try:
        entries = []
        if ERROR_LOG_FILE.exists():
            try:
                loaded = json.loads(ERROR_LOG_FILE.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    entries = loaded
            except json.JSONDecodeError:
                entries = []
        entries.append(
            {
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "section": section_name,
                "popup_text": (popup_text or "")[:400],
                "invalid_fields": invalid_fields[:15],
                "action_taken": action_taken,
            }
        )
        entries = entries[-200:]
        ERROR_LOG_FILE.write_text(
            json.dumps(entries, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def _find_invalid_fields(page):
    """Detect visible red-highlighted or invalid form controls on the current step."""
    script = """() => {
        const clean = (s) => (s || "").replace(/\\s+/g, " ").trim();
        const isVisible = (el) => {
            if (!el) return false;
            const style = window.getComputedStyle(el);
            if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
        };
        const isRed = (color) => {
            const m = (color || "").match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/);
            if (!m) return false;
            const r = Number(m[1]), g = Number(m[2]), b = Number(m[3]);
            return r > 150 && r > g * 1.35 && r > b * 1.35;
        };
        const root = document.querySelector("app-edit-student-new-ac") || document;
        const formSubmitted = Boolean(root.querySelector("form.ng-submitted"));
        const controls = root.querySelectorAll("input, select, textarea, ng-select, ng-multiselect-dropdown");
        const found = [];
        const seen = new Set();

        for (const el of controls) {
            if (!isVisible(el)) continue;
            if (el.tagName.toLowerCase() === "input" && ["hidden", "submit", "button"].includes(el.type)) continue;
            if (el.closest(".swal2-popup")) continue;
            if (el.closest("ng-select") && el.tagName.toLowerCase() === "input") continue;

            const style = window.getComputedStyle(el);
            const container = el.closest(".form-group, .mat-form-field, .mat-mdc-form-field, .col, .col-md-3, .col-md-4, .col-md-6, .mb-3, .mb-2") || el.parentElement;
            const cls = String(el.className || "");
            const touched = /\\bng-touched\\b/.test(cls) || formSubmitted;
            const ngInvalid = /\\bng-invalid\\b/.test(cls) && touched;
            const isInvalidCls = /\\b(is-invalid|mat-form-field-invalid|mdc-text-field--invalid)\\b/.test(cls);
            const ariaInvalid = el.getAttribute("aria-invalid") === "true";
            const redBorder = [style.borderColor, style.borderBottomColor, style.outlineColor].some(isRed);

            let errorText = "";
            if (container) {
                const errNode = container.querySelector(".invalid-feedback, .mat-error, .mat-mdc-form-field-error, [role='alert'], .text-danger");
                if (errNode && isVisible(errNode)) {
                    const txt = clean(errNode.innerText);
                    if (txt && txt !== "*" && txt.length < 140) {
                        errorText = txt;
                    }
                }
            }

            const reasons = [];
            if (ariaInvalid) reasons.push("aria-invalid");
            if (isInvalidCls) reasons.push("invalid-class");
            if (redBorder) reasons.push("red-border");
            if (ngInvalid) reasons.push("ng-invalid");
            if (errorText) reasons.push(errorText);
            if (!reasons.length) continue;

            let label = "";
            if (el.id) {
                const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                if (lbl) label = clean(lbl.innerText);
            }
            if (!label && container) {
                const lbl = container.querySelector("label");
                if (lbl) label = clean(lbl.innerText);
            }
            if (!label) {
                label = clean(
                    el.getAttribute("aria-label") ||
                    el.getAttribute("formcontrolname") ||
                    el.getAttribute("name") ||
                    el.id ||
                    el.tagName
                );
            }
            const id = el.id || "";
            const name = el.getAttribute("formcontrolname") || el.getAttribute("name") || "";
            const key = `${label}|${id}|${name}`;
            if (seen.has(key)) continue;
            seen.add(key);

            found.push({
                label: label.slice(0, 100),
                id,
                name,
                tag: el.tagName.toLowerCase(),
                reason: reasons.join(", "),
            });
        }
        return found;
    }"""
    try:
        return page.evaluate(script)
    except PlaywrightError:
        return []


def _print_invalid_fields(invalid_fields):
    if not invalid_fields:
        return
    print("Detected highlighted/invalid field(s):")
    for field in invalid_fields[:10]:
        ident = f"#{field['id']}" if field.get("id") else (field.get("name") or field.get("tag"))
        print(f"  - {field['label']} ({ident}) [{field['reason']}]")


def _dismiss_error_popup(page, timeout=3000):
    """Close a visible SweetAlert2 error popup if one is open."""
    popup = page.locator(".swal2-popup").filter(visible=True).first
    try:
        if not popup.count():
            return True
    except PlaywrightError:
        return True

    button_candidates = [
        popup.locator("button.swal2-confirm").filter(visible=True).first,
        popup.locator("button").filter(has_text=re.compile(r"^\s*(ok|okay|close)\s*$", re.IGNORECASE)).filter(visible=True).first,
    ]
    for btn in button_candidates:
        try:
            if btn.count() and btn.is_enabled():
                _robust_click(btn, "error popup close", timeout=timeout, scroll=False, allow_js_fallback=True)
                popup.wait_for(state="hidden", timeout=2000)
                return True
        except PlaywrightError:
            continue
    return False


def _click_stepper_tab(page, tab_label, timeout=5000):
    """Click a step tab in the top #stepper bar by visible label."""
    step = (
        page.locator("#stepper .step")
        .filter(has_text=re.compile(re.escape(tab_label), re.IGNORECASE))
        .filter(visible=True)
        .first
    )
    try:
        step.wait_for(state="visible", timeout=timeout)
        _robust_click(step, f"'{tab_label}' tab", timeout=timeout, scroll=False, allow_js_fallback=True)
        page.wait_for_timeout(800)
        return True
    except PlaywrightError as error:
        print(f"Could not switch to '{tab_label}' tab: {error}")
        return False


def _heal_er1010(page, current_section_name):
    """Auto-recover from ER1010 by saving General Profile and returning to the current step."""
    print("Auto-healing ER1010: switching to General Profile to save GP first...")
    if not _dismiss_error_popup(page):
        print("Could not dismiss ER1010 popup automatically.")
        return False
    if not _click_stepper_tab(page, "General Profile"):
        return False

    try:
        page.locator("app-general-info-edit-new-ac button.btn-save").filter(visible=True).first.wait_for(
            state="visible", timeout=10000
        )
    except PlaywrightTimeoutError:
        print("General Profile form did not become visible during ER1010 recovery.")
        return False

    if not update_general_profile(page):
        print("Could not auto-save General Profile during ER1010 recovery.")
        return False

    # Confirm we're back on the original step tab
    tab_name = "Enrolment Profile" if "enrol" in current_section_name.lower() else current_section_name
    active_step = page.locator("#stepper .step.active").filter(visible=True).first
    try:
        active_text = " ".join(active_step.inner_text().split()).lower() if active_step.count() else ""
    except PlaywrightError:
        active_text = ""

    if tab_name.lower() not in active_text:
        _click_stepper_tab(page, tab_name)
    page.wait_for_timeout(600)
    print(f"ER1010 recovery complete; retrying {current_section_name}...")
    return True


class StopRequested(Exception):
    """Raised when the user asks to stop immediately (typing 'q' or EOF)."""


def _prompt(message):
    """Read trimmed input from stdin, returning None on EOF."""
    try:
        return input(message).strip()
    except EOFError:
        return None


def _normalize_option_text(text):
    collapsed = " ".join((text or "").split()).lower()
    return re.sub(r"\s*-\s*", "-", collapsed)


def _is_editable(locator):
    return locator.count() > 0 and locator.is_visible() and locator.is_enabled()


def _read_admission_counter():
    try:
        raw = ADMISSION_COUNTER_FILE.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return 0
    # A damaged file raises ValueError instead of silently restarting at 1
    return int(raw)


def peek_next_admission_number():
    """Return the next sequential admission number without advancing the file yet."""
    return _read_admission_counter() + 1


def commit_admission_number(number):
    """Atomically advance the admission counter after a section save succeeds."""
    current = _read_admission_counter()
    if number <= current:
        return current
    tmp_file = ADMISSION_COUNTER_FILE.with_suffix(".txt.tmp")
    tmp_file.write_text(f"{number}\n", encoding="utf-8")
    tmp_file.replace(ADMISSION_COUNTER_FILE)
    return number


def _current_student_key(page):
    """Identify the currently open student using URL + header PEN when available."""
    url_part = ""
    pen_part = ""
    try:
        url_part = page.url.split("?")[0]
    except PlaywrightError:
        pass
    try:
        pen_pill = (
            page.locator("app-edit-student-new-ac .card.student-card span.pill")
            .filter(has_text=re.compile(r"^\s*PEN\s*:", re.IGNORECASE))
            .filter(visible=True)
            .first
        )
        if pen_pill.count():
            pen_text = pen_pill.locator("b").first.inner_text().strip()
            if pen_text:
                pen_part = pen_text
    except PlaywrightError:
        pass
    return (url_part, pen_part) if (url_part or pen_part) else None


def login(page):
    if not USERNAME or not PASSWORD:
        print("USERNAME or PASSWORD is missing in login_cred.py.")
        return False

    print("logging in...")
    try:
        page.goto("https://auth.udiseplus.gov.in/login", wait_until="domcontentloaded", timeout=30000)
    except PlaywrightError as error:
        print(f"Could not open login page: {error}")
        return False

    if not helper.fill_first_available(
        page,
        ["#username", "#username-field", "input[name='username']"],
        USERNAME,
        "Username",
    ):
        return False
    if not helper.fill_first_available(
        page,
        ["#password", "#password-field", "input[name='password']"],
        PASSWORD,
        "Password",
    ):
        return False

    return True


def _scoped_selectors(selectors, section_selector=None):
    if not section_selector:
        return list(selectors)
    scoped = []
    for selector in selectors:
        if selector.startswith("xpath=") or selector.startswith(section_selector):
            continue
        scoped.append(f"{section_selector} {selector}")
    return [*scoped, *selectors]


def _resolve_control(page, selectors, description, required=True, section_selector=None):
    selector_list = _scoped_selectors(selectors, section_selector=section_selector)
    while True:
        runtime_selector = RUNTIME_SELECTORS.get(description)
        candidates = [runtime_selector, *selector_list]
        for selector in candidates:
            if not selector:
                continue
            try:
                locator = page.locator(selector).filter(visible=True).first
                if locator.count() and locator.is_enabled():
                    return locator
            except PlaywrightError:
                if selector == runtime_selector:
                    RUNTIME_SELECTORS.pop(description, None)
                continue
        if not required:
            print(f"Optional {description} control was not available.")
            return None

        print(f"Current page: {page.url}")
        print(f"Expected a visible {description} control. Navigate to the correct form first.")
        correction = _prompt(
            "Then press Enter to retry, paste that control's XPath to try it now, "
            "or type q to stop: "
        )
        if correction is None or correction.lower() == "q":
            raise StopRequested()
        if not correction:
            continue

        try:
            selector = f"xpath={correction}"
            locator = page.locator(selector).filter(visible=True).first
            if locator.count() and locator.is_enabled():
                RUNTIME_SELECTORS[description] = selector
                return locator
        except PlaywrightError as error:
            print(f"That XPath could not be used: {error}")
        print("The supplied XPath was not visible and enabled. You can try another XPath.")


def _robust_click(locator, description, timeout=3000, scroll=True, allow_js_fallback=True):
    """Click a visible, enabled element without hanging on CSS stability animations."""
    if scroll:
        try:
            locator.evaluate("el => el.scrollIntoView({block: 'center', behavior: 'instant'})")
        except PlaywrightError:
            pass

    try:
        locator.click(timeout=timeout)
        return True
    except PlaywrightError as first_error:
        try:
            if not (locator.count() and locator.is_visible() and locator.is_enabled()):
                raise first_error
        except PlaywrightError:
            raise first_error

        print(f"Retrying {description} click with force=True after stability/action error...")
        try:
            locator.click(force=True, timeout=timeout)
            return True
        except PlaywrightError:
            if not allow_js_fallback:
                raise
            print(f"Retrying {description} click via DOM el.click()...")
            locator.evaluate("el => el.click()")
            return True


def _click_with_runtime_xpath(page, selectors, description, required=True, section_selector=None):
    locator = _resolve_control(
        page,
        selectors,
        description,
        required=required,
        section_selector=section_selector,
    )
    if locator is None:
        return False
    try:
        return _robust_click(locator, description, timeout=5000, scroll=True, allow_js_fallback=False)
    except PlaywrightError as error:
        print(f"Could not click {description}: {error}")
        return False


def _close_popup(page, description, timeout=15000, advance=True, return_text=False):
    """Wait for a popup and close it. Returns "advanced", "closed", "none", or "error"."""
    def _wrap(status, text=""):
        return (status, text) if return_text else status

    popup = page.locator(".swal2-popup").filter(visible=True).first
    try:
        popup.wait_for(state="visible", timeout=timeout)
    except PlaywrightTimeoutError:
        return _wrap("none")

    try:
        popup_text = " ".join(popup.inner_text().split())
    except PlaywrightError:
        popup_text = ""
    print(f"{description} popup: {popup_text}")

    try:
        if popup.locator(".swal2-error").filter(visible=True).count():
            if "er1010" in popup_text.lower():
                print(
                    "Hint (ER1010): General Profile (GP) is not saved yet on the server. "
                    "Make sure Mother Tongue (and other required GP fields) are set and GP is saved first."
                )
            return _wrap("error", popup_text)
    except PlaywrightError:
        pass

    next_button = popup.locator("button.swal2-cancel:text-is('Next')").filter(visible=True).first
    confirm_button = popup.locator("button.swal2-confirm").filter(visible=True).first

    target = None
    outcome = "closed"
    if advance:
        try:
            if next_button.count() and next_button.is_enabled():
                target = next_button
                outcome = "advanced"
        except PlaywrightError:
            pass

    if target is None:
        try:
            if confirm_button.count() and confirm_button.is_enabled():
                target = confirm_button
                outcome = "closed"
        except PlaywrightError:
            return _wrap("none", popup_text)

    if target is None:
        return _wrap("none", popup_text)

    for attempt in range(2):
        try:
            target.click(timeout=5000)
            page.wait_for_timeout(1200 if outcome == "advanced" else 700)
            return _wrap(outcome, popup_text)
        except PlaywrightError as error:
            if attempt == 1:
                print(f"Could not dismiss {description} popup: {error}")
                return _wrap("none", popup_text)
            page.wait_for_timeout(300)
    return _wrap("none", popup_text)


def _click_popup_action(page, action, timeout=10000):
    popup = page.locator(".swal2-popup").filter(visible=True).first
    try:
        popup.wait_for(state="visible", timeout=timeout)
    except PlaywrightTimeoutError:
        return "none"

    popup_text = " ".join(popup.inner_text().split())
    print(f"Confirmation popup: {popup_text}")
    if popup.locator(".swal2-error").filter(visible=True).count():
        return "error"

    for button in popup.locator("button").all():
        try:
            if (
                " ".join(button.inner_text().split()) == action
                and button.is_visible()
                and button.is_enabled()
            ):
                button.click(timeout=5000)
                page.wait_for_timeout(700)
                return "clicked"
        except PlaywrightError:
            continue

    print(f"The popup did not contain an enabled '{action}' button.")
    return "none"


def _click_next_student(page, timeout=20000, click_attempts=3):
    """Wait for and reliably click the 'Next Student' popup button.

    Returns "clicked", "error", or "missing".
    """
    deadline = time.monotonic() + (timeout / 1000)
    clicks = 0
    error_popup = page.locator(".swal2-popup .swal2-error").filter(visible=True).first

    while time.monotonic() < deadline:
        try:
            if error_popup.count():
                popup = page.locator(".swal2-popup").filter(visible=True).first
                popup_text = " ".join(popup.inner_text().split()) if popup.count() else ""
                print(f"Popup error after save: {popup_text}")
                return "error"
        except PlaywrightError:
            pass

        button = None
        for selector in NEXT_STUDENT_SELECTORS:
            try:
                candidate = page.locator(selector).filter(visible=True).first
                if candidate.count() and candidate.is_enabled():
                    button = candidate
                    break
            except PlaywrightError:
                continue

        if button is None:
            try:
                page.wait_for_timeout(300)
            except PlaywrightError:
                return "clicked" if clicks > 0 else "missing"
            continue

        try:
            if clicks == 0:
                _robust_click(button, "'Next Student'", timeout=3000, scroll=False, allow_js_fallback=True)
            else:
                print(f"Retrying 'Next Student' click via DOM el.click() ({clicks + 1}/{click_attempts})...")
                button.evaluate("el => el.click()")
            clicks += 1
            try:
                button.wait_for(state="hidden", timeout=2000)
                return "clicked"
            except PlaywrightTimeoutError:
                if clicks >= click_attempts or time.monotonic() >= deadline:
                    return "clicked"
                print(f"'Next Student' popup is still visible; retrying click ({clicks}/{click_attempts})...")
        except PlaywrightError as error:
            print(f"Retrying 'Next Student' click after transient error: {error}")
            try:
                page.wait_for_timeout(300)
            except PlaywrightError:
                return "clicked" if clicks > 0 else "missing"

    return "clicked" if clicks > 0 else "missing"


def _save_section(page, section_name, advance=True, section_selector=None, repair_fn=None, max_auto_retries=2):
    helper.scroll_down(page)
    save_description = f"{section_name} Save"
    if _resolve_control(page, SAVE_SELECTORS, save_description, section_selector=section_selector) is None:
        return False

    before_save = helper.fill_required_dropdowns(page, pause_for_manual=True)
    if not before_save.ok:
        print(f"Cannot save {section_name}: required dropdowns remain unresolved.")
        return False

    er1010_healed = False
    auto_retries = 0

    while True:
        if not _click_with_runtime_xpath(
            page, SAVE_SELECTORS, save_description, section_selector=section_selector
        ):
            return False
        result, popup_text = _close_popup(page, section_name, advance=advance, return_text=True)
        if result == "advanced":
            return True
        if result == "error":
            invalid_fields = _find_invalid_fields(page)
            _print_invalid_fields(invalid_fields)

            if (
                "er1010" in popup_text.lower()
                and section_name != "General profile"
                and not er1010_healed
            ):
                er1010_healed = True
                _log_error_event(section_name, popup_text, invalid_fields, "auto_heal_er1010")
                if _heal_er1010(page, section_name):
                    if repair_fn is not None:
                        try:
                            repair_fn(page)
                        except PlaywrightError:
                            pass
                    continue

            dismissed = _dismiss_error_popup(page)
            page.wait_for_timeout(1200)
            repaired = False
            if repair_fn is not None:
                try:
                    repaired = bool(repair_fn(page))
                except PlaywrightError:
                    pass
            try:
                auto_dd = helper.fill_required_dropdowns(page, pause_for_manual=False)
                repaired = auto_dd.changed or repaired
            except PlaywrightError:
                pass

            can_auto_retry = dismissed and (
                auto_retries == 0 or (auto_retries < max_auto_retries and repaired)
            )
            if can_auto_retry:
                auto_retries += 1
                _log_error_event(section_name, popup_text, invalid_fields, f"auto_retry_{auto_retries}")
                note = "after applying safe field fixes" if repaired else "after closing error popup"
                print(
                    f"Auto-retry {auto_retries}/{max_auto_retries} for {section_name} ({note})..."
                )
                continue

            _log_error_event(section_name, popup_text, invalid_fields, "manual_needed")
            msg = (
                "The site still reported an error. Fix the highlighted field(s) in the browser, "
                "then press Enter to save again (or type q to stop): "
                if dismissed
                else "The site reported an error. Fix it in the browser, close the popup, "
                "then press Enter to save again (or type q to stop): "
            )
            answer = _prompt(msg)
            if answer is None or answer.lower() == "q":
                raise StopRequested()
            continue

        after_save = helper.fill_required_dropdowns(page, pause_for_manual=True)
        if not after_save.ok:
            print(f"Cannot finish {section_name}: required dropdowns remain unresolved.")
            return False
        if after_save.changed:
            continue

        if result == "none":
            invalid_fields = _find_invalid_fields(page)
            _print_invalid_fields(invalid_fields)
            answer = _prompt(
                f"No save confirmation popup appeared for {section_name}. "
                "Check the browser, then press Enter to save again, "
                "type 'next' to continue anyway, or 'q' to stop: "
            )
            if answer is None or answer.lower() == "q":
                raise StopRequested()
            if answer.lower() == "next":
                break
            continue

        break

    if advance:
        if not _click_with_runtime_xpath(
            page,
            NEXT_SELECTORS,
            f"{section_name} Next",
            section_selector=section_selector,
        ):
            return False
        # Give the next section time to replace this one before looking for Save.
        page.wait_for_timeout(1500)
    return True


def wait_for_first_form(context):
    """Poll every tab until a General Profile form is on screen."""
    print("Sign in yourself, then open the first student's General Profile.")
    selector = "app-general-info-edit-new-ac button.btn-save"
    while context.pages:
        for tab in reversed(context.pages):
            try:
                if tab.locator(selector).filter(visible=True).count():
                    print("General Profile found; starting.")
                    return tab
            except PlaywrightError:
                continue
        try:
            context.pages[-1].wait_for_timeout(1000)
        except PlaywrightError:
            continue
    return None


def _find_form_tab(context, previous_key=None):
    """Return a tab showing the next student's General Profile form, or None if not ready."""
    selector = "app-general-info-edit-new-ac button.btn-save"
    for tab in reversed(context.pages):
        try:
            if not tab.locator(selector).filter(visible=True).count():
                continue
            if previous_key is not None and _current_student_key(tab) == previous_key:
                continue
            tab.bring_to_front()
            return tab
        except PlaywrightError:
            continue
    return None


def wait_for_next_form(context, timeout_seconds=30, previous_key=None):
    """Wait for the next student's General Profile form; prompt if timed out."""
    while context.pages:
        deadline = time.monotonic() + timeout_seconds
        while context.pages and time.monotonic() < deadline:
            tab = _find_form_tab(context, previous_key=previous_key)
            if tab is not None:
                return tab
            try:
                context.pages[-1].wait_for_timeout(1000)
            except PlaywrightError:
                continue

        if not context.pages:
            return None

        print("Next student's General Profile form did not appear within the wait window.")
        for tab in context.pages:
            try:
                print(f"- {tab.url}")
            except PlaywrightError:
                continue
        answer = _prompt(
            "Fix or open the next student's form in the browser, "
            "then press Enter to retry (or type q to stop): "
        )
        if answer is None or answer.lower() == "q":
            return None
        # After manual confirmation, accept whichever student form is open
        previous_key = None

    return None


def _run_step_with_retry(step_name, step_fn, page):
    """Run a step function; prompt to retry on errors, stop immediately on StopRequested."""
    while True:
        try:
            ok = step_fn(page)
        except StopRequested:
            return False
        if ok:
            return True
        print(f"Issue encountered during '{step_name}'.")
        answer = _prompt(
            "Fix it in the browser if needed, then press Enter to retry this step "
            "(or type q to stop): "
        )
        if answer is None or answer.lower() == "q":
            return False


def _is_unselected(select_locator):
    val = select_locator.input_value().strip().lower()
    return not val or val in {"0", "null", "undefined"} or val.endswith(": null") or val.endswith(": ''")


def _radio_group_unset(page, base_name):
    yes_radio = page.locator(f"#{base_name}Y").first
    no_radio = page.locator(f"#{base_name}N").first
    yes_checked = yes_radio.count() > 0 and yes_radio.is_checked()
    no_checked = no_radio.count() > 0 and no_radio.is_checked()
    return not yes_checked and not no_checked


def _ng_select_value_text(select_locator):
    labels = select_locator.locator(".ng-value-label")
    values = []
    for i in range(labels.count()):
        text = " ".join(labels.nth(i).inner_text().split())
        if text:
            values.append(text)
    return " ".join(values)


def _ng_select_has_value(select_locator):
    text = _ng_select_value_text(select_locator).lower()
    return bool(text) and text not in {"select", "select...", "choose", "none", "null"}


def _select_mother_tongue(page, mother_tongue_select):
    """Select '42-HINDI - Hindi' in the virtual-scrolled ng-select Mother Tongue dropdown."""
    if _ng_select_has_value(mother_tongue_select):
        return True

    combobox = mother_tongue_select.locator(".ng-input[role='combobox'], .ng-input").first
    mt_input = combobox.locator("input").first if combobox.count() else mother_tongue_select.locator("input").first
    if not mt_input.count():
        mt_input = mother_tongue_select.locator("input").first

    # Open the dropdown only if it isn't already expanded
    is_expanded = combobox.count() and combobox.get_attribute("aria-expanded") == "true"
    if not is_expanded:
        container = mother_tongue_select.locator(".ng-select-container").first
        if container.count() and container.is_visible():
            container.click()
        elif _is_editable(mt_input):
            mt_input.click()
        else:
            print("Mother Tongue dropdown could not be opened.")
            return False
        page.wait_for_timeout(150)

    if not _is_editable(mt_input):
        print("Mother Tongue input was not visible and enabled.")
        return False

    mt_input.focus()
    mt_input.fill("")
    mt_input.press_sequentially("42", delay=40)

    listbox_id = (
        mt_input.get_attribute("aria-controls")
        or (combobox.get_attribute("aria-owns") if combobox.count() else None)
    )
    if listbox_id and page.locator(f"#{listbox_id}").count():
        options = page.locator(f"#{listbox_id} .ng-option")
        panel_scroll = page.locator(
            f"#{listbox_id} .scroll-host, #{listbox_id}.scroll-host, .ng-dropdown-panel .scroll-host"
        ).first
    else:
        options = page.locator(".ng-dropdown-panel .ng-option")
        panel_scroll = page.locator(".ng-dropdown-panel .scroll-host").first

    pattern = re.compile(r"^\s*42\s*-\s*hindi\b", re.IGNORECASE)
    target = options.filter(has_text=pattern).filter(visible=True).first
    try:
        target.wait_for(state="visible", timeout=3000)
    except PlaywrightTimeoutError:
        # Fallback for virtual scroll: clear filter and scan the scrollable list
        mt_input.fill("")
        page.wait_for_timeout(200)
        target = None
        if panel_scroll.count() and panel_scroll.is_visible():
            max_scroll = panel_scroll.evaluate("el => el.scrollHeight") or 0
            pos = 0
            step = 300
            while pos <= max_scroll:
                panel_scroll.evaluate("(el, y) => { el.scrollTop = y; }", pos)
                page.wait_for_timeout(120)
                candidate = options.filter(has_text=pattern).filter(visible=True).first
                if candidate.count():
                    target = candidate
                    break
                pos += step
        if target is None:
            mt_input.press("Escape")
            print("Could not find '42-HINDI - Hindi' option in Mother Tongue dropdown.")
            return False

    try:
        target.evaluate("el => el.scrollIntoView({block: 'nearest', behavior: 'instant'})")
    except PlaywrightError:
        pass
    target.click(timeout=5000)
    page.wait_for_timeout(300)

    selected_text = _ng_select_value_text(mother_tongue_select)
    if not pattern.search(selected_text):
        print(f"Mother Tongue did not update to 42-HINDI (current: '{selected_text or 'blank'}').")
        return False
    print(f"Selected mother tongue: {selected_text}")
    return True


def _repair_general_fields(page):
    """Idempotently re-fill safe General Profile defaults; returns True if anything changed."""
    changed = False
    address = page.locator("#address").first
    if _is_editable(address) and not address.input_value().strip():
        address.fill("BHIKHANPUR KOTHI MUZAFFARPUR")
        changed = True

    pincode = page.locator("#pincodeField").first
    if _is_editable(pincode) and not pincode.input_value().strip():
        pincode.fill("842004")
        changed = True

    mother_tongue_select = page.locator("#motherTongue").first
    if mother_tongue_select.count() and mother_tongue_select.is_visible():
        if not _ng_select_has_value(mother_tongue_select):
            if _select_mother_tongue(page, mother_tongue_select):
                changed = True

    category = page.locator("#category").first
    if _is_editable(category) and _is_unselected(category):
        for option in category.locator("option").all():
            if option.is_enabled() and option.get_attribute("value") and "obc" in _normalize_option_text(option.inner_text()):
                category.select_option(option.get_attribute("value"))
                changed = True
                break

    minority = page.locator("#minorityGroup").first
    if _is_editable(minority) and _is_unselected(minority):
        for option in minority.locator("option").all():
            text = _normalize_option_text(option.inner_text())
            val = option.get_attribute("value")
            if option.is_enabled() and val and ("7-na" in text or text == "na" or "not applicable" in text):
                minority.select_option(val)
                changed = True
                break

    for base_name, target_id in (("natInd", "natIndY"), ("isBPL", "isBPLN"), ("ews", "ewsN"), ("oosc", "ooscN")):
        control = page.locator(f"#{target_id}").first
        if control.count() and _radio_group_unset(page, base_name):
            label = page.locator(f"label[for='{target_id}']").first
            if label.count() and label.is_visible():
                label.click()
                if control.is_checked():
                    changed = True

    blood_group = page.locator("#bloodGroup").first
    if _is_editable(blood_group) and _is_unselected(blood_group):
        blood_group.select_option("9")
        changed = True

    return changed


def _repair_enrolment_fields(page):
    """Idempotently re-fill safe Enrolment defaults without touching the admission counter."""
    changed = False
    medium = page.locator("#medium").first
    if _is_editable(medium) and medium.input_value().strip() != "4":
        medium.select_option(value="4")
        changed = True

    for control_id, val in (("stuStatusPY", "1"), ("examResultPy", "1")):
        el = page.locator(f"#{control_id}").first
        if _is_editable(el) and _is_unselected(el):
            el.select_option(val)
            changed = True

    language_group = page.locator("#languageGroup").first
    if _is_editable(language_group) and _is_unselected(language_group):
        for option in language_group.locator("option").all():
            text = _normalize_option_text(option.inner_text())
            val = option.get_attribute("value")
            if option.is_enabled() and val and "hindi" in text and "english" in text:
                language_group.select_option(val)
                changed = True
                break

    current_class = helper.detect_student_class(page)
    if current_class is not None:
        previous_class = -1 if current_class == 1 else current_class - 1
        class_py = page.locator("#classPY").first
        if _is_editable(class_py) and _is_unselected(class_py):
            target_val = str(previous_class)
            opt = class_py.locator(f"option[value='{target_val}']").first
            if opt.count() and opt.is_enabled():
                class_py.select_option(target_val)
                changed = True

    for name, low, high in (("examMarksPy", 60, 95), ("attendancePy", 200, 220)):
        box = page.locator(f"input[formcontrolname='{name}']").first
        if _is_editable(box) and not box.input_value().strip():
            box.fill(str(random.randint(low, high)))
            changed = True

    return changed


def _repair_facility_fields(page):
    """Idempotently re-fill safe Facility defaults without prompting."""
    changed = False
    ranges = helper.CLASS_MEASUREMENT_RANGES
    student_class = helper.detect_student_class(page)
    if student_class in ranges:
        height = page.locator("#height").filter(visible=True).first
        weight = page.locator("#weight").filter(visible=True).first
        if _is_editable(height) and not height.input_value().strip():
            low_h, high_h = ranges[student_class]["height_cm"].values()
            height.fill(str(random.randint(low_h, high_h)))
            changed = True
        if _is_editable(weight) and not weight.input_value().strip():
            low_w, high_w = ranges[student_class]["weight_kg"].values()
            weight.fill(str(random.randint(low_w, high_w)))
            changed = True

    if _radio_group_unset(page, "facProv") and _select_facility_option(page, "facProvY", "Facilities provided: Yes"):
        changed = True
    for base_name, control_id, desc in (
        ("olympdsNlc", "olympdsNlcN", "Competitions/Olympiads: No"),
        ("ncc", "nccN", "NCC: No"),
        ("nss", "nssN", "NSS: No"),
        ("scouts", "scoutsN", "Scouts: No"),
    ):
        if _radio_group_unset(page, base_name) and _select_facility_option(page, control_id, desc):
            changed = True

    for control_id, val in (("schoolDistance", "2"), ("parEducation", "5")):
        dd = page.locator(f"#{control_id}").first
        if _is_editable(dd) and _is_unselected(dd):
            dd.select_option(val)
            if dd.input_value() == val:
                changed = True

    return changed


def update_general_profile(page):
    print("doing step 1: general profile")
    try:
        phone = page.locator("#phoneNo").first
        if phone.count() and phone.is_visible():
            phone_value = phone.input_value().strip()
            if not phone_value or phone_value in {"9999999991", "9999999999"}:
                print("Phone number is blank or a placeholder; enter a real number manually if required.")

        # 1. Address (if empty -> "BHIKHANPUR KOTHI MUZAFFARPUR")
        address = page.locator("#address").first
        if _is_editable(address) and not address.input_value().strip():
            address.fill("BHIKHANPUR KOTHI MUZAFFARPUR")

        # 2. Pincode (if empty -> "842004")
        pincode = page.locator("#pincodeField").first
        if _is_editable(pincode) and not pincode.input_value().strip():
            pincode.fill("842004")

        # 3. Mother tongue ng-select dropdown (if blank or "Select" placeholder -> pick "42-HINDI - Hindi")
        mother_tongue_select = page.locator("#motherTongue").first
        if mother_tongue_select.count() and mother_tongue_select.is_visible():
            if not _select_mother_tongue(page, mother_tongue_select):
                return False

        # 4. Category dropdown -> if not selected, select "4 - OBC"
        category = page.locator("#category").first
        if _is_editable(category) and _is_unselected(category):
            selected_cat = False
            for option in category.locator("option").all():
                if not option.is_enabled():
                    continue
                text = _normalize_option_text(option.inner_text())
                val = option.get_attribute("value")
                if val and "obc" in text:
                    category.select_option(val)
                    selected_cat = True
                    break
            if not selected_cat:
                print("Could not find an enabled OBC option in Category dropdown.")
                return False

        # 5. Minority group dropdown -> if not selected, select "7-NA"
        minority = page.locator("#minorityGroup").first
        if _is_editable(minority) and _is_unselected(minority):
            selected_min = False
            for option in minority.locator("option").all():
                if not option.is_enabled():
                    continue
                text = _normalize_option_text(option.inner_text())
                val = option.get_attribute("value")
                if val and ("7-na" in text or text == "na" or "not applicable" in text):
                    minority.select_option(val)
                    selected_min = True
                    break
            if not selected_min:
                print("Could not find an enabled '7-NA' option in Minority Group dropdown.")
                return False

        # 6. Radios (only if neither Yes nor No is already selected)
        radio_targets = (
            ("natInd", "natIndY"),
            ("isBPL", "isBPLN"),
            ("ews", "ewsN"),
            ("oosc", "ooscN"),
        )
        for base_name, target_id in radio_targets:
            control = page.locator(f"#{target_id}").first
            if not control.count():
                continue
            if _radio_group_unset(page, base_name):
                label = page.locator(f"label[for='{target_id}']").first
                if label.count() and label.is_visible():
                    label.click()
                    if not control.is_checked():
                        print(f"Could not select radio option '{target_id}' in General profile.")
                        return False

        # 7. Blood group -> if not selected, select "9" ("Under Investigation - Result will be updated soon")
        blood_group = page.locator("#bloodGroup").first
        if _is_editable(blood_group) and _is_unselected(blood_group):
            blood_group.select_option("9")

        return _save_section(
            page,
            "General profile",
            section_selector="app-general-info-edit-new-ac",
            repair_fn=_repair_general_fields,
        )
    except (PlaywrightError, ValueError) as e:
        print("error in step 1:", e)
        return False


def update_enrolment_profile(page):
    print("doing step 2: enrolment profile")
    try:
        current_class = helper.detect_student_class(page)
        student_key = _current_student_key(page)

        pending_admission = None
        admission_number = "unchanged"
        admission = page.locator("#admNo").first
        if _is_editable(admission):
            existing_adm = admission.input_value().strip()
            if not existing_adm:
                pending_admission = peek_next_admission_number()
                admission_number = pending_admission
                admission.fill(str(pending_admission))
                if student_key is not None:
                    PENDING_ADMISSION_NUMBERS[student_key] = pending_admission
            elif student_key in PENDING_ADMISSION_NUMBERS and existing_adm == str(PENDING_ADMISSION_NUMBERS[student_key]):
                pending_admission = PENDING_ADMISSION_NUMBERS[student_key]
                admission_number = f"{pending_admission} (pending retry)"

        medium = page.locator("#medium").first
        if _is_editable(medium):
            if medium.input_value().strip() != "4":
                medium.select_option(value="4")
            if medium.input_value().strip() != "4":
                print("Could not select 4-Hindi for Medium of Instruction.")
                return False

        status = page.locator("#stuStatusPY").first
        if _is_editable(status) and _is_unselected(status):
            status.select_option("1")

        exam_result = page.locator("#examResultPy").first
        if _is_editable(exam_result) and _is_unselected(exam_result):
            exam_result.select_option("1")

        language_group = page.locator("#languageGroup").first
        if _is_editable(language_group) and _is_unselected(language_group):
            selected_language_group = False
            for option in language_group.locator("option").all():
                if not option.is_enabled():
                    continue
                text = _normalize_option_text(option.inner_text())
                value = option.get_attribute("value")
                if value and "hindi" in text and "english" in text:
                    language_group.select_option(value)
                    selected_language_group = True
                    print(f"Selected language group: {option.inner_text().strip()}")
                    break
            if not selected_language_group:
                print("English/Hindi language group was not available; select it manually.")
                return False

        # Mandatory/General Subjects -> select every available option.
        component = "ng-multiselect-dropdown[formcontrolname='manadatorySubject']"
        subject_dropdown = page.locator(f"{component} .dropdown-btn").filter(visible=True).first
        try:
            subject_dropdown.wait_for(state="visible", timeout=15000)
        except PlaywrightTimeoutError:
            print("Mandatory/General Subjects dropdown was not available.")
            print(
                f"Debug: url={page.url}, components={page.locator(component).count()}, "
                f"boxes={page.locator(component + ' .dropdown-btn').count()}"
            )
            return False

        mandatory_subjects = subject_dropdown.locator(
            "xpath=ancestor::ng-multiselect-dropdown"
        )
        subject_list = mandatory_subjects.locator(".dropdown-list").first
        try:
            if not subject_list.is_visible():
                subject_dropdown.click()

            subject_items = mandatory_subjects.locator("ul.item2 li.multiselect-item-checkbox")
            subject_items.first.wait_for(state="visible", timeout=5000)
            all_subject_items = subject_items.all()
            if not all_subject_items:
                print("No options found in Mandatory/General Subjects dropdown.")
                return False

            selected_subject_names = []
            for item in all_subject_items:
                checkbox = item.locator("input[type='checkbox']").first
                label_div = item.locator("div").first
                subject_name = " ".join(label_div.inner_text().split())
                if not checkbox.is_checked():
                    label_div.click()
                    page.wait_for_timeout(300)
                if not checkbox.is_checked():
                    print(f"Could not select {subject_name}; check the subject dropdown manually.")
                    return False
                selected_subject_names.append(subject_name)

            print(f"Selected mandatory subjects: {', '.join(selected_subject_names)}")
        finally:
            try:
                if subject_list.is_visible():
                    subject_dropdown.click()
            except PlaywrightError:
                pass

        # Co-Curricular Subjects -> only pick 1 random option if none are selected yet
        co_component = "ng-multiselect-dropdown[formcontrolname='coCurricularSubject']"
        co_dropdown = page.locator(f"{co_component} .dropdown-btn").filter(visible=True).first
        if co_dropdown.count():
            co_subjects = page.locator(co_component).filter(
                has=page.locator(".dropdown-btn").filter(visible=True)
            ).first
            co_list = co_subjects.locator(".dropdown-list").first
            try:
                if not co_list.is_visible():
                    co_dropdown.click()
                co_items = co_subjects.locator("ul.item2 li.multiselect-item-checkbox")
                co_items.first.wait_for(state="visible", timeout=5000)

                all_co_items = co_items.all()
                if not all_co_items:
                    print("No options found in Co-Curricular Subjects dropdown.")
                    return False

                already_checked = [
                    li for li in all_co_items if li.locator("input[type='checkbox']").first.is_checked()
                ]
                if not already_checked:
                    chosen_item = random.choice(all_co_items)
                    chosen_div = chosen_item.locator("div").first
                    chosen_checkbox = chosen_item.locator("input[type='checkbox']").first
                    chosen_name = chosen_div.inner_text().strip()
                    chosen_div.click()
                    page.wait_for_timeout(500)
                    if not chosen_checkbox.is_checked():
                        print(f"Could not select {chosen_name}; check the Co-Curricular dropdown manually.")
                        return False
                    print(f"Selected random co-curricular subject: {chosen_name}")
            finally:
                try:
                    if co_list.is_visible():
                        co_dropdown.click()
                except PlaywrightError:
                    pass

        previous_class = None
        if current_class is not None:
            previous_class = -1 if current_class == 1 else current_class - 1

        class_previous_year = page.locator("#classPY").first
        if previous_class is not None and _is_editable(class_previous_year) and _is_unselected(class_previous_year):
            target_value = str(previous_class)
            matching = class_previous_year.locator(f"option[value='{target_value}']").first
            if matching.count() and matching.is_enabled():
                class_previous_year.select_option(target_value)
            else:
                print(
                    f"Previous class option value '{target_value}' was not available in #classPY; "
                    "select it manually."
                )
        elif previous_class is None:
            print("Could not detect the student's current class; select the previous class manually.")

        print(
            f"Enrolment values checked: class={current_class}, admission={admission_number}, "
            f"previous class={previous_class if previous_class is not None else 'manual'}"
        )
        for name, low, high in (("examMarksPy", 60, 95), ("attendancePy", 200, 220)):
            box = page.locator(f"input[formcontrolname='{name}']").first
            if _is_editable(box) and not box.input_value().strip():
                box.fill(str(random.randint(low, high)))

        saved = _save_section(
            page,
            "Enrolment profile",
            repair_fn=_repair_enrolment_fields,
        )
        if saved and pending_admission is not None:
            commit_admission_number(pending_admission)
            if student_key is not None:
                PENDING_ADMISSION_NUMBERS.pop(student_key, None)
        return saved
    except (PlaywrightError, ValueError) as e:
        print("error in step 2:", e)
        return False


def fill_random_measurements(page) -> bool:
    """Fill random height and weight from the student's class range only if blank."""
    height = page.locator("#height").filter(visible=True).first
    weight = page.locator("#weight").filter(visible=True).first
    height.wait_for(timeout=15000)
    weight.wait_for(timeout=15000)

    height_blank = _is_editable(height) and not height.input_value().strip()
    weight_blank = _is_editable(weight) and not weight.input_value().strip()
    if not height_blank and not weight_blank:
        return True

    ranges = helper.CLASS_MEASUREMENT_RANGES
    student_class = helper.detect_student_class(page)
    if student_class not in ranges:
        answer = _prompt("Class not detected. Enter class 1-12 (q to stop): ")
        if answer is None or answer.lower() == "q":
            raise StopRequested()
        if not answer.isdecimal() or int(answer) not in ranges:
            return False
        student_class = int(answer)

    low_h, high_h = ranges[student_class]["height_cm"].values()
    low_w, high_w = ranges[student_class]["weight_kg"].values()

    if height_blank:
        new_height = random.randint(low_h, high_h)
        height.fill(str(new_height))
        print(f"Class {student_class}: height={new_height}")

    if weight_blank:
        new_weight = random.randint(low_w, high_w)
        weight.fill(str(new_weight))
        print(f"Class {student_class}: weight={new_weight}")

    return True


def _select_facility_option(page, control_id, description):
    control = page.locator(f"#{control_id}").first
    label = page.locator(f"label[for='{control_id}']").first
    if not control.count() or not label.count() or not label.is_visible():
        print(f"Could not find the {description} option in the Facility profile.")
        return False

    if not control.is_checked():
        label.click()
    if not control.is_checked():
        print(f"Could not select {description} in the Facility profile.")
        return False
    return True


def update_facility_profile(page):
    print("doing step 3: facility profile")
    try:
        if not fill_random_measurements(page):
            return False

        # Facilities provided radio pair -> only set if neither Yes nor No is selected
        if _radio_group_unset(page, "facProv"):
            if not _select_facility_option(page, "facProvY", "Facilities provided: Yes"):
                return False

        # Checkboxes (only set if #facProvY is checked and neither textbook nor uniforms is already checked)
        fac_yes = page.locator("#facProvY").first
        if fac_yes.count() and fac_yes.is_checked():
            tb = page.locator("#textbook").first
            uni = page.locator("#uniforms").first
            already_has_facility = (tb.count() and tb.is_checked()) or (uni.count() and uni.is_checked())
            if not already_has_facility:
                for control_id, description in (("textbook", "Free Text Book"), ("uniforms", "Free Uniforms")):
                    if not _select_facility_option(page, control_id, description):
                        return False

        # Yes/No radio pairs -> only select No if neither Yes nor No is already selected
        facility_radio_pairs = (
            ("olympdsNlc", "olympdsNlcN", "Competitions/Olympiads: No"),
            ("ncc", "nccN", "NCC: No"),
            ("nss", "nssN", "NSS: No"),
            ("scouts", "scoutsN", "Scouts: No"),
        )
        for base_name, control_id, description in facility_radio_pairs:
            if _radio_group_unset(page, base_name):
                if not _select_facility_option(page, control_id, description):
                    return False

        dropdown_options = (
            ("schoolDistance", "2", "Distance from school"),
            ("parEducation", "5", "Parent education"),
        )
        for control_id, value, description in dropdown_options:
            dropdown = page.locator(f"#{control_id}").first
            if not _is_editable(dropdown):
                print(f"Could not find an enabled {description} dropdown in the Facility profile.")
                return False
            if _is_unselected(dropdown):
                dropdown.select_option(value)
                if dropdown.input_value() != value:
                    print(f"Could not select value {value} for {description}.")
                    return False

        return _save_section(
            page,
            "Facility profile",
            repair_fn=_repair_facility_fields,
        )
    except (PlaywrightError, ValueError) as e:
        print("error in step 3:", e)
        return False


def complete_preview(page):
    print("doing step 4: preview")
    try:
        helper.scroll_down(page)
        before_submit = helper.fill_required_dropdowns(page, pause_for_manual=True)
        if not before_submit.ok:
            return False

        # Extract into memory while the preview grid is visible, but write to disk only after Save succeeds
        record = extractor.extract_preview_data(page)
        if not record or not record.get("flat"):
            print("Preview review data could not be extracted; stopping before Save so CSV/JSON stays complete.")
            return False

        save_selectors = [
            "app-preview-new-ac button.btn-save[type='submit']",
            "xpath=/html/body/app-root/app-admin-dashboard/div[2]/div[2]/main/div/div/div/app-edit-student-new-ac/div[8]/div/app-preview-new-ac/form/div/div[3]/div[3]/div/div/button[2]",
        ]
        if not _click_with_runtime_xpath(
            page,
            save_selectors,
            "Preview Save",
            section_selector="app-preview-new-ac",
        ):
            return False

        result = _click_popup_action(page, "Okay")
        if result == "error":
            print("The site reported an error; this student is not counted as completed or saved to CSV/JSON.")
            return False
        if result == "none":
            print("The save confirmation was not shown; verify the student status manually.")
            return False

        try:
            if extractor.save_student_record(record):
                flat = record["flat"]
                name = flat.get(
                    "Student's Name (as Per School record/School Admission Register)",
                    "Unknown",
                )
                student_class = flat.get("Class", "")
                student_section = flat.get("Section", "")
                class_label = (
                    f" (Class {student_class}-{student_section})"
                    if student_class and student_section
                    else (f" (Class {student_class})" if student_class else "")
                )
                print(f"Extracted & saved {len(flat)} fields for {name}{class_label}.")
            else:
                print("WARNING: Student saved on portal, but writing CSV/JSON returned False.")
        except OSError as error:
            print(f"WARNING: Student saved on portal, but failed writing CSV/JSON: {error}")

        print("student done!")
        return True
    except (PlaywrightError, ValueError) as e:
        print("error in step 4:", e)
        return False


def start():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()
        try:
            if not login(page):
                return

            page = wait_for_first_form(context)
            if page is None:
                return

            completed_count = 0
            stopped_at = "student 1, General profile"
            while True:
                print(f"processing student {completed_count+1}")

                if not _run_step_with_retry("General profile", update_general_profile, page):
                    stopped_at = f"student {completed_count+1}, General profile"
                    break
                if not _run_step_with_retry("Enrolment profile", update_enrolment_profile, page):
                    stopped_at = f"student {completed_count+1}, Enrolment profile"
                    break
                if not _run_step_with_retry("Facility profile", update_facility_profile, page):
                    stopped_at = f"student {completed_count+1}, Facility profile"
                    break
                if not _run_step_with_retry("Preview", complete_preview, page):
                    stopped_at = f"student {completed_count+1}, Preview"
                    break

                completed_count += 1
                stopped_at = f"after student {completed_count}"
                previous_key = _current_student_key(page)

                next_result = _click_next_student(page)
                if next_result == "clicked":
                    stopped_at = f"student {completed_count+1}, General profile"
                    next_page = wait_for_next_form(context, previous_key=previous_key)
                    if next_page is None:
                        break
                    page = next_page
                else:
                    if next_result == "error":
                        print("\n--- Site reported an error after saving; stopping before next student. ---")
                    else:
                        print("\n--- Class finished! No 'Next Student' button found. ---")
                    answer = _prompt(
                        "Switch to the next class in the browser and open its first student's "
                        "General Profile, then press Enter to continue (or type 'q' to finish): "
                    )
                    if answer is None or answer.lower() == "q":
                        break

                    stopped_at = f"student {completed_count+1}, General profile"
                    next_page = wait_for_first_form(context)
                    if next_page is None:
                        break
                    page = next_page

            print(f"Successfully completed {completed_count} students.")
            print(f"Last position: {stopped_at}")
            _prompt("all done! press enter to close the browser...")
        finally:
            try:
                browser.close()
            except PlaywrightError:
                pass


if __name__ == "__main__":
    start()
