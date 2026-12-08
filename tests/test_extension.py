"""
End-to-end test: loads the unpacked extension in Chromium and serves canned site responses,
so the real UI/backend code runs without touching the live sites.

    pip install playwright pillow && playwright install chromium
    python tests/test_extension.py          # writes screenshots to tests/out/

Update the mock payloads below when a site changes its response shape (paste a real response
captured from DevTools > Network) — that is the fastest way to fix a broken backend.
"""
import io, json, os, colorsys
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(ROOT, "extension")
OUT = os.path.join(ROOT, "tests", "out"); os.makedirs(OUT, exist_ok=True)
STL = open(os.path.join(ROOT, "tests", "fixtures", "box.stl"), "rb").read()
def _img(i):
    im = Image.new("RGB", (400, 300), tuple(int(c * 255) for c in colorsys.hsv_to_rgb(i / 12, .4, .6)))
    ImageDraw.Draw(im).ellipse((120, 70, 280, 230), fill=(230, 230, 235))
    b = io.BytesIO(); im.save(b, "JPEG"); return b.getvalue()
imgs = [_img(i) for i in range(12)]
def img_route(route):
    n=sum(map(ord,route.request.url))%12
    route.fulfill(body=imgs[n],content_type="image/jpeg")
def printables(route):
    body=json.loads(route.request.post_data)
    q=body["query"]
    if "searchPrints2" in q:
        qv=body["variables"]["q"].lower()
        names=([f"Pi 5 case v{i}" for i in range(6)] if "pi" in qv else
               ["Calibration cube", "Bicycle Phone Mount quick release", "Desk phone stand", "Handlebar phone holder", "Bike light bracket", "Benchy"])
        items=[{"id":1000+i+(0 if "pi" in qv else 50),"name":names[i],"slug":f"pi-5-case-v{i}","likesCount":100*i,"downloadCount":900*i,"image":{"filePath":f"media/{i}.jpg"},"user":{"publicUsername":"prusaman"}} for i in range(6)]
        return route.fulfill(json={"data":{"result":{"items":items}}})
    if "print(id" in q:
        return route.fulfill(json={"data":{"print":{"id":"1000","images":[{"filePath":f"g/{i}.jpg"} for i in range(4)],"stls":[{"id":"55","name":"case_bottom.stl","fileSize":123456},{"id":"56","name":"lid.stl","fileSize":45678}]}}})
    if "getDownloadLink" in q:
        return route.fulfill(json={"data":{"getDownloadLink":{"ok":True,"output":{"link":"https://files.printables.com/x/case_bottom.stl"}}}})
with sync_playwright() as pw:
    ctx=pw.chromium.launch_persistent_context(os.path.join(OUT, "profile"),headless=True,channel="chromium",viewport={"width":1300,"height":850},
        args=[f"--disable-extensions-except={EXT}",f"--load-extension={EXT}","--use-gl=swiftshader","--enable-unsafe-swiftshader"])
    sw=ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker")
    eid=sw.url.split("/")[2]; print("ext id",eid)
    ctx.route("https://api.printables.com/graphql/", printables)
    ctx.route("https://files.printables.com/**", lambda r: r.fulfill(body=STL,content_type="application/octet-stream"))
    ctx.route("https://makerworld.com/api/**", lambda r: r.fulfill(json={"hits":[{"id":500+i,"title":f"MW Pi enclosure {i}","cover":f"https://public-cdn.bblmw.com/{i}.jpg","designCreator":{"name":"bambu"},"likeCount":40*i,"downloadCount":300*i} for i in range(5)]}))
    ctx.route("https://thangs.com/api/**", lambda r: r.fulfill(json={"results":[{"modelId":70+i,"modelTitle":f"Thangs Pi mount {i}","thumbnailUrl":f"https://storage.thangs.com/{i}.png","ownerUsername":"th"} for i in range(3)]}))
    ctx.route("https://grabcad.com/**", lambda r: r.fulfill(json={"models":[{"name":f"Raspberry Pi 5 STEP {i}","cached_slug":f"rpi5-{i}","preview_image":f"//d2t1xqejof9utc.cloudfront.net/{i}.jpg","author":{"username":"eng"},"likes_count":9,"downloads_count":800} for i in range(3)]}))
    for pat in ["https://media.printables.com/**","https://public-cdn.bblmw.com/**","https://storage.thangs.com/**","https://d2t1xqejof9utc.cloudfront.net/**"]:
        ctx.route(pat,img_route)
    import time; time.sleep(1.5)
    rules=sw.evaluate("chrome.declarativeNetRequest.getDynamicRules().then(r=>r.length)"); print("dnr rules",rules)
    pg=ctx.new_page(); pg.on("console",lambda m: print("console:",m.text)); pg.on("pageerror",lambda e: print("pageerror:",e))
    pg.goto(f"chrome-extension://{eid}/search.html?q=raspberry%20pi%205%20case"); pg.wait_for_timeout(3000)
    pg.screenshot(path=os.path.join(OUT, "grid.png"))
    pg.click(".card"); pg.wait_for_timeout(1500); pg.screenshot(path=os.path.join(OUT, "modal.png"))
    pg.click("#files button"); pg.wait_for_timeout(2000); pg.screenshot(path=os.path.join(OUT, "3d.png"))
    pg.keyboard.press("Escape")

    # Smart search + AI rewrite (mocked Anthropic API)
    ai_calls = []
    def anthropic(route):
        ai_calls.append(json.loads(route.request.post_data))
        txt = json.dumps({"queries": ["bike phone mount", "handlebar phone holder"],
                          "synonyms": [["phone holder", "phone mount", "phone cradle"], ["bike", "bicycle"]]})
        route.fulfill(json={"content": [{"type": "text", "text": txt}]})
    ctx.route("https://api.anthropic.com/**", anthropic)
    pg.evaluate("chrome.storage.local.get('cfg').then(r => chrome.storage.local.set({cfg: {...(r.cfg||{}), anthropic_api_key: 'sk-test'}}))")
    pg.reload(); pg.wait_for_timeout(500)
    pg.fill("#q", "I need something to hold my phone on my bike handlebars"); pg.press("#q", "Enter")
    pg.wait_for_timeout(3000)
    print("searched:", pg.inner_text("#searched"))
    print("ai calls:", len(ai_calls), ai_calls[0]["model"] if ai_calls else None)
    print("first titles:", [t.inner_text() for t in pg.query_selector_all(".card .title")[:5]])
    pg.screenshot(path=os.path.join(OUT, "smart.png"))
    ctx.close()
