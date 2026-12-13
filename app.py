import csv
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import (
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)
import helper # our helper functions
from login_cred import PASSWORD, USERNAME


SAVE_SELECTORS = [
    "button.btn21.btn-save[type='submit']",
    "button.btn-save[type='submit']",
    "button:has-text('Save')",
    "xpath=//button[normalize-space(span/text())='Save']",
    "xpath=//button[normalize-space(.)='Save']",
    "xpath=/html/body/app-root/app-admin-dashboard/div[2]/div[2]/main/div/div/div/app-edit-student-new-ac/div[3]/div/app-general-info-edit-new-ac/div[1]/div/div/div/div/form/div[4]/div/div/div/button[1]",
]
NEXT_SELECTORS = [
    "button.btn21.btn-next[type='button']",
    "button.btn-next[type='button']",
    "button[matsteppernext]",
    "button:has-text('Next')",
    "xpath=//button[@type='button' and @matsteppernext]",
    "xpath=/html/body/app-root/app-admin-dashboard/div[2]/div[2]/main/div/div/div/app-edit-student-new-ac/div[3]/div/app-general-info-edit-new-ac/div[1]/div/div/div/div/form/div[4]/div/div/div/button[2]",
]
RUNTIME_SELECTORS = {}
MEASUREMENTS_CSV = Path(__file__).resolve().parent / "measurements.csv"
ADMISSION_COUNTER_FILE = Path(__file__).resolve().parent / "admission_counter.txt"


def next_admission_number():
    """Read and advance the sequential admission counter."""
    try:
        current = int(ADMISSION_COUNTER_FILE.read_text(encoding="utf-8").strip())
        if current < 1:
            raise ValueError
    except (FileNotFoundError, OSError, ValueError):
        current = 0

    next_number = current + 1
    ADMISSION_COUNTER_FILE.write_text(str(next_number), encoding="utf-8")
    return next_number

def login(page):
    print("logging in...")
    page.goto("https://localhost/login")
    
    # enter username
    if not helper.fill_first_available(
        page,
        ["#username", "#username-field", "input[name='username']"],
        USERNAME,
        "Username",
    ):
        return False
    # enter password
    if not helper.fill_first_available(
        page,
        ["#password", "#password-field", "input[name='password']"],
        PASSWORD,
        "Password",
    ):
        return False
    
    return True


def _resolve_control(page, selectors, description, required=True):
    while True:
        candidates = [RUNTIME_SELECTORS.get(description), *selectors]
        for selector in candidates:
            if not selector:
                continue
            try:
                locator = page.locator(f"{selector} >> visible=true").first
                if locator.count() and locator.is_visible() and locator.is_enabled():
                    return locator
            except PlaywrightError:
                continue
        if not required:
            print(f"Optional {description} control was not available.")
            return None

        print(f"Current page: {page.url}")
        print(f"Expected a visible {description} control. Navigate to the correct form first.")
        try:
            correction = input(
                "Then press Enter to retry, paste that control's XPath to try it now, "
                "or type q to stop: "
            ).strip()
        except EOFError:
            return None
        if correction.lower() == "q":
            return None
        if not correction:
            continue

        try:
            selector = f"xpath={correction}"
            locator = page.locator(selector).first
            if locator.count() and locator.is_visible() and locator.is_enabled():
                RUNTIME_SELECTORS[description] = selector
                return locator
        except PlaywrightError as error:
            print(f"That XPath could not be used: {error}")
        print("The supplied XPath was not visible and enabled. You can try another XPath.")


def _click_with_runtime_xpath(page, selectors, description, required=True):
    locator = _resolve_control(page, selectors, description, required=required)
    if locator is None:
        return False
    try:
        locator.click()
        return True
    except PlaywrightError as error:
        print(f"Could not click {description}: {error}")
        return False


def _close_popup(page, description, timeout=5000):
    """Wait for a popup and close it. Returns "closed", "none" or "error"."""
    button = page.locator("button.swal2-confirm >> visible=true").first
    try:
        button.wait_for(state="visible", timeout=timeout)
    except PlaywrightTimeoutError:
        return "none"

    popup = page.locator(".swal2-popup").first
    print(f"{description} popup: {' '.join(popup.inner_text().split())}")
    if page.locator(".swal2-popup .swal2-error >> visible=true").count():
        return "error"

    button.click()
    page.wait_for_timeout(700)
    return "closed"


def _click_popup_action(page, action, timeout=5000):
    popup = page.locator(".swal2-popup >> visible=true").first
    try:
        popup.wait_for(state="visible", timeout=timeout)
    except PlaywrightTimeoutError:
        return "none"

    popup_text = " ".join(popup.inner_text().split())
    print(f"Confirmation popup: {popup_text}")
    if popup.locator(".swal2-error >> visible=true").count():
        return "error"

    for button in popup.locator("button").all():
        if (
            " ".join(button.inner_text().split()) == action
            and button.is_visible()
            and button.is_enabled()
        ):
            button.click()
            page.wait_for_timeout(700)
            return "clicked"

    print(f"The popup did not contain an enabled '{action}' button.")
    return "none"


def _save_section(page, section_name, advance=True):
    helper.scroll_down(page)
    save_description = f"{section_name} Save"
    if _resolve_control(page, SAVE_SELECTORS, save_description) is None:
        return False

    before_save = helper.fill_required_dropdowns(page, pause_for_manual=True)
    if not before_save.ok:
        print(f"Cannot save {section_name}: required dropdowns remain unresolved.")
        return False

    while True:
        if not _click_with_runtime_xpath(page, SAVE_SELECTORS, save_description):
            return False
        if _close_popup(page, section_name) == "error":
            answer = input(
                "The site reported an error. Fix it in the browser, close the popup, "
                "then press Enter to save again (or type q to stop): "
            ).strip().lower()
            if answer == "q":
                return False
            continue

        after_save = helper.fill_required_dropdowns(page, pause_for_manual=True)
        if not after_save.ok:
            print(f"Cannot finish {section_name}: required dropdowns remain unresolved.")
            return False
        if not after_save.changed:
            break

    if advance:
        if not _click_with_runtime_xpath(page, NEXT_SELECTORS, f"{section_name} Next"):
            return False
        # Give the next section time to replace this one before looking for Save.
        page.wait_for_timeout(1500)
    return True


def wait_for_first_form(context):
    """Poll every tab until a General Profile form is on screen."""
    print("Sign in yourself, then open the first student's General Profile.")
    selector = "app-general-info-edit-new-ac button.btn-save >> visible=true"
    while context.pages:
        for tab in reversed(context.pages):
            try:
                if tab.locator(selector).count():
                    print("General Profile found; starting.")
                    return tab
            except PlaywrightError:
                continue
        try:
            context.pages[-1].wait_for_timeout(1000)
        except PlaywrightError:
            continue
    return None


def find_form_page(context):
    """Wait for the user, then return the tab that holds the student form."""
    while True:
        try:
            answer = input(
                "Open the student's General Profile form in the script's browser, "
                "then press Enter (or type q to stop): "
            ).strip().lower()
        except EOFError:
            return None
        if answer == "q" or not context.pages:
            return None

        # Lets Playwright register tabs opened while input() was blocking.
        context.pages[-1].wait_for_timeout(1000)
        for tab in reversed(context.pages):
            try:
                if tab.locator("app-edit-student-new-ac").count():
                    tab.bring_to_front()
                    return tab
            except PlaywrightError:
                continue

        print("No tab has the student form yet. Tabs the script can see:")
        for tab in context.pages:
            print(f"- {tab.url}")


def update_general_profile(page):
    print("doing step 1: general profile")
    try:
        phone = page.locator("#phoneNo").first
        if phone.count() and phone.is_visible():
            phone_value = phone.input_value().strip()
            if not phone_value or phone_value in {"9999999991", "9999999999"}:
                print("Phone number is blank or a placeholder; enter a real number manually if required.")

        return _save_section(page, "General profile")
    except (PlaywrightError, ValueError) as e:
        print("error in step 1:", e)
        return False


def update_enrolment_profile(page):
    print("doing step 2: enrolment profile")
    try:
        admission_number = next_admission_number()

        admission = page.locator("#admNo").first
        if admission.count() and admission.is_visible() and not admission.input_value().strip():
            admission.fill(str(admission_number))

        medium = page.locator("#medium").first
        if medium.count() and medium.is_visible():
            medium.select_option("4")

        status = page.locator("#stuStatusPY").first
        if status.count() and status.is_visible():
            status.select_option("1")

        exam_result = page.locator("#examResultPy").first
        if exam_result.count() and exam_result.is_visible():
            exam_result.select_option("1")

        language_group = page.locator("#languageGroup").first
        if language_group.count() and language_group.is_visible():
            selected_language_group = False
            for option in language_group.locator("option").all():
                if not option.is_enabled():
                    continue
                text = " ".join(option.inner_text().split()).lower()
                value = option.get_attribute("value")
                if value and "hindi" in text and "english" in text:
                    language_group.select_option(value)
                    selected_language_group = True
                    print(f"Selected language group: {option.inner_text().strip()}")
                    break
            if not selected_language_group:
                print("English/Hindi language group was not available; select it manually.")

        mandatory_subjects = page.locator(
            "ng-multiselect-dropdown[formcontrolname='manadatorySubject']"
        ).first
        if not mandatory_subjects.count() or not mandatory_subjects.is_visible():
            print("Mandatory/General Subjects dropdown was not available.")
            return False

        subject_dropdown = mandatory_subjects.locator(".dropdown-btn").first
        subject_dropdown.click()
        mathematics = mandatory_subjects.locator(
            "input[type='checkbox'][aria-label='MATHEMATICS']"
        ).first
        mathematics.wait_for(state="visible", timeout=5000)
        if not mathematics.is_checked():
            mathematics.check()
        if not mathematics.is_checked():
            print("Could not select MATHEMATICS; check the subject dropdown manually.")
            return False

        current_class = helper.detect_student_class(page)
        previous_class = None
        if current_class is not None:
            previous_class = -1 if current_class == 1 else current_class - 1

        class_previous_year = page.locator("#classPY").first
        if previous_class is not None and class_previous_year.count() and class_previous_year.is_visible():
            class_previous_year.select_option(str(previous_class))
        elif previous_class is None:
            print("Could not detect the student's current class; select the previous class manually.")

        print(f"Enrolment values set: admission={admission_number}, medium=4-Hindi, "
              f"status=1, previous class={previous_class if previous_class is not None else 'manual'}")
        return _save_section(page, "Enrolment profile")

        # enter marks
        marks = helper.get_random_val(60, 95)
        marks_xpath = "//input[@formcontrolname='examMarksPy']"
        helper.wait_and_type(page, marks_xpath, marks)

        # enter days
        days = helper.get_random_val(200, 220)
        days_xpath = "//input[@formcontrolname='attendancePy']"
        helper.wait_and_type(page, days_xpath, days)


    except (PlaywrightError, ValueError) as e:
        print("error in step 2:", e)
        return False


def fill_from_csv(page, height, weight, row):
    for box, column in ((height, "height_cm"), (weight, "weight_kg")):
        value = (row.get(column) or "").strip()
        if value and not box.input_value().strip():
            box.fill(value)

def check_measurements(page) -> bool:
    """Ask for any missing height/weight, fill it, and check it against the class."""
    # class: (low_h, high_h, low_w, high_w); replace with your real figures
    class_data = {
        1: (102, 110, 13, 18),    2: (111, 120, 19, 22),
        3: (121, 126, 23, 26),    4: (127, 132, 27, 30),
        5: (133, 138, 31, 34),    6: (139, 144, 35, 39),
        7: (145, 150, 40, 44),    8: (151, 155, 45, 48),
        9: (156, 160, 49, 52),   10: (161, 164, 53, 55),
        11: (165, 168, 56, 58),  12: (169, 172, 59, 61),
    }

    height = page.locator("#height >> visible=true").first
    weight = page.locator("#weight >> visible=true").first
    height.wait_for(timeout=15000)
    weight.wait_for(timeout=15000)

    limits = class_data.get(helper.detect_student_class(page))
    low_h, high_h, low_w, high_w = limits or (None,) * 4
    fields = (
        ("height (cm)", height, low_h, high_h),
        ("weight (kg)", weight, low_w, high_w),
    )

    for name, box, low, high in fields:
        initial_value = box.input_value().strip()
        value = initial_value

        while True:
            if not (value.isdecimal() and int(value) > 0):
                value = input(f"Measured {name} (whole number, q to stop): ").strip()
                if value.lower() == "q":
                    return False
                continue

            num = int(value)
            if low is not None and low <= num <= high:
                break

            expected = f"expected {low}-{high}" if low is not None else "class not detected"
            answer = input(
                f"{name} = {num} ({expected}). Type 'actual' to keep it, "
                "a new whole number, or q to stop: "
            ).strip()
            if answer.lower() == "actual":
                break
            if answer.lower() == "q":
                return False
            value = answer

        normalized = str(int(value))
        if normalized != initial_value:
            box.fill(normalized)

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
        if not check_measurements(page):
            return False

        facility_options = (
            ("facProvY", "Facilities provided: Yes"),
            ("textbook", "Free Text Book"),
            ("uniforms", "Free Uniforms"),
            ("olympdsNlcN", "Competitions/Olympiads: No"),
            ("nccN", "NCC: No"),
            ("nssN", "NSS: No"),
            ("scoutsN", "Scouts: No"),
        )
        for control_id, description in facility_options:
            if not _select_facility_option(page, control_id, description):
                return False

        dropdown_options = (
            ("schoolDistance", "2", "Distance from school"),
            ("parEducation", "5", "Parent education"),
        )
        for control_id, value, description in dropdown_options:
            dropdown = page.locator(f"#{control_id}").first
            if not dropdown.count() or not dropdown.is_visible() or not dropdown.is_enabled():
                print(f"Could not find an enabled {description} dropdown in the Facility profile.")
                return False
            dropdown.select_option(value)
            if dropdown.input_value() != value:
                print(f"Could not select value {value} for {description}.")
                return False

        return _save_section(page, "Facility profile")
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

        save_selectors = [
            "app-preview-new-ac button.btn-save[type='submit']",
            "xpath=/html/body/app-root/app-admin-dashboard/div[2]/div[2]/main/div/div/div/app-edit-student-new-ac/div[8]/div/app-preview-new-ac/form/div/div[3]/div[3]/div/div/button[2]",
        ]
        if not _click_with_runtime_xpath(page, save_selectors, "Preview Save"):
            return False

        result = _click_popup_action(page, "Okay")
        if result == "error":
            print("The site reported an error; this student is not counted as completed.")
            return False
        if result == "none":
            print("The save confirmation was not shown; verify the student status manually.")
            return False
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

                if not update_general_profile(page):
                    stopped_at = f"student {completed_count+1}, General profile"
                    break
                if not update_enrolment_profile(page):
                    stopped_at = f"student {completed_count+1}, Enrolment profile"
                    break
                if not update_facility_profile(page):
                    stopped_at = f"student {completed_count+1}, Facility profile"
                    break
                if not complete_preview(page):
                    stopped_at = f"student {completed_count+1}, Preview"
                    break

                completed_count += 1
                next_student_selectors = [
                    ".swal2-popup button:has-text('Next Student')",
                    "button:has-text('Next Student')",
                    "xpath=//button[normalize-space(.)='Next Student']",
                ]
                if helper.click_first_available(page, next_student_selectors, "Next Student", required=False):
                    stopped_at = f"student {completed_count+1}, General profile"
                    page = find_form_page(context)
                    if page is None:
                        break
                else:
                    print("No Next Student control was found; stopping after the completed student.")
                    break

            print(f"Successfully completed {completed_count} students.")
            if stopped_at and completed_count == 0:
                print(f"Stopped at {stopped_at}; no student was reported as completed.")
            input("all done! press enter to close the browser...")
        finally:
            browser.close()

if __name__ == "__main__":
    start()