"""Make Vinted drafts in the owner's signed-in Chrome (CDP 127.0.0.1:9222), the same calls Vinted's Sell page makes.

Runs as a tiny HTTP service on 127.0.0.1:7070 inside the seller container: POST /draft {"url": ...}.
"""
import json
import random
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from vinted_draft import build_draft, parse_item_page, rewrite_listing

API = "https://core.vinted.co.uk/api/v2"
# One draft at a time, at human pace: this is the owner's real account.
_lock = threading.Lock()

_CALL = """
const [method, url, body, done] = arguments;
const anon = (document.cookie.match(/anon_id=([^;]+)/) || [])[1];
const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '75f6c9fa-dc8e-4e52-a000-e09dd4084b3e';
fetch(url, {method, credentials: 'include', headers: {'Accept': 'application/json', 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, 'X-Anon-Id': anon},
  body: body === null ? undefined : JSON.stringify(body)})
  .then(async r => done([r.status, await r.text()])).catch(e => done([0, String(e)]));
"""

_UPLOAD_PHOTO = """
const [jpegBase64, tempUuid, api, done] = arguments;
const anon = (document.cookie.match(/anon_id=([^;]+)/) || [])[1];
const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '75f6c9fa-dc8e-4e52-a000-e09dd4084b3e';
(async () => {
  const blob = new Blob([Uint8Array.from(atob(jpegBase64), c => c.charCodeAt(0))], {type: 'image/jpeg'});
  const form = new FormData();
  form.append('photo[type]', 'item');
  form.append('photo[file]', new File([blob], 'photo.jpg', {type: blob.type || 'image/jpeg'}));
  form.append('photo[temp_uuid]', tempUuid);
  const r = await fetch(api + '/photos', {method: 'POST', credentials: 'include', body: form,
    headers: {'Accept': 'application/json', 'X-CSRF-Token': csrf, 'X-Anon-Id': anon}});
  done([r.status, await r.text()]);
})().catch(e => done([0, String(e)]));
"""


def _driver():
    from selenium import webdriver

    options = webdriver.ChromeOptions()
    options.debugger_address = "127.0.0.1:9222"
    driver = webdriver.Chrome(options=options)
    driver.set_script_timeout(90)
    return driver


def _call(driver, method, url, body=None):
    status, text = driver.execute_async_script(_CALL, method, url, body)
    if status != 200:
        raise RuntimeError(f"Vinted {method} {url.rsplit('/', 1)[-1]} failed: {status} {text[:200]}")
    return json.loads(text)


def _options(attributes, code):
    found = []

    def walk(node):
        if isinstance(node, dict):
            if "id" in node and "title" in node and not node.get("options"):
                found.append({"id": node["id"], "title": node["title"]})
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(next((a.get("configuration") for a in attributes if a.get("code") == code), None))
    return found


def _jpeg_base64(image_url: str) -> str:
    """The page may not fetch Vinted's image CDN (CORS), so download here and hand the page a JPEG."""
    import base64
    from io import BytesIO

    import requests
    from PIL import Image

    response = requests.get(image_url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    out = BytesIO()
    Image.open(BytesIO(response.content)).convert("RGB").save(out, format="JPEG", quality=92)
    return base64.b64encode(out.getvalue()).decode()


def _complete(prompt: str) -> str:
    import os

    import requests

    last = None
    # Free first (a low-stakes task); paid DeepSeek only as backup; no credit at all keeps the original text.
    for model in ("google/gemma-4-31b-it:free", "openrouter/free", "deepseek/deepseek-v3.2"):
        try:
            r = requests.post("https://openrouter.ai/api/v1/chat/completions", timeout=60,
                              headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"},
                              json={"model": model, "temperature": 0.8, "messages": [{"role": "user", "content": prompt}]})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except Exception as err:  # noqa: BLE001
            last = err
            print(f"rewrite with {model} failed: {err}", flush=True)
    raise RuntimeError(f"no model could rewrite: {last}")


def _pause(low=1.2, high=3.5):
    time.sleep(random.uniform(low, high))


def create_draft(listing_url: str) -> dict:
    if not re.match(r"^https://www\.vinted\.co\.uk/items/\d+", listing_url):
        raise ValueError("not a Vinted UK item link")
    with _lock:
        driver = _driver()
        driver.switch_to.window(driver.window_handles[0])
        # Opening the item like a person also lets Vinted's page renew the session tokens.
        driver.get(listing_url)
        _pause(3, 5)
        item = rewrite_listing(parse_item_page(driver.page_source), _complete)
        attributes = _call(driver, "POST", f"{API}/item_upload/attributes",
                           {"attributes": [{"code": "category", "value": [item["catalog_id"]]}]})["attributes"]
        colours = _call(driver, "GET", f"{API}/item_upload/colors")["colors"]
        temp_uuid = str(uuid.uuid4())
        photo_ids = []
        for image_url in item["photo_urls"][:20]:
            _pause()
            status, text = driver.execute_async_script(_UPLOAD_PHOTO, _jpeg_base64(image_url), temp_uuid, API)
            if status == 200:
                photo_ids.append(json.loads(text)["id"])
            else:
                print(f"photo upload failed: {status} {text[:200]}", flush=True)
        if not photo_ids:
            raise RuntimeError("no photos could be uploaded")
        draft = build_draft(item, sizes=_options(attributes, "size"), conditions=_options(attributes, "condition"),
                            colours=colours, photo_ids=photo_ids, temp_uuid=temp_uuid)
        _pause()
        saved = _call(driver, "POST", f"{API}/item_upload/drafts",
                      {"draft": draft, "parcel": None, "upload_session_id": temp_uuid})
        draft_id = (saved.get("draft") or saved.get("item") or {}).get("id")
        driver.get("https://www.vinted.co.uk/")
        return {"id": draft_id, "edit_url": f"https://www.vinted.co.uk/items/{draft_id}/edit",
                "title": item["title"], "photos": len(photo_ids), "of_photos": len(item["photo_urls"]),
                "size_set": any(a["code"] == "size" for a in draft["item_attributes"]),
                "condition_set": any(a["code"] == "condition" for a in draft["item_attributes"])}


SIGNED_OUT_TEXT = ("Vinted drafts are signed out and signing back in failed. Check Tailscale is on "
                   "on your phone (exit node), then tell Claude.")
PROXY_FLAG = "/data/chrome-proxy"


def check_session(signed_in: bool, warned: bool, notify, sign_in) -> bool:
    """One sign-in attempt per sign-out, so a bad password can never lock the account."""
    if signed_in or warned:
        return not signed_in
    if sign_in():
        return False
    notify(SIGNED_OUT_TEXT)
    return True


def _restart_chrome():
    import subprocess

    subprocess.run(["pkill", "-x", "chrome"], check=False)
    for _ in range(30):
        time.sleep(2)
        try:
            return _driver()
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("Chrome did not come back")


def _signed_in(driver) -> bool:
    try:
        _call(driver, "GET", f"{API}/users/current")
        return True
    except RuntimeError:
        return False


def sign_in() -> bool:
    """Vinted refuses logins from this server's German address, so sign in through the owner's phone (Tailscale exit node)."""
    import os

    from selenium.webdriver.common.by import By

    try:
        with open(PROXY_FLAG, "w") as flag:
            flag.write("--proxy-server=socks5://127.0.0.1:1055")
        driver = _restart_chrome()
        driver.switch_to.window(driver.window_handles[0])
        driver.get("https://www.vinted.co.uk/member/login/email?ref_url=%2F")
        _pause(5, 7)
        for consent in driver.find_elements(By.CSS_SELECTOR, "#onetrust-accept-btn-handler"):
            if consent.is_displayed():
                consent.click()
                _pause()
        for selector, value in (("input#username", os.environ["VINTED_EMAIL"]),
                                ("input#password", os.environ["VINTED_PASSWORD"])):
            field = driver.find_element(By.CSS_SELECTOR, selector)
            field.click()
            for ch in value:
                field.send_keys(ch)
                time.sleep(random.uniform(0.05, 0.15))
        _pause()
        next(b for b in driver.find_elements(By.CSS_SELECTOR, "button[type=submit]") if b.is_displayed()).click()
        _pause(10, 12)
        return _signed_in(driver)
    except Exception as err:  # noqa: BLE001
        print(f"sign-in failed: {err}", flush=True)
        return False
    finally:
        if os.path.exists(PROXY_FLAG):
            os.remove(PROXY_FLAG)
        _restart_chrome()


def _telegram(text):
    import os

    import requests

    token, chat_id = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat_id:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat_id, "text": text}, timeout=15)
    print(text, flush=True)


def keep_session_alive(every_seconds=3600):
    """Revisit Vinted hourly so the page renews the 2-hour access token and the 7-day refresh token."""
    warned = False
    while True:
        try:
            with _lock:
                driver = _driver()
                driver.switch_to.window(driver.window_handles[0])
                driver.get("https://www.vinted.co.uk/")
                _pause(3, 5)
                warned = check_session(_signed_in(driver), warned, _telegram, sign_in)
        except Exception as err:  # noqa: BLE001
            print(f"keep-alive failed: {err}", flush=True)
        time.sleep(every_seconds)


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/draft":
            return self.send_error(404)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            result, code = create_draft(body["url"]), 200
        except Exception as err:  # noqa: BLE001
            result, code = {"error": str(err)[:300]}, 500
        payload = json.dumps(result).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    threading.Thread(target=keep_session_alive, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", 7070), _Handler).serve_forever()
