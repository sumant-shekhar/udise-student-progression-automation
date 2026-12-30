import random
import time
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
NEXT_STUDENT_SELECTORS = [
    ".swal2-popup button.swal2-cancel.swal2-styled:text-is('Next Student')",
    ".swal2-popup button.swal2-cancel:has-text('Next Student')",
    ".swal2-popup button:has-text('Next Student')",
    "button:has-text('Next Student')",
    "xpath=//button[normalize-space(.)='Next Student']",
]
RUNTIME_SELECTORS = {}
ADMISSION_COUNTER_FILE = Path(__file__).resolve().parent / "admission_counter.txt"


def next_admission_number():
    """Read and advance the sequential admission counter."""
    try:
        current = int(ADMISSION_COUNTER_FILE.read_text(encoding="utf-8").strip())
    except FileNotFoundError:
        current = 0
    # A damaged file raises ValueError instead of silently restarting at 1
    ADMISSION_COUNTER_FILE.write_text(str(current + 1), encoding="utf-8")
    return current + 1


def login(page):
    print("logging in...")
    page.goto("https://auth.udiseplus.gov.in/login")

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


def _close_popup(page, description, timeout=5000, advance=True):
    """Wait for a popup and close it. Returns "advanced", "closed", "none" or "error"."""
    button = page.locator("button.swal2-confirm >> visible=true").first
    try:
        button.wait_for(state="visible", timeout=timeout)
    except PlaywrightTimeoutError:
        return "none"

    popup = page.locator(".swal2-popup").first
    print(f"{description} popup: {' '.join(popup.inner_text().split())}")
    if page.locator(".swal2-popup .swal2-error >> visible=true").count():
        return "error"

    next_button = page.locator(".swal2-popup button.swal2-cancel:text-is('Next')")
    if advance and next_button.count() and next_button.first.is_visible():
        next_button.first.click()
        page.wait_for_timeout(1500)
        return "advanced"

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


def _click_next_student(page, timeout=15000, click_attempts=3):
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
            button.scroll_into_view_if_needed(timeout=2000)
            button.click(timeout=5000)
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
        result = _close_popup(page, section_name, advance=advance)
        if result == "advanced":
            return True
        if result == "error":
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


def _find_form_tab(context):
    """Return a tab showing the General Profile form, or None if not found yet."""
    selector = "app-general-info-edit-new-ac button.btn-save >> visible=true"
    for tab in reversed(context.pages):
        try:
            if tab.locator(selector).count():
                tab.bring_to_front()
                return tab
        except PlaywrightError:
            continue
    return None


def wait_for_next_form(context, timeout_seconds=30):
    """Automatically wait for the next student's General Profile form; prompt if timed out."""
    while context.pages:
        attempts = 0
        while context.pages and attempts < timeout_seconds:
            tab = _find_form_tab(context)
            if tab is not None:
                return tab
            try:
                context.pages[-1].wait_for_timeout(1000)
            except PlaywrightError:
                continue
            attempts += 1

        if not context.pages:
            return None

        print("Next student's General Profile form did not appear within the wait window.")
        for tab in context.pages:
            print(f"- {tab.url}")
        try:
            answer = input(
                "Fix or open the next student's form in the browser, "
                "then press Enter to retry (or type q to stop): "
            ).strip().lower()
        except EOFError:
            return None
        if answer == "q":
            return None

    return None


def _run_step_with_retry(step_name, step_fn, page):
    """Run a step function; if something goes wrong, prompt to fix and press Enter to retry."""
    while True:
        ok = step_fn(page)
        if ok:
            return True
        print(f"Issue encountered during '{step_name}'.")
        try:
            answer = input(
                "Fix it in the browser if needed, then press Enter to retry this step "
                "(or type q to stop): "
            ).strip().lower()
        except EOFError:
            return False
        if answer == "q":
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
        if address.count() and address.is_visible() and not address.input_value().strip():
            address.fill("BHIKHANPUR KOTHI MUZAFFARPUR")

        # 2. Pincode (if empty -> "842004")
        pincode = page.locator("#pincodeField").first
        if pincode.count() and pincode.is_visible() and not pincode.input_value().strip():
            pincode.fill("842004")

        # 3. Mother tongue ng-select dropdown (if blank/placeholder -> pick "42-HINDI - Hindi")
        mother_tongue_select = page.locator("#motherTongue").first
        if mother_tongue_select.count() and mother_tongue_select.is_visible():
            has_selected_value = mother_tongue_select.locator(".ng-value-label").count() > 0
            if not has_selected_value:
                mt_input = mother_tongue_select.locator(".ng-input input").first
                mt_input.click()
                mt_input.fill("42")
                mt_option = (
                    mother_tongue_select.locator(".ng-dropdown-panel .ng-option")
                    .filter(has_text="42-HINDI - Hindi")
                    .first
                )
                mt_option.wait_for(state="visible", timeout=5000)
                mt_option.click()

        # 4. Category dropdown -> if not selected, select "4 - OBC"
        category = page.locator("#category").first
        if category.count() and category.is_visible() and _is_unselected(category):
            selected_cat = False
            for option in category.locator("option").all():
                if not option.is_enabled():
                    continue
                text = " ".join(option.inner_text().split()).lower()
                val = option.get_attribute("value")
                if val and "obc" in text:
                    category.select_option(val)
                    selected_cat = True
                    break
            if not selected_cat:
                category.select_option(index=4)

        # 5. Minority group dropdown -> if not selected, select "7-NA"
        minority = page.locator("#minorityGroup").first
        if minority.count() and minority.is_visible() and _is_unselected(minority):
            selected_min = False
            for option in minority.locator("option").all():
                if not option.is_enabled():
                    continue
                text = " ".join(option.inner_text().split()).lower()
                val = option.get_attribute("value")
                if val and ("7-na" in text or "na" == text or "not applicable" in text):
                    minority.select_option(val)
                    selected_min = True
                    break
            if not selected_min:
                minority.select_option(index=7)

        # 6. Radios (only if neither Yes nor No is already selected)
        radio_targets = (
            ("natInd", "natIndY"),
            ("isBPL", "isBPLN"),
            ("ews", "ewsN"),
            ("oosc", "ooscN"),
        )
        for base_name, target_id in radio_targets:
            if _radio_group_unset(page, base_name):
                label = page.locator(f"label[for='{target_id}']").first
                if label.count() and label.is_visible():
                    label.click()

        # 7. Blood group -> if not selected, select "9" ("Under Investigation - Result will be updated soon")
        blood_group = page.locator("#bloodGroup").first
        if blood_group.count() and blood_group.is_visible() and _is_unselected(blood_group):
            blood_group.select_option("9")

        return _save_section(page, "General profile")
    except (PlaywrightError, ValueError) as e:
        print("error in step 1:", e)
        return False


def update_enrolment_profile(page):
    print("doing step 2: enrolment profile")
    try:
        current_class = helper.detect_student_class(page)

        admission_number = "unchanged"
        admission = page.locator("#admNo").first
        if admission.count() and admission.is_visible() and not admission.input_value().strip():
            admission_number = next_admission_number()
            admission.fill(str(admission_number))

        medium = page.locator("#medium").first
        if medium.count() and medium.is_visible() and medium.is_enabled():
            if medium.input_value().strip() != "4":
                medium.select_option(value="4")
            if medium.input_value().strip() != "4":
                print("Could not select 4-Hindi for Medium of Instruction.")
                return False

        status = page.locator("#stuStatusPY").first
        if status.count() and status.is_visible() and _is_unselected(status):
            status.select_option("1")

        exam_result = page.locator("#examResultPy").first
        if exam_result.count() and exam_result.is_visible() and _is_unselected(exam_result):
            exam_result.select_option("1")

        language_group = page.locator("#languageGroup").first
        if language_group.count() and language_group.is_visible() and _is_unselected(language_group):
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

        # Mandatory/General Subjects -> select every available option.
        component = "ng-multiselect-dropdown[formcontrolname='manadatorySubject']"
        subject_dropdown = page.locator(f"{component} .dropdown-btn:visible").first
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
            checkbox = item.locator("input[type='checkbox']")
            subject_name = " ".join(item.locator("div").inner_text().split())
            if not checkbox.is_checked():
                item.locator("div").click()
                page.wait_for_timeout(300)
            if not checkbox.is_checked():
                print(f"Could not select {subject_name}; check the subject dropdown manually.")
                return False
            selected_subject_names.append(subject_name)

        print(f"Selected mandatory subjects: {', '.join(selected_subject_names)}")

        if subject_list.is_visible():
            subject_dropdown.click()

        # Co-Curricular Subjects -> only pick 1 random option if none are selected yet
        co_component = "ng-multiselect-dropdown[formcontrolname='coCurricularSubject']"
        co_dropdown = page.locator(f"{co_component} .dropdown-btn >> visible=true").first
        if co_dropdown.count():
            co_subjects = page.locator(co_component).filter(
                has=page.locator(".dropdown-btn >> visible=true")
            ).first
            co_dropdown.click()
            co_items = co_subjects.locator("ul.item2 li.multiselect-item-checkbox")
            co_items.first.wait_for(state="visible", timeout=5000)

            all_co_items = co_items.all()
            if not all_co_items:
                print("No options found in Co-Curricular Subjects dropdown.")
                return False

            already_checked = [
                li for li in all_co_items if li.locator("input[type='checkbox']").is_checked()
            ]
            if not already_checked:
                chosen_item = random.choice(all_co_items)
                chosen_name = chosen_item.locator("div").inner_text().strip()
                chosen_item.locator("div").click()
                page.wait_for_timeout(500)
                if not chosen_item.locator("input[type='checkbox']").is_checked():
                    print(f"Could not select {chosen_name}; check the Co-Curricular dropdown manually.")
                    return False
                print(f"Selected random co-curricular subject: {chosen_name}")

            co_dropdown.click()  # close the list so it does not cover other fields

        previous_class = None
        if current_class is not None:
            previous_class = -1 if current_class == 1 else current_class - 1

        class_previous_year = page.locator("#classPY").first
        if (
            previous_class is not None
            and class_previous_year.count()
            and class_previous_year.is_visible()
            and _is_unselected(class_previous_year)
        ):
            class_previous_year.select_option(str(previous_class))
        elif previous_class is None:
            print("Could not detect the student's current class; select the previous class manually.")

        print(
            f"Enrolment values checked: class={current_class}, admission={admission_number}, "
            f"previous class={previous_class if previous_class is not None else 'manual'}"
        )
        for name, low, high in (("examMarksPy", 60, 95), ("attendancePy", 200, 220)):
            box = page.locator(f"input[formcontrolname='{name}']").first
            if box.count() and box.is_visible() and not box.input_value().strip():
                box.fill(str(random.randint(low, high)))

        return _save_section(page, "Enrolment profile")
    except (PlaywrightError, ValueError) as e:
        print("error in step 2:", e)
        return False


def fill_random_measurements(page) -> bool:
    """Fill random height and weight from the student's class range only if blank."""
    height = page.locator("#height >> visible=true").first
    weight = page.locator("#weight >> visible=true").first
    height.wait_for(timeout=15000)
    weight.wait_for(timeout=15000)

    height_blank = not height.input_value().strip()
    weight_blank = not weight.input_value().strip()
    if not height_blank and not weight_blank:
        return True

    ranges = helper.CLASS_MEASUREMENT_RANGES
    student_class = helper.detect_student_class(page)
    if student_class not in ranges:
        answer = input("Class not detected. Enter class 1-12 (q to stop): ").strip()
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
            if not dropdown.count() or not dropdown.is_visible() or not dropdown.is_enabled():
                print(f"Could not find an enabled {description} dropdown in the Facility profile.")
                return False
            if _is_unselected(dropdown):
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

        # Extract and save final review page data to JSON & CSV before saving
        extractor.extract_and_save(page)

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
                next_result = _click_next_student(page)
                if next_result == "clicked":
                    stopped_at = f"student {completed_count+1}, General profile"
                    next_page = wait_for_next_form(context)
                    if next_page is None:
                        break
                    page = next_page
                else:
                    if next_result == "error":
                        print("\n--- Site reported an error after saving; stopping before next student. ---")
                    else:
                        print("\n--- Class finished! No 'Next Student' button found. ---")
                    answer = input(
                        "Switch to the next class in the browser and open its first student's "
                        "General Profile, then press Enter to continue (or type 'q' to finish): "
                    ).strip().lower()
                    if answer == "q":
                        break

                    stopped_at = f"student {completed_count+1}, General profile"
                    next_page = wait_for_first_form(context)
                    if next_page is None:
                        break
                    page = next_page

            print(f"Successfully completed {completed_count} students.")
            print(f"Last position: {stopped_at}")
            input("all done! press enter to close the browser...")
        finally:
            browser.close()


if __name__ == "__main__":
    start()