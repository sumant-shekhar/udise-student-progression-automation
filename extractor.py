import csv
import json
from pathlib import Path
from playwright.sync_api import Error as PlaywrightError

import helper

BASE_DIR = Path(__file__).resolve().parent
EXPORT_JSON_FILE = BASE_DIR / "students_preview.json"
EXPORT_CSV_FILE = BASE_DIR / "students_preview.csv"


def extract_preview_data(page):
    """Extract all label/value pairs from the final profile review cards."""
    grid = helper.get_preview_grid(page, timeout=10000)
    if grid is None:
        print("Preview review grid (.gkgrid2) was not visible; skipping extraction.")
        return None

    sections = grid.evaluate(
        """(root) => {
            const clean = (s) => (s || "").replace(/\\s+/g, " ").trim();
            const result = {};

            for (const card of root.querySelectorAll(".gkcard")) {
                const header = clean(card.querySelector(".gkheader")?.innerText) || "Section";
                const fields = {};

                for (const th of card.querySelectorAll("table th")) {
                    const valEl = th.querySelector("span.value");
                    if (!valEl) continue;

                    const value = clean(valEl.innerText);
                    const clone = th.cloneNode(true);
                    clone.querySelector("span.value")?.remove();
                    const label = clean(clone.innerText);

                    if (label) {
                        fields[label] = value;
                    }
                }
                result[header] = fields;
            }
            return result;
        }"""
    )

    flat_record = {}
    for section_fields in sections.values():
        flat_record.update(section_fields)

    return {"sections": sections, "flat": flat_record}


def save_student_record(record, json_path=EXPORT_JSON_FILE, csv_path=EXPORT_CSV_FILE):
    """Save extracted student review data to JSON and CSV (deduplicated by PEN if present)."""
    if not record or not record.get("flat"):
        return False

    flat = record["flat"]
    sections = record["sections"]
    pen_key = "Permanent Education Number"
    student_pen = flat.get(pen_key, "").strip()

    # 1. Update JSON file
    existing_json = []
    if json_path.exists():
        try:
            existing_json = json.loads(json_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing_json = []

    if student_pen:
        existing_json = [
            item
            for item in existing_json
            if item.get("General Information of Student", {}).get(pen_key, "").strip() != student_pen
        ]
    existing_json.append(sections)
    json_path.write_text(
        json.dumps(existing_json, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # 2. Update CSV file (dynamically expands columns if new fields appear)
    existing_rows = []
    fieldnames = list(flat.keys())

    if csv_path.exists():
        with csv_path.open("r", newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames:
                fieldnames = list(reader.fieldnames)
                for key in flat:
                    if key not in fieldnames:
                        fieldnames.append(key)
            for row in reader:
                if student_pen and row.get(pen_key, "").strip() == student_pen:
                    continue
                existing_rows.append(row)

    existing_rows.append(flat)
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(existing_rows)

    return True


def extract_and_save(page):
    """Convenience entry point to extract from the preview page and persist to disk."""
    try:
        record = extract_preview_data(page)
        if record and save_student_record(record):
            name = record["flat"].get(
                "Student's Name (as Per School record/School Admission Register)",
                "Unknown",
            )
            print(f"Extracted & saved {len(record['flat'])} fields for {name}.")
            return True
    except PlaywrightError as error:
        print(f"Preview extraction failed: {error}")
    return False