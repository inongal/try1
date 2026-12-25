import os
import zipfile
import requests
import urllib3
from urllib.parse import urljoin, unquote
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}
VIDEO_EXTS = (".mp4", ".mov", ".avi", ".webm")
MAX_TOTAL_BYTES = 950 * 1024 * 1024  # מגבלת 950MB כדי להישאר מתחת ל-1GB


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
    files_to_pack = []
    total_bytes = 0

    print("מתחיל סריקה...")
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"]
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=HEADERS["User-Agent"],
            locale="he-IL",
            ignore_https_errors=True
        )
        page = context.new_page()

        try:
            page.goto(target_url, wait_until="domcontentloaded", timeout=35000)
            page.wait_for_timeout(4000)

            # צילום הדף הראשי
            main_shot = "screen_000.png"
            page.screenshot(path=main_shot, full_page=False)
            files_to_pack.append(main_shot)
            total_bytes += os.path.getsize(main_shot)
            print(f"כותרת הדף: {page.title()}")

            # חילוץ קישורים ובדיקה בטקסט, title, aria-label, img alt ובכתובת עצמה (ללא הדפסת כתובות)
            anchors = page.eval_on_selector_all(
                "a[href]",
                """els => els.map(e => ({
                    href: e.getAttribute('href') || '',
                    text: (e.innerText || '') + ' ' +
                          (e.getAttribute('title') || '') + ' ' +
                          (e.getAttribute('aria-label') || '') + ' ' +
                          Array.from(e.querySelectorAll('img')).map(i => i.getAttribute('alt') || '').join(' ')
                }))"""
            )

            print(f'סה"כ קישורים שנמצאו בדף לפני סינון: {len(anchors)}')

            for item in anchors:
                href = item["href"].strip()
                if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
                    continue
                full_url = urljoin(target_url, href)
                decoded_url = unquote(full_url).lower()
                label = item["text"].lower()

                if "וידאו" in label or "video" in label or "וידאו" in decoded_url or "video" in decoded_url:
                    if full_url.startswith(("http://", "https://")):
                        video_page_urls.add(full_url)

            print(f"נמצאו {len(video_page_urls)} דפים מתאימים לעיבוד.")

            video_counter = 1
            for idx, page_url in enumerate(video_page_urls, 1):
                if total_bytes >= MAX_TOTAL_BYTES:
                    print("הגעתי למגבלת הנפח (950MB). עוצר הורדות ואורז את הקבצים.")
                    break

                video_src = None
                try:
                    page.goto(page_url, wait_until="domcontentloaded", timeout=25000)
                    page.wait_for_timeout(2500)

                    # צילום כל דף שהסקריפט נכנס אליו
                    shot_name = f"screen_{idx:03d}.png"
                    page.screenshot(path=shot_name, full_page=False)
                    shot_size = os.path.getsize(shot_name)
                    if total_bytes + shot_size <= MAX_TOTAL_BYTES:
                        files_to_pack.append(shot_name)
                        total_bytes += shot_size
                    else:
                        os.remove(shot_name)
                        break

                    video_src = find_video_in_html(page.content(), page_url)
                except Exception:
                    continue

                if not video_src:
                    continue

                ext = next((e for e in VIDEO_EXTS if e in video_src.lower()), ".mp4")
                local_name = f"media_{video_counter:03d}{ext}"

                try:
                    with requests.get(video_src, headers=HEADERS, stream=True, timeout=60, verify=False) as r:
                        r.raise_for_status()

                        # בדיקת גודל מראש לפני הורדה
                        content_len = int(r.headers.get("Content-Length", 0) or 0)
                        if content_len and (total_bytes + content_len > MAX_TOTAL_BYTES):
                            print(f"וידאו #{video_counter} חורג ממגבלת הגיגה ({content_len // (1024*1024)}MB), מדלג.")
                            continue

                        downloaded_now = 0
                        exceeded = False
                        with open(local_name, "wb") as f:
                            for chunk in r.iter_content(chunk_size=65536):
                                if not chunk:
                                    continue
                                if total_bytes + downloaded_now + len(chunk) > MAX_TOTAL_BYTES:
                                    exceeded = True
                                    break
                                f.write(chunk)
                                downloaded_now += len(chunk)

                        if exceeded:
                            os.remove(local_name)
                            print("הגעתי למגבלת הנפח (950MB) באמצע הורדה. עוצר ואורז.")
                            break

                    files_to_pack.append(local_name)
                    total_bytes += downloaded_now
                    print(f"וידאו #{video_counter} הורד בהצלחה (סה\"כ עד כה: {total_bytes / (1024*1024):.1f}MB).")
                    video_counter += 1
                except Exception:
                    if os.path.exists(local_name):
                        os.remove(local_name)
                    continue

        finally:
            browser.close()

    if not files_to_pack:
        print("לא נוצרו קבצים לאריזה.")
        return

    zip_path = "temp_archive.zip"
    final_exe_path = "output_bundle.exe"

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in files_to_pack:
            if os.path.exists(fname):
                zf.write(fname, arcname=fname)
                os.remove(fname)

    if os.path.exists(final_exe_path):
        os.remove(final_exe_path)
    os.rename(zip_path, final_exe_path)
    final_mb = os.path.getsize(final_exe_path) / (1024 * 1024)
    print(f"הסתיים בהצלחה. נארזו {len(files_to_pack)} קבצים ({final_mb:.1f}MB) לתוך {final_exe_path}.")


if __name__ == "__main__":
    main()
