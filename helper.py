import json
import math
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError

PROJECT_DIR = Path(__file__).resolve().parent
PAGE_DATA_PATH = PROJECT_DIR / "page_data.json"


@dataclass(frozen=True)
class DropdownResolution:
    changed: bool = False
    unresolved: tuple = ()

    @property
    def ok(self):
        return not self.unresolved


_ROMAN_CLASSES = {
    "I": 1,
    "II": 2,
    "III": 3,
    "IV": 4,
    "V": 5,
    "VI": 6,
    "VII": 7,
    "VIII": 8,
    "IX": 9,
    "X": 10,
    "XI": 11,
    "XII": 12,
}
_CLASS_PATTERN = re.compile(
    r"\b(?:class|grade)\s*(?:[-:]\s*)?(I{1,3}|IV|V|VI{0,3}|IX|XII|XI|X|[1-9]|10|11|12)\b",
    re.IGNORECASE,
)
CLASS_MEASUREMENT_RANGES = {
    1: {"height_cm": {"min": 85, "max": 126}, "weight_kg": {"min": 11, "max": 30}},
    2: {"height_cm": {"min": 84, "max": 133}, "weight_kg": {"min": 12, "max": 34}},
    3: {"height_cm": {"min": 88, "max": 140}, "weight_kg": {"min": 14, "max": 40}},
    4: {"height_cm": {"min": 89, "max": 146}, "weight_kg": {"min": 15, "max": 46}},
    5: {"height_cm": {"min": 94, "max": 152}, "weight_kg": {"min": 17, "max": 52}},
    6: {"height_cm": {"min": 105, "max": 158}, "weight_kg": {"min": 19, "max": 59}},
    7: {"height_cm": {"min": 114, "max": 164}, "weight_kg": {"min": 20, "max": 67}},
    8: {"height_cm": {"min": 138, "max": 170}, "weight_kg": {"min": 27, "max": 73}},
    9: {"height_cm": {"min": 141, "max": 176}, "weight_kg": {"min": 30, "max": 79}},
    10: {"height_cm": {"min": 143, "max": 180}, "weight_kg": {"min": 33, "max": 84}},
    11: {"height_cm": {"min": 144, "max": 183}, "weight_kg": {"min": 34, "max": 86}},
    12: {"height_cm": {"min": 145, "max": 185}, "weight_kg": {"min": 36, "max": 88}},
}


def wait_and_click(page, xpath):
    page.wait_for_selector(f"xpath={xpath}")
    page.click(f"xpath={xpath}")
    time.sleep(0.5)


def wait_and_type(page, xpath, text):
    page.wait_for_selector(f"xpath={xpath}")
    page.fill(f"xpath={xpath}", "")
    page.type(f"xpath={xpath}", str(text))
    time.sleep(0.3)


def click_first_available(page, selectors, description, required=True):
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() and locator.is_visible() and locator.is_enabled():
                locator.click()
                return True
        except PlaywrightError:
            continue

    status = "Required" if required else "Optional"
    print(f"{status} {description} control was not available.")
    return False


def fill_first_available(page, selectors, text, description, required=True):
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() and locator.is_visible() and locator.is_enabled():
                locator.fill(str(text))
                return True
        except PlaywrightError:
            continue

    status = "Required" if required else "Optional"
    print(f"{status} {description} field was not available.")
    return False


def select_option(page, selector, value):
    page.wait_for_selector(selector)
    page.select_option(selector, value)
    time.sleep(0.2)


def _required_dropdown_state(locator):
    return locator.evaluate(
        """element => {
          const ancestors = [];
          for (let current = element; current; current = current.parentElement) {
            ancestors.push(current);
          }
          const labels = [];
          if (element.id) {
            labels.push(...Array.from(document.querySelectorAll(
              `label[for="${CSS.escape(element.id)}"]`
            )).map(label => label.innerText));
          }
          if (element.labels) {
            labels.push(...Array.from(element.labels).map(label => label.innerText));
          }
          const field = element.closest(
            "mat-form-field, .mat-mdc-form-field, .form-group, .form-field, .field"
          );
          const text = field ? field.innerText : "";
          const fieldAncestors = ancestors.slice(0, 4);
          const invalidClass = fieldAncestors.some(node =>
            /(?:^|\\s)(?:ng-invalid|mat-form-field-invalid|mdc-text-field--invalid)(?:\\s|$)/.test(node.className || "")
          );
          const hasError = Boolean(field && field.querySelector(
              ".mat-mdc-form-field-error, .mat-error, .invalid-feedback, [role='alert']"
          ));
          const redBorder = fieldAncestors.some(node => {
            const style = window.getComputedStyle(node);
            return [style.borderColor, style.borderBottomColor, style.color]
              .some(color => {
                const match = color.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/);
                if (!match) return false;
                const red = Number(match[1]);
                const green = Number(match[2]);
                const blue = Number(match[3]);
                return red > 150 && red > green * 1.35 && red > blue * 1.35;
              });
          });
          const required = element.required ||
            element.getAttribute("aria-required") === "true" ||
            fieldAncestors.some(node => /(?:^|\\s)required(?:\\s|$)/.test(node.className || ""));
          const invalid = element.getAttribute("aria-invalid") === "true" ||
            invalidClass || hasError || redBorder;
          const options = element.tagName.toLowerCase() === "select"
            ? Array.from(element.options).map(option => ({
                value: option.value,
                disabled: option.disabled
              }))
            : [];
          return {
            tag: element.tagName.toLowerCase(),
            required,
            invalid,
            label: [...labels, text, element.getAttribute("aria-label"),
              element.getAttribute("formcontrolname"), element.name, element.id]
              .filter(Boolean).join(" ").replace(/\\s+/g, " ").trim(),
            value: "value" in element ? String(element.value || "") : "",
            options
          };
        }"""
    )


def fill_required_dropdowns(page, value="1", pause_for_manual=False):
    changed = False
    unresolved = []
    manual_review = False
    control_selector = "select, [role='combobox'], mat-select"

    def inspect_controls(try_value):
        nonlocal changed
        unresolved_fields = []
        for frame in page.frames:
            controls = frame.locator(control_selector)
            for index in range(controls.count()):
                locator = controls.nth(index)
                try:
                    state = _required_dropdown_state(locator)
                except PlaywrightError:
                    continue
                if not state["required"] or not state["invalid"]:
                    continue

                label = state["label"] or f"required {state['tag']} #{index + 1}"
                if state["value"] == value:
                    continue
                if not try_value:
                    unresolved_fields.append(label)
                    continue

                if state["tag"] == "select":
                    matching_option = next(
                        (
                            option
                            for option in state["options"]
                            if option["value"] == value and not option["disabled"]
                        ),
                        None,
                    )
                    if matching_option is None:
                        unresolved_fields.append(label)
                        continue
                    try:
                        locator.select_option(value)
                        changed = True
                        print(
                            f"Selected required dropdown '{label}' with option value '1'."
                        )
                    except PlaywrightError:
                        unresolved_fields.append(label)
                    continue

                try:
                    locator.click()
                    options = frame.locator("mat-option, [role='option']")
                    selected = False
                    for option_index in range(options.count()):
                        option = options.nth(option_index)
                        option_value = option.get_attribute(
                            "value"
                        ) or option.get_attribute("data-value")
                        if (
                            option_value == value
                            and option.is_visible()
                            and option.is_enabled()
                        ):
                            option.click()
                            selected = True
                            changed = True
                            print(
                                f"Selected required dropdown '{label}' with option value '1'."
                            )
                            break
                    if not selected:
                        locator.press("Escape")
                        unresolved_fields.append(label)
                except PlaywrightError:
                    unresolved_fields.append(label)
        return unresolved_fields

    unresolved = inspect_controls(try_value=True)

    if unresolved and pause_for_manual:
        manual_review = True
        print(
            "These required dropdowns need manual review (no enabled option with value '1'):"
        )
        for label in unresolved:
            print(f"- {label}")
        input(
            "Choose an appropriate option in the browser, then press Enter to recheck..."
        )
        unresolved = inspect_controls(try_value=False)

    if unresolved:
        print("Required dropdowns remain unresolved; stopping this form step.")
        for label in unresolved:
            print(f"- {label}")

    return DropdownResolution(
        changed=changed or (manual_review and not unresolved),
        unresolved=tuple(unresolved),
    )


def scroll_down(page):
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    time.sleep(0.5)


def _class_number(value):
    value = str(value).strip().upper()
    if value.isdigit():
        number = int(value)
        return number if 1 <= number <= 12 else None
    return _ROMAN_CLASSES.get(value)


def _class_numbers_in_text(text):
    numbers = set()
    for match in _CLASS_PATTERN.finditer(text or ""):
        number = _class_number(match.group(1))
        if number is not None:
            numbers.add(number)
    return numbers


def _live_class_control_values(page):
    values = []
    for frame in page.frames:
        try:
            values.extend(
                frame.locator(
                    "input, select, textarea, [role='combobox']"
                ).evaluate_all(
                    """elements => elements.map(element => {
                  const parts = [
                    element.id, element.name, element.getAttribute("formcontrolname"),
                    element.getAttribute("aria-label"), element.getAttribute("placeholder")
                  ];
                  if (element.id) {
                    parts.push(...Array.from(document.querySelectorAll(
                      `label[for="${CSS.escape(element.id)}"]`
                    )).map(label => label.innerText));
                  }
                  if (element.labels) {
                    parts.push(...Array.from(element.labels).map(label => label.innerText));
                  }
                  const field = element.closest(
                    "mat-form-field, .mat-mdc-form-field, .form-group, .form-field, .field"
                  );
                  if (field) parts.push(field.innerText);
                  return {
                    label: parts.filter(Boolean).join(" ").replace(/\\s+/g, " ").trim(),
                    value: "value" in element ? String(element.value || "") : ""
                  };
                })"""
                )
            )
        except PlaywrightError:
            continue
    return values


def _saved_class_field_xpaths(page_data_path):
    try:
        data = json.loads(Path(page_data_path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError) as error:
        print(f"Could not read saved page scan metadata: {error}")
        return []

    if not isinstance(data, dict) or not isinstance(data.get("elements"), list):
        print("Saved page scan metadata has an unsupported structure.")
        return []

    hints = []
    for element in data["elements"]:
        if not isinstance(element, dict):
            continue
        attributes = element.get("attributes") or {}
        if not isinstance(attributes, dict):
            continue
        label = " ".join(
            str(value)
            for value in (
                element.get("text", ""),
                element.get("ariaLabel", ""),
                element.get("placeholder", ""),
                attributes.get("name", ""),
                attributes.get("id", ""),
                attributes.get("formcontrolname", ""),
            )
        )
        xpath = element.get("xpath")
        if (
            isinstance(xpath, str)
            and xpath
            and re.search(r"\b(class|grade)\b", label, re.IGNORECASE)
        ):
            hints.append(xpath)
    return list(dict.fromkeys(hints))


def detect_student_class(page, page_data_path=PAGE_DATA_PATH):
    class_pill_selector = (
        "xpath=//span[contains(concat(' ', normalize-space(@class), ' '), "
        "' pill-link ')][contains(normalize-space(.), 'Class:')]/b"
    )
    for frame in page.frames:
        try:
            class_pills = frame.locator(class_pill_selector)
            for index in range(class_pills.count()):
                class_text = class_pills.nth(index).inner_text().strip()
                numbers = _class_numbers_in_text(f"Class {class_text}")
                if len(numbers) == 1:
                    return numbers.pop()
        except PlaywrightError:
            continue

    live_numbers = _class_numbers_in_text(page.locator("body").inner_text())

    for control in _live_class_control_values(page):
        if re.search(r"\b(class|grade)\b", control["label"], re.IGNORECASE):
            live_numbers.update(
                _class_numbers_in_text(
                    f"class {control['value']}" if control["value"] else ""
                )
            )

    if len(live_numbers) == 1:
        return live_numbers.pop()
    if live_numbers:
        print(
            "More than one class was visible; class-specific range validation was skipped."
        )
        return None

    for xpath in _saved_class_field_xpaths(page_data_path):
        for frame in page.frames:
            try:
                locator = frame.locator(f"xpath={xpath}").first
                if not locator.count() or not locator.is_visible():
                    continue
                state = locator.evaluate(
                    """element => {
                      const parts = [
                        element.id, element.name, element.getAttribute("formcontrolname"),
                        element.getAttribute("aria-label"), element.getAttribute("placeholder")
                      ];
                      if (element.id) {
                        parts.push(...Array.from(document.querySelectorAll(
                          `label[for="${CSS.escape(element.id)}"]`
                        )).map(label => label.innerText));
                      }
                      if (element.labels) {
                        parts.push(...Array.from(element.labels).map(label => label.innerText));
                      }
                      const field = element.closest(
                        "mat-form-field, .mat-mdc-form-field, .form-group, .form-field, .field"
                      );
                      if (field) parts.push(field.innerText);
                      return {
                      tag: element.tagName.toLowerCase(),
                      value: "value" in element ? String(element.value || "") : "",
                      text: (element.innerText || element.textContent || "").trim(),
                      label: parts.filter(Boolean).join(" ").replace(/\\s+/g, " ").trim()
                    };
                    }"""
                )
                if not re.search(r"\b(class|grade)\b", state["label"], re.IGNORECASE):
                    continue
                value = state["value"] or state["text"]
                numbers = _class_numbers_in_text(f"class {value}")
                if len(numbers) == 1:
                    return numbers.pop()
            except PlaywrightError:
                continue

    print(
        "Could not detect one student class from the live page; range validation was skipped."
    )
    return None


def validate_measurement(class_number, field, value):
    if class_number not in CLASS_MEASUREMENT_RANGES:
        return f"Class {class_number} has no configured measurement range."

    bounds = CLASS_MEASUREMENT_RANGES[class_number].get(field)
    if not bounds or bounds["min"] is None or bounds["max"] is None:
        return f"Class {class_number} {field} range is not configured."

    try:
        measurement = float(value)
        minimum = float(bounds["min"])
        maximum = float(bounds["max"])
    except (TypeError, ValueError):
        return f"{field} must be a number."

    if not all(math.isfinite(number) for number in (measurement, minimum, maximum)):
        return f"{field} range and value must be finite numbers."
    if minimum > maximum:
        return f"Class {class_number} {field} range has minimum greater than maximum."
    if not minimum <= measurement <= maximum:
        unit = "cm" if field == "height_cm" else "kg"
        return f"{field} {measurement:g}{unit} is outside class {class_number} range ({minimum:g}-{maximum:g}{unit})."
    return None


def generate_demo_measurements(class_number, rng=None):
    """Generate randomized, class-bounded values for non-production demo use."""
    if class_number not in CLASS_MEASUREMENT_RANGES:
        raise ValueError(f"Class {class_number} has no configured measurement range.")

    random_source = random if rng is None else rng
    bounds = CLASS_MEASUREMENT_RANGES[class_number]
    return {
        field: random_source.randint(
            int(bounds[field]["min"]), int(bounds[field]["max"])
        )
        for field in ("height_cm", "weight_kg")
    }


def validate_page_measurements(page, class_number):
    if class_number is None:
        return []

    measurements = {}
    for frame in page.frames:
        try:
            controls = frame.locator(
                "input, select, textarea, [role='spinbutton']"
            ).evaluate_all(
                """elements => elements.map(element => {
                  const parts = [
                    element.id, element.name, element.getAttribute("formcontrolname"),
                    element.getAttribute("aria-label"), element.getAttribute("placeholder")
                  ];
                  if (element.id) {
                    parts.push(...Array.from(document.querySelectorAll(
                      `label[for="${CSS.escape(element.id)}"]`
                    )).map(label => label.innerText));
                  }
                  if (element.labels) {
                    parts.push(...Array.from(element.labels).map(label => label.innerText));
                  }
                  const field = element.closest(
                    "mat-form-field, .mat-mdc-form-field, .form-group, .form-field, .field"
                  );
                  if (field) parts.push(field.innerText);
                  return {
                    label: parts.filter(Boolean).join(" ").replace(/\\s+/g, " ").trim(),
                    value: "value" in element ? String(element.value || "").trim() : ""
                  };
                })"""
            )
        except PlaywrightError:
            continue

        for control in controls:
            label = control["label"].lower()
            if "height" in label:
                measurements["height_cm"] = control["value"]
            elif "weight" in label:
                measurements["weight_kg"] = control["value"]

    issues = []
    for field in ("height_cm", "weight_kg"):
        if field not in measurements:
            continue
        bounds = CLASS_MEASUREMENT_RANGES[class_number].get(field)
        if not bounds or bounds["min"] is None or bounds["max"] is None:
            print(
                f"Class {class_number} {field} range is not configured; validation was skipped."
            )
            continue
        if not measurements[field]:
            issues.append(f"{field} is blank; enter the student's actual measurement.")
        else:
            value = measurements[field]
            issue = validate_measurement(class_number, field, value)
            if issue:
                issues.append(issue)
    for issue in issues:
        print(f"Measurement review: {issue}")
    return issues


def get_preview_grid(page, timeout=10000):
    """Locate and wait for the visible final profile review grid (.gkgrid2)."""
    selectors = [
        "app-preview-new-ac #print-section .gkgrid2 >> visible=true",
        "app-preview-new-ac div.hideForPdf .gkgrid2 >> visible=true",
        "#print-section .gkgrid2 >> visible=true",
    ]
    for selector in selectors:
        locator = page.locator(selector).first
        try:
            locator.wait_for(state="visible", timeout=timeout)
            return locator
        except Exception:
            continue
    return None
