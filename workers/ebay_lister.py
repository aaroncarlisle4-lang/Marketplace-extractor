"""Fill eBay's own listing form in the owner's signed-in Chrome (CDP 127.0.0.1:9223) so it saves as a draft.

Raw CDP, never chromedriver: eBay refuses pages driven through chromedriver. Direct calls to the
draft API are ignored, so every field goes in the way a person fills it and the page saves it.
"""
import itertools
import json
import re
import time
import urllib.request

import websocket

CDP = "http://127.0.0.1:9223"
_EDITOR = ("[...document.querySelectorAll('iframe')].find(f => { try { return f.contentDocument"
           ".querySelector('.se-rte-editor__rich'); } catch (e) { return false; } })")


class _Tab:
    def __init__(self):
        # The main tab: eBay's photo uploader only uploads from it (in a freshly opened tab it shows photos but never sends them).
        tabs = json.load(urllib.request.urlopen(f"{CDP}/json/list", timeout=10))
        target = next(t for t in tabs if t["type"] == "page" and not t["url"].startswith("about:blank"))
        self.ws = websocket.create_connection(target["webSocketDebuggerUrl"], timeout=90, suppress_origin=True)
        self.ids = itertools.count(1)
        self.events = []

    def close(self):
        self.ws.close()

    def send(self, method, **params):
        i = next(self.ids)
        self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if msg.get("method", "").startswith("Network."):
                self.events.append(msg)

    def eval(self, js):
        r = self.send("Runtime.evaluate", expression=js, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", "page script failed"))
        return r["result"].get("value")

    def wait_for(self, js, seconds=30):
        end = time.time() + seconds
        while time.time() < end:
            if self.eval(js):
                return
            time.sleep(1)
        raise RuntimeError(f"eBay page did not show what was expected ({self.eval('location.pathname')})")

    def go(self, url):
        for _ in range(3):  # eBay often answers the first visit to a page with "Something went wrong"
            self.send("Page.navigate", url=url)
            time.sleep(2)
            self.wait_for("document.readyState === 'complete'", 20)
            if "Error Page" not in self.eval("document.title"):
                break
        if "signin" in self.eval("location.host + location.pathname"):
            raise RuntimeError("eBay is signed out on the server; tell Claude")

    def click(self, js_element):
        if not self.eval(f"(() => {{ const e = {js_element}; if (!e) return false; e.scrollIntoView({{block: 'center'}}); e.click(); return true; }})()"):
            self.snapshot()
            raise RuntimeError(f"eBay button missing on {self.eval('location.pathname')}: {js_element[:80]}")

    def snapshot(self, path="/data/ebay-fail.png"):
        """What eBay showed when a step failed, for fixing the flow."""
        import base64

        with open(path, "wb") as out:
            out.write(base64.b64decode(self.send("Page.captureScreenshot")["data"]))
        with open(path.replace(".png", ".txt"), "w") as out:
            out.write(self.eval("location.href + '\\n' + document.body.innerText"))

    def set_input(self, name, value):
        self.eval(f"""(() => {{ const i = document.querySelector('input[name={name}]'); i.focus();
          Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, {json.dumps(value)});
          i.dispatchEvent(new Event('input', {{bubbles: true}})); i.dispatchEvent(new Event('change', {{bubbles: true}})); i.blur(); }})()""")
        time.sleep(2)


def _button(text_js):
    return f"[...document.querySelectorAll('button')].find(b => {text_js})"


_STATE = """(() => {
  const shown = [...document.querySelectorAll('button')].filter(b => b.offsetParent);
  if (location.pathname === '/lstng' && document.querySelector('input[name=price]')) return 'form';
  if (shown.some(b => b.className.includes('condition-button'))) return 'condition';
  if (shown.some(b => b.className.includes('se-field-card__body'))) return 'category';
  if (shown.some(b => b.innerText.trim() === 'Continue without match')) return 'match';
  return 'loading';
})()"""


def _reach_form(tab, condition):
    """Answer eBay's category and condition questions in whatever order (or skipped) until the listing form opens."""
    picked = set()
    end = time.time() + 120
    while time.time() < end:
        state = tab.eval(_STATE)
        if state == "form":
            return
        if state == "category" and "category" not in picked:
            # eBay's first suggested category for the title (it also pre-fills brand, size and colour from the title)
            tab.click("document.querySelector('button.se-field-card__body')")
            time.sleep(2)
            tab.eval(_button("b.offsetParent && (b.innerText.trim() === 'Continue without match' || b.className.includes('prelist-radix__next-action'))") + "?.click()")
            picked.add("category")
        elif state == "condition" and "condition" not in picked:
            wanted = json.dumps(condition)
            tab.eval("(" + _button(f"b.className.includes('condition-button') && b.innerText.startsWith({wanted})")
                     + " || " + _button("b.className.includes('condition-button') && b.innerText.startsWith('Pre-owned')") + ")?.click()")
            time.sleep(1.5)
            tab.eval(_button("b.offsetParent && b.innerText.trim() === 'Continue'") + "?.click()")
            picked.add("condition")
        elif state == "match":
            # eBay's catalogue matches are other sellers' products: keep our own details instead.
            tab.eval(_button("b.offsetParent && b.innerText.trim() === 'Continue without match'") + "?.click()")
        elif state != "loading" or time.time() > end - 100:
            # Already answered but still here: press Continue again in case the first press was too early.
            tab.eval(_button("b.offsetParent && (b.innerText.trim() === 'Continue' || b.innerText.trim() === 'Continue without match')") + "?.click()")
        time.sleep(1.5)
    tab.snapshot()
    raise RuntimeError(f"eBay listing form did not open ({tab.eval('location.pathname')})")


def make_draft(*, search_title, get_text, price, condition, photo_paths, department=None, choose_specifics=None):
    """get_text() -> (title, description) is called last, so the AI rewrite runs while eBay and photos load."""
    """Returns the eBay draft id. One draft at a time (the caller holds the lock)."""
    tab = _Tab()
    try:
        tab.send("Page.bringToFront")
        return _fill(tab, search_title=search_title, get_text=get_text, price=price, condition=condition,
                     photo_paths=photo_paths, department=department, choose_specifics=choose_specifics)
    finally:
        tab.close()


def _fill(tab, *, search_title, get_text, price, condition, photo_paths, department, choose_specifics):
    t0 = time.monotonic()
    lap = lambda step: print(f"ebay step {step}: {time.monotonic() - t0:.0f} s", flush=True)
    tab.go("https://www.ebay.co.uk/sl/prelist/suggest")
    keyword = "document.querySelector('input[placeholder*=\"selling\"]')"
    tab.wait_for(f"!!{keyword}")
    tab.eval(f"{keyword}.focus()")
    tab.send("Input.insertText", text=search_title[:80])
    time.sleep(2)
    if not tab.eval("(() => { const b = document.querySelector('.keyword-suggestion__button'); b?.click(); return !!b; })()"):
        tab.send("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13)
        tab.send("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
    _reach_form(tab, condition)
    lap("form open")
    draft_id = re.search(r"draftId=(\d+)", tab.eval("location.href")).group(1)

    if price:
        tab.set_input("price", price)
    # The specifics AI runs while the rewrite finishes and the text is typed.
    picks = _start_specifics(tab, department, choose_specifics)

    title, description = get_text()
    lap("ai text ready")
    tab.set_input("title", title[:80])
    description_set = _type_description(tab, description)
    lap("text saved")
    guessed = _apply_specifics(tab, picks)
    lap("specifics set")
    # Photos last: eBay's later text saves dropped photos added before them.
    uploaded = _add_photos(tab, photo_paths)
    lap("photos saved")
    return {"id": draft_id, "photos": uploaded, "description_set": description_set, "guessed": guessed,
            "missing": tab.eval(_EMPTY_REQUIRED),
            "edit_url": f"https://www.ebay.co.uk/lstng?draftId={draft_id}&mode=AddItem"}


_SPECIFIC = "document.querySelector('button[name=\"attributes.' + '{}' + '\"]')"
_EMPTY_REQUIRED = """(() => {
  const label = t => [...document.querySelectorAll('*')].find(e => e.children.length < 3 && e.innerText && e.innerText.trim() === t);
  const req = label('Required'), opt = label('Additional (optional)');
  return [...document.querySelectorAll('button[name^="attributes."]')].filter(b => !b.innerText.trim() && req
    && (req.compareDocumentPosition(b) & 4) && (!opt || (opt.compareDocumentPosition(b) & 2))).map(b => b.name.slice(11));
})()"""


def _menu(field):
    """The open menu next to an item-specific button (eBay puts the search box and options beside it)."""
    return (f"(() => {{ let box = {_SPECIFIC.format(field)}; while (box && !box.querySelector('input[name^=\"search-box-attributes\"]')) "
            "box = box.parentElement; return box; })()")


def _until(tab, js, seconds):
    """Poll instead of fixed pauses: go on as soon as the page shows it is ready."""
    end = time.time() + seconds
    while time.time() < end:
        try:
            if tab.eval(js):
                return True
        except RuntimeError:  # the menu is not on the page yet
            pass
        time.sleep(0.25)
    return False


def _open(tab, field):
    tab.click(_SPECIFIC.format(field))
    _until(tab, f"!!{_menu(field)}?.querySelector('[role=menuitemradio],[role=menuitemcheckbox]')", 3)


def _options(tab, field):
    _open(tab, field)
    options = tab.eval(f"[...{_menu(field)}.querySelectorAll('[role=menuitemradio],[role=menuitemcheckbox]')].map(e => e.innerText.split('\\n')[0].trim())")
    tab.eval("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); document.body.click()")
    time.sleep(0.5)
    return options


def _set_specific(tab, field, value):
    """Type the value into the menu's search box and pick the option (or eBay's own-value button) that matches it."""
    _open(tab, field)
    tab.eval(f"{_menu(field)}.querySelector('input[name^=\"search-box-attributes\"]').focus()")
    tab.send("Input.insertText", text=value)
    wanted = json.dumps(value.casefold())
    _until(tab, f"""[...{_menu(field)}.querySelectorAll('[role=menuitemradio],[role=menuitemcheckbox],button')].some(e => e.offsetParent
      && e.innerText.split('\\n')[0].trim().toLowerCase() === {wanted})""", 3)
    tab.eval(f"""(() => {{ const box = {_menu(field)};
      const hit = [...box.querySelectorAll('[role=menuitemradio],[role=menuitemcheckbox]')].find(e => e.offsetParent && e.innerText.split('\\n')[0].trim().toLowerCase() === {wanted})
        || [...box.querySelectorAll('button')].find(e => e.offsetParent && e.innerText.trim().toLowerCase() === {wanted});
      hit?.click(); }})()""")
    _until(tab, f"{_SPECIFIC.format(field)}.innerText.trim() === {json.dumps(value)}", 4)
    tab.eval("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); document.body.click()")  # multi-select menus stay open
    time.sleep(0.4)
    return tab.eval(f"{_SPECIFIC.format(field)}.innerText.trim()") == value


def _start_specifics(tab, department, choose_specifics):
    """Department from Vinted now; start choosing eBay's empty required specifics in the background. Returns a future."""
    from concurrent.futures import Future, ThreadPoolExecutor

    if department and tab.eval(f"!!{_SPECIFIC.format('Department')}") and tab.eval(f"{_SPECIFIC.format('Department')}.innerText.trim()") != department:
        _set_specific(tab, "Department", department)
    empty = tab.eval(_EMPTY_REQUIRED)
    fields = {name: options for name in empty if (options := _options(tab, name))} if empty and choose_specifics else {}
    if not fields:
        done = Future()
        done.set_result({})
        return done
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(choose_specifics, fields)
    pool.shutdown(wait=False)
    return future


def _apply_specifics(tab, picks):
    """Set what was chosen; returns what was guessed (the reply asks the owner to check those)."""
    try:
        chosen = picks.result(timeout=120)
    except Exception as e:  # the draft is still worth keeping; the reply lists what is missing
        print(f"ebay specifics AI failed: {e!r}", flush=True)
        return {}
    return {field: value for field, value in chosen.items() if _set_specific(tab, field, value)}


def _type_description(tab, description):
    """Type into eBay's editor, click away so it saves, and check the saved text (retry once)."""
    lines = description.splitlines() or [""]
    for _ in range(2):
        tab.eval(f"""(() => {{ const fr = {_EDITOR}; const d = fr.contentDocument, ed = d.querySelector('.se-rte-editor__rich');
          fr.scrollIntoView({{block: 'center'}}); ed.focus(); const r = d.createRange(); r.selectNodeContents(ed);
          const s = fr.contentWindow.getSelection(); s.removeAllRanges(); s.addRange(r); d.execCommand('delete'); }})()""")
        for i, line in enumerate(description.splitlines() or [""]):
            if i:
                tab.eval(f"{_EDITOR}.contentDocument.execCommand('insertParagraph')")
            tab.send("Input.insertText", text=line)  # a real input event, so the page saves the text
        time.sleep(1)
        tab.eval("document.querySelector('input[name=title]').focus(); document.querySelector('input[name=title]').blur()")
        # eBay saves the description after the editor loses focus: go on as soon as it has.
        end = time.time() + 8
        while time.time() < end:
            time.sleep(0.5)
            if lines[0][:30] in (tab.eval("document.querySelector('textarea[name=description]').value") or ""):
                return True
    tab.snapshot()
    return False  # the draft is still worth keeping; the reply asks for the description


def uploads_received(events):
    """Photos eBay's picture server has accepted (its uploader may retry a photo, so count each fileId once)."""
    files = {}
    for e in events:
        if e["method"] == "Network.requestWillBeSent":
            match = re.search(r"EpsBasic.*[?&]fileId=(\d+)", e["params"]["request"]["url"])
            if match:
                files[e["params"]["requestId"]] = match.group(1)
    return len({files[e["params"]["requestId"]] for e in events if e["method"] == "Network.responseReceived"
                and e["params"]["requestId"] in files and e["params"]["response"]["status"] == 200})


def _add_photos(tab, photo_paths):
    """Upload, wait until eBay has every photo, then reload the draft to count what it kept; upload again once if none."""
    import os

    count = "+(document.body.innerText.match(/(\\d+)\\/25/) || [0, 0])[1]"
    url = tab.eval("location.href")
    if not photo_paths:
        return 0
    tab.send("Network.enable")
    for _ in range(2):
        tab.events.clear()
        tab.send("DOM.enable")
        root = tab.send("DOM.getDocument", depth=-1, pierce=True)["root"]
        node = tab.send("DOM.querySelector", nodeId=root["nodeId"], selector="input[type=file]")["nodeId"]
        tab.send("DOM.setFileInputFiles", files=photo_paths, nodeId=node)
        # The page counts a photo as soon as it is picked; the upload itself crawls over the phone connection (~10 KB/s).
        end = time.time() + 60 + sum(map(os.path.getsize, photo_paths)) / 5000
        while uploads_received(tab.events) < len(photo_paths) and time.time() < end:
            time.sleep(2)
            tab.eval("1")  # reads the network events that arrived meanwhile
        print(f"ebay photos received {uploads_received(tab.events)}/{len(photo_paths)}", flush=True)
        time.sleep(5)  # let the draft save the last picture
        tab.go(url)
        tab.wait_for("!!document.querySelector('input[name=price]')", 30)
        time.sleep(3)
        kept = tab.eval(count)
        if kept:
            return kept
    tab.snapshot()
    return 0
