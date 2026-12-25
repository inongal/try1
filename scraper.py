import os
import zipfile
import requests
import urllib3
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}
VIDEO_EXTS = (".mp4", ".mov", ".avi", ".webm")


def find_video_in_html(html_text, base_url):
    soup = BeautifulSoup(html_text, "html.parser")
    tags_to_search = [("source", "src"), ("video", "src"), ("a", "href")]

    for tag, attr in tags_to_search:
        for el in soup.find_all(tag):
            link = el.get(attr)
            if link and any(ext in link.lower() for ext in VIDEO_EXTS):
                return urljoin(base_url, link.strip())
    return None


def main():
    target_url = os.environ.get("TARGET_URL", "").strip()
    if not target_url:
        print("לא הוזנה כתובת.")
        return

    if not target_url.startswith(("http://", "https://")):
        target_url = "https://" + target_url

    video_page_urls = set()

    print("מתחיל סריקה...")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        context = browser.new_context(user_agent=HEADERS["User-Agent"], ignore_https_errors=True)
        page = context.new_page()

        try:
            page.goto(target_url, wait_until="domcontentloaded", timeout=35000)
            page.wait_for_timeout(3000)

            # חילוץ כל הקישורים ובדיקה אם הטקסט/הטייטל מכיל "וידאו" או "video" (ללא הדפסה ללוג)
            anchors = page.eval_on_selector_all(
                "a[href]",
                """els => els.map(e => ({
                    href: e.getAttribute('href') || '',
                    text: (e.innerText || '') + ' ' + (e.getAttribute('title') || '') + ' ' + (e.getAttribute('aria-label') || '')
                }))"""
            )

            for item in anchors:
                href = item["href"].strip()
                label = item["text"].lower()
                if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
                    continue
                if "וידאו" in label or "video" in label:
                    full_url = urljoin(target_url, href)
                    if full_url.startswith(("http://", "https://")):
                        video_page_urls.add(full_url)

            print(f"נמצאו {len(video_page_urls)} דפים מתאימים לעיבוד.")

            downloaded_files = []
            counter = 1

            for page_url in video_page_urls:
                video_src = None
                try:
                    page.goto(page_url, wait_until="domcontentloaded", timeout=25000)
                    page.wait_for_timeout(2000)
                    video_src = find_video_in_html(page.content(), page_url)
                except Exception:
                    continue

                if not video_src:
                    continue

                # שמירה בשם גנרי בלבד (לא השם המקורי)
                ext = next((e for e in VIDEO_EXTS if e in video_src.lower()), ".mp4")
                local_name = f"media_{counter:03d}{ext}"

                try:
                    with requests.get(video_src, headers=HEADERS, stream=True, timeout=60, verify=False) as r:
                        r.raise_for_status()
                        with open(local_name, "wb") as f:
                            for chunk in r.iter_content(chunk_size=8192):
                                if chunk:
                                    f.write(chunk)
                    downloaded_files.append(local_name)
                    print(f"קובץ #{counter} הורד בהצלחה.")
                    counter += 1
                except Exception:
                    if os.path.exists(local_name):
                        os.remove(local_name)
                    continue

        finally:
            browser.close()

    if not downloaded_files:
        print("לא נמצאו קבצי וידאו להורדה.")
        return

    zip_path = "temp_archive.zip"
    final_exe_path = "output_bundle.exe"

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in downloaded_files:
            zf.write(fname, arcname=fname)
            os.remove(fname)

    if os.path.exists(final_exe_path):
        os.remove(final_exe_path)
    os.rename(zip_path, final_exe_path)
    print(f"הסתיים בהצלחה. נארזו {len(downloaded_files)} קבצים.")


if __name__ == "__main__":
    main()
