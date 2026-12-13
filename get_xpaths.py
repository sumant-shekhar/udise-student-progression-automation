import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright


DEFAULT_URL = "https://auth.udiseplus.gov.in/login"
PROJECT_DIR = Path(__file__).resolve().parent


EXTRACT_SCRIPT = """
() => {
  const now = new Date().toISOString();

  function clean(value, maxLength = 2000) {
    if (value === null || value === undefined) return "";
    return String(value).replace(/\\s+/g, " ").trim().slice(0, maxLength);
  }

  function visible(element) {
    const style = window.getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display !== "none" && style.visibility !== "hidden" &&
           rect.width > 0 && rect.height > 0;
  }

  function xpathLiteral(value) {
    if (!value.includes("'")) return `'${value}'`;
    if (!value.includes('"')) return `"${value}"`;
    return `'${value.replace(/'/g, " ")}'`;
  }

  function xpathFor(element) {
    if (element.id) {
      const escapedId = element.id.replace(/\\"/g, '\\"\\"');
      return `//*[@id="${escapedId}"]`;
    }
    if (element.name) {
      const escapedName = element.name.replace(/\\"/g, '\\"\\"');
      return `//*[@name="${escapedName}"]`;
    }

    const text = clean(element.innerText || "", 50);
    const tag = element.tagName.toLowerCase();
    if (text && (tag === "button" || tag === "a") && text.length < 50) {
      return `//${tag}[normalize-space(.)=${xpathLiteral(text)}]`;
    }

    const parts = [];
    let current = element;
    while (current && current.nodeType === Node.ELEMENT_NODE) {
      let part = current.tagName.toLowerCase();
      if (current.id) {
        parts.unshift(part + `[@id="${current.id.replace(/\\"/g, '\\"\\"')}"]`);
        break;
      }
      const parent = current.parentElement;
      if (parent) {
        const sameTag = Array.from(parent.children).filter(child => child.tagName === current.tagName);
        if (sameTag.length > 1) {
          part += `[${sameTag.indexOf(current) + 1}]`;
        }
      }
      parts.unshift(part);
      current = parent;
    }
    return "/" + parts.join("/");
  }

  const elements = [];
  const relevantTags = "a,button,input,select,textarea,label,form,table,tr,td,th,img,video,audio,iframe,svg,[role],[onclick],[contenteditable]";
  document.querySelectorAll(relevantTags).forEach((element, index) => {
    if (!visible(element)) return;
    const rect = element.getBoundingClientRect();
    const tag = element.tagName.toLowerCase();
    const attributes = {};
    for (const attr of element.attributes) {
      if (attr.name !== "value" || tag === "input") {
        attributes[attr.name] = clean(attr.value, 1000);
      }
    }

    let value = null;
    if (tag === "input" || tag === "textarea" || tag === "select") {
      value = element.value;
    }

    let options = [];
    if (tag === "select") {
      options = Array.from(element.options).map(option => ({
        text: clean(option.text),
        value: clean(option.value),
        selected: option.selected
      }));
    }

    elements.push({
      index,
      tag,
      xpath: xpathFor(element),
      text: clean(element.innerText || element.textContent || "", 2000),
      value: value === null ? null : clean(value, 2000),
      placeholder: clean(element.getAttribute("placeholder")),
      ariaLabel: clean(element.getAttribute("aria-label") || element.getAttribute("title")),
      role: clean(element.getAttribute("role")),
      type: clean(element.getAttribute("type")),
      href: clean(element.getAttribute("href"), 2000),
      src: clean(element.getAttribute("src") || element.getAttribute("data-src"), 2000),
      options,
      attributes,
      rect: {x: rect.x, y: rect.y, width: rect.width, height: rect.height}
    });
  });

  const tables = Array.from(document.querySelectorAll("table")).filter(visible).map((table, tableIndex) => {
    const rows = Array.from(table.querySelectorAll("tr")).map(row =>
      Array.from(row.querySelectorAll("th,td")).map(cell => clean(cell.innerText || cell.textContent))
    );
    return {
      index: tableIndex,
      xpath: xpathFor(table),
      caption: clean(table.caption ? table.caption.innerText : ""),
      rows
    };
  });

  const bodyText = clean(document.body ? document.body.innerText : "", 500000);
  const textNodes = Array.from(document.querySelectorAll("h1,h2,h3,h4,h5,h6,p,span,div,label,a,button,td,th,li,option"))
    .filter(visible)
    .map(element => clean(element.innerText || element.textContent))
    .filter(text => text.length > 0);

  return {
    capturedAt: now,
    title: clean(document.title),
    url: window.location.href,
    bodyText,
    textNodes: [...new Set(textNodes)],
    elements,
    tables,
    viewport: {width: window.innerWidth, height: window.innerHeight},
    documentSize: {
      width: document.documentElement.scrollWidth,
      height: document.documentElement.scrollHeight
    }
  };
}
"""


class PageDataCollector:
    def __init__(self, json_path: Path, text_path: Path):
        self.json_path = json_path
        self.text_path = text_path
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.pages = {}
        self.elements = {}
        self.tables = {}
        self.text_nodes = {}
        self.clicks = []

    def utc_now(self):
        return datetime.now(timezone.utc).isoformat()

    def save(self):
        output = {
            "startedAt": self.started_at,
            "updatedAt": self.utc_now(),
            "pages": list(self.pages.values()),
            "elements": list(self.elements.values()),
            "tables": list(self.tables.values()),
            "textNodes": sorted(self.text_nodes.values()),
            "clickedElements": self.clicks,
        }
        self.json_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")

        with self.text_path.open("w", encoding="utf-8") as output_file:
            for element in sorted(self.elements.values(), key=lambda item: (
                item["pageUrl"], item["frameUrl"], item["tag"], item["xpath"]
            )):
                label = element.get("text") or element.get("ariaLabel") or element.get("placeholder") or element["tag"]
                output_file.write(f"{label} - {element['xpath']}\n")

    def record_click(self, frame_url, page_url, xpath, label, tag):
        record = {
            "capturedAt": self.utc_now(),
            "pageUrl": page_url,
            "frameUrl": frame_url,
            "tag": tag,
            "xpath": xpath,
            "label": label,
        }
        if record not in self.clicks:
            self.clicks.append(record)

    def collect(self, page):
        for frame_index, frame in enumerate(page.frames):
            try:
                frame_url = frame.url or page.url
                data = frame.evaluate(EXTRACT_SCRIPT)
            except Exception:
                continue

            page_url = page.url
            page_key = f"{page_url}|{frame_url}|{data.get('title', '')}"
            snapshot = {
                "capturedAt": data["capturedAt"],
                "pageUrl": page_url,
                "frameUrl": frame_url,
                "title": data["title"],
                "bodyText": data["bodyText"],
                "viewport": data["viewport"],
                "documentSize": data["documentSize"],
                "frameIndex": frame_index,
            }
            self.pages[page_key] = snapshot

            for text in data["textNodes"]:
                key = f"{page_url}|{frame_url}|{text}"
                self.text_nodes[key] = text

            for element in data["elements"]:
                key = f"{page_url}|{frame_url}|{element['tag']}|{element['xpath']}"
                element_record = dict(element)
                element_record.update({
                    "pageUrl": page_url,
                    "frameUrl": frame_url,
                    "capturedAt": data["capturedAt"],
                    "frameIndex": frame_index,
                })
                self.elements[key] = element_record

            for table in data["tables"]:
                key = f"{page_url}|{frame_url}|{table['xpath']}"
                table_record = dict(table)
                table_record.update({
                    "pageUrl": page_url,
                    "frameUrl": frame_url,
                    "capturedAt": data["capturedAt"],
                })
                self.tables[key] = table_record

        self.save()


def scroll_entire_page(page):
    """Scroll page and each frame so lazy-loaded content is collected."""
    for frame in page.frames:
        try:
            frame.evaluate("""
                async () => {
                    const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
                    const isScrollable = document.documentElement.scrollHeight > window.innerHeight;
                    if (!isScrollable) {
                        await pause(300);
                        return;
                    }
                    const step = Math.max(400, Math.floor(window.innerHeight * 0.8));
                    for (let y = 0; y <= document.documentElement.scrollHeight; y += step) {
                        window.scrollTo(0, y);
                        await pause(350);
                    }
                    window.scrollTo(0, document.documentElement.scrollHeight);
                    await pause(500);
                    window.scrollTo(0, 0);
                }
            """)
        except Exception:
            pass


def run():
    parser = argparse.ArgumentParser(description="Collect page text, elements, tables, values, and XPaths")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--json-output", default=str(PROJECT_DIR / "page_data.json"))
    parser.add_argument("--text-output", default=str(PROJECT_DIR / "found_xpaths.txt"))
    parser.add_argument("--poll-seconds", type=float, default=1.5)
    args = parser.parse_args()

    json_path = Path(args.json_output).resolve()
    text_path = Path(args.text_output).resolve()
    collector = PageDataCollector(json_path, text_path)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        context = browser.new_context(ignore_https_errors=True)
        page = context.new_page()

        print("=" * 62)
        print("UDISE PAGE DATA COLLECTOR")
        print("- Automatically scans all visible and scrolled page content")
        print("- Records navigation/SPA page changes while browser stays open")
        print("- Saves text, tables, inputs, links, buttons, and XPaths")
        print(f"- JSON: {json_path}")
        print(f"- Text: {text_path}")
        print("=" * 62)

        page.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
        scroll_entire_page(page)
        collector.collect(page)

        last_signature = ""
        print("Scan running. Navigate manually. Press Enter in this terminal to finish.")

        import threading

        def polling_loop():
            nonlocal last_signature
            while True:
                try:
                    collector.collect(page)
                    signature = f"{page.url}|{page.title()}|{len(collector.elements)}|{len(collector.tables)}"
                    if signature != last_signature:
                        print(f"Captured {len(collector.elements)} elements from: {page.url}")
                        last_signature = signature
                except Exception:
                    pass
                time.sleep(args.poll_seconds)

        thread = threading.Thread(target=polling_loop, daemon=True)
        thread.start()

        try:
            input("\nPress Enter after all required pages are open to save and close...\n")
        finally:
            scroll_entire_page(page)
            collector.collect(page)
            browser.close()

        print(f"Saved {len(collector.elements)} elements and {len(collector.tables)} tables")
        print(f"JSON: {json_path}")


if __name__ == "__main__":
    run()
