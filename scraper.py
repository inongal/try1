import os
import json
import requests
import urllib3
from urllib.parse import urljoin, unquote
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}
VIDEO_EXTS = (".mp4", ".mov", ".avi", ".webm")


def init_drive():
    creds_json = os.environ.get("GDRIVE_CREDENTIALS", "").lstrip("\\").strip()
    if not creds_json or creds_json.startswith("$"):
        raise RuntimeError("חסר GDRIVE_CREDENTIALS ב-Secrets של המאגר.")

    creds_data = json.loads(creds_json)
    creds = Credentials(
        token=None,
        refresh_token=creds_data["refresh_token"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=creds_data["client_id"],
        client_secret=creds_data["client_secret"],
        scopes=["https://www.googleapis.com/auth/drive"]
    )
    service = build("drive", "v3", credentials=creds)

    raw_folder = os.environ.get("GDRIVE_FOLDER_ID", "").lstrip("\\").strip()
    folder_id = raw_folder if (raw_folder and not raw_folder.startswith("$")) else ""
    return service, folder_id


def upload_to_drive(service, folder_id, file_path):
    filename = os.path.basename(file_path)
    file_metadata = {"name": filename}
    if folder_id:
        file_metadata["parents"] = [folder_id]

    media = MediaFileUpload(file_path, chunksize=10 * 1024 * 1024, resumable=True)
    print(f"מעלה את '{filename}' ל-Google Drive...", flush=True)

    request = service.files().create(body=file_metadata, media_body=media, fields="id, webViewLink")
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            pct = int(status.progress() * 100)
            print(f"התקדמות העלאה ({filename}): {pct}%", flush=True)

    file_id = response.get("id")
    file_link = response.get("webViewLink", f"https://drive.google.com/file/d/{file_id}")
    print(f"הועלה בהצלחה: {filename}", flush=True)

    if os.path.exists(file_path):
        os.remove(file_path)

    return filename, file_link


def find_video_in_html(html_text, base_url):
    soup = BeautifulSoup(html_text, "html.parser")
    tags_to_search = [("source", "src"), ("video", "src"), ("a", "href")]

    for tag, attr in tags_to_search:
        for el in soup.find_all(tag):
            link = el.get(attr)
            if link and any(ext in link.lower() for ext in VIDEO_EXTS):
                return urljoin(base_url, link.strip())
    return None


def append_summary(lines):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path and lines:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.writelines(lines)


def main():
    target_url = os.environ.get("TARGET_URL", "").strip()
    if not target_url:
        print("לא הוזנה כתובת.")
        return

    if not target_url.startswith(("http://", "https://")):
        target_url = "https://" + target_url

    service, folder_id = init_drive()
    uploaded_links = []
    video_page_urls = set()

    print("מתחיל סריקה...", flush=True)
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

            # צילום והעלאה מיידית של הדף הראשי
            main_shot = "screen_000.png"
            page.screenshot(path=main_shot, full_page=False)
            uploaded_links.append(upload_to_drive(service, folder_id, main_shot))
            print(f"כותרת הדף: {page.title()}", flush=True)

            # חילוץ קישורים עם "וידאו" או "video" (ללא הדפסת כתובות ללוג)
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

            print(f'סה"כ קישורים שנמצאו בדף לפני סינון: {len(anchors)}', flush=True)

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

            print(f"נמצאו {len(video_page_urls)} דפים מתאימים לעיבוד.", flush=True)

            video_counter = 1
            for idx, page_url in enumerate(video_page_urls, 1):
                video_src = None
                try:
                    page.goto(page_url, wait_until="domcontentloaded", timeout=25000)
                    page.wait_for_timeout(2500)

                    # צילום והעלאה של הדף הנוכחי
                    shot_name = f"screen_{idx:03d}.png"
                    page.screenshot(path=shot_name, full_page=False)
                    uploaded_links.append(upload_to_drive(service, folder_id, shot_name))

                    video_src = find_video_in_html(page.content(), page_url)
                except Exception as e:
                    print(f"דילוג על דף #{idx}: {e}", flush=True)
                    continue

                if not video_src:
                    continue

                ext = next((e for e in VIDEO_EXTS if e in video_src.lower()), ".mp4")
                local_name = f"media_{video_counter:03d}{ext}"

                try:
                    print(f"מוריד וידאו #{video_counter}...", flush=True)
                    with requests.get(video_src, headers=HEADERS, stream=True, timeout=120, verify=False) as r:
                        r.raise_for_status()
                        with open(local_name, "wb") as f:
                            for chunk in r.iter_content(chunk_size=65536):
                                if chunk:
                                    f.write(chunk)

                    # העלאה מיידית לדרייב ומחיקה מקומית לפני מעבר לווידאו הבא
                    uploaded_links.append(upload_to_drive(service, folder_id, local_name))
                    video_counter += 1
                except Exception as e:
                    print(f"שגיאה בווידאו #{video_counter}: {e}", flush=True)
                    if os.path.exists(local_name):
                        os.remove(local_name)
                    continue

        finally:
            browser.close()
            if uploaded_links:
                lines = ["### ✅ הקבצים שהועלו ל-Google Drive:\n"]
                for name, link in uploaded_links:
                    lines.append(f"- [{name}]({link})\n")
                append_summary(lines)
            else:
                append_summary(["### ❌ לא הועלו קבצים בריצה זו.\n"])


if __name__ == "__main__":
    main()
