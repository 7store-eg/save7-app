import re, os, shutil, tempfile, urllib.parse
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.background import BackgroundTask
import yt_dlp, httpx

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
OPTS = {"quiet": True, "noplaylist": True, "skip_download": True, "js_runtimes": {"node": {}},
        "impersonate": None, "socket_timeout": 20}

def extract(url):
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "bad url")
    try:
        with yt_dlp.YoutubeDL(OPTS) as y:
            return y.extract_info(url, download=False)
    except Exception as e:
        raise HTTPException(422, "تعذر قراءة الفيديو: " + str(e)[:150])

def pick(info):
    fmts = [f for f in info.get("formats", []) if f.get("url") and f.get("vcodec") != "none"
            and f.get("acodec") != "none" and f.get("protocol", "").startswith("http")]
    # prefer formats without watermark (TikTok "download" format has watermark; yt-dlp labels it)
    clean = [f for f in fmts if "watermark" not in (f.get("format_note") or "").lower()
             and "watermark" not in (f.get("format_id") or "").lower()] or fmts
    clean.sort(key=lambda f: (f.get("height") or 0, f.get("tbr") or 0), reverse=True)
    return clean[0] if clean else None


@app.get("/api/info")
def info(url: str):
    i = extract(url)
    f = pick(i)
    if not f:
        raise HTTPException(422, "مفيش صيغة فيديو مباشرة متاحة")
    return {"title": i.get("title"), "thumbnail": i.get("thumbnail"), "duration": i.get("duration"),
            "height": f.get("height"), "ext": f.get("ext")}

@app.get("/api/download")
def download(url: str, mode: str = "video"):
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "bad url")
    d = tempfile.mkdtemp()
    o = {"quiet": True, "noplaylist": True, "outtmpl": d + "/%(id)s.%(ext)s", "js_runtimes": {"node": {}},
         "socket_timeout": 20, "max_filesize": 300 * 1024 * 1024}
    if mode == "audio":
        o["format"] = "bestaudio/best"
        o["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    else:
        o["format"] = "best[format_id!*=download][ext=mp4]/best[ext=mp4]/best"
    try:
        with yt_dlp.YoutubeDL(o) as y:
            i = y.extract_info(url, download=True)
        f = sorted(os.listdir(d))[0]
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(422, "تعذر التحميل: " + str(e)[:150])
    path = os.path.join(d, f)
    ext = f.rsplit(".", 1)[-1]
    name = re.sub(r"[^\w\-]+", "_", i.get("title") or "video")[:60] + "." + ext
    return FileResponse(path, filename=name, background=BackgroundTask(shutil.rmtree, d, True))

FILES={"index.html": "<!doctype html><html lang=\"ar\" dir=\"rtl\"><head><meta charset=\"utf-8\">\n<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>7 سيف - تنزيل الفيديوهات</title>\n<link rel=\"manifest\" href=\"manifest.json\"><meta name=\"theme-color\" content=\"#0b1220\">\n<style>\n*{box-sizing:border-box}body{margin:0;font-family:system-ui,Tahoma,sans-serif;background:#0b1220;color:#e8edf5;min-height:100vh}\n.top{display:flex;align-items:center;gap:10px;padding:18px 20px}\n.logo{width:40px;height:40px;border-radius:12px;background:linear-gradient(135deg,#22c55e,#0ea5e9);display:grid;place-items:center;font-weight:800;color:#06210f;font-size:20px}\n.top b{font-size:20px}\n.hero{padding:22px 20px 8px;text-align:center}h1{font-size:26px;line-height:1.4;margin:0 0 8px}.hero p{color:#93a1b8;margin:0;font-size:15px}\n.card{margin:18px 16px;background:#111a2e;border:1px solid #1d2a45;border-radius:20px;padding:16px}\ninput{width:100%;padding:15px;border-radius:14px;border:1px solid #243454;background:#0b1220;color:#fff;font-size:16px;direction:ltr;text-align:left}\ninput::placeholder{color:#5d6d8a}\nbutton{margin-top:12px;width:100%;padding:15px;border:0;border-radius:14px;background:linear-gradient(135deg,#22c55e,#16a34a);color:#04210f;font-size:18px;font-weight:800}\n.chips{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;margin:4px 16px 0}\n.chips span{background:#111a2e;border:1px solid #1d2a45;border-radius:99px;padding:7px 14px;font-size:13px;color:#b6c2d6}\n.feat{display:grid;gap:10px;margin:18px 16px}.feat div{display:flex;gap:12px;align-items:center;background:#0f1729;border-radius:14px;padding:12px 14px;font-size:14px;color:#c4cfe0}\n.feat i{color:#22c55e;font-weight:800;font-style:normal;font-size:22px}\n#r{margin-top:14px;text-align:center}#r img{width:100%;border-radius:14px}\na.d{display:block;margin-top:10px;padding:14px;border-radius:14px;background:#0ea5e9;color:#00243a;text-decoration:none;font-weight:800}\nsmall{display:block;text-align:center;margin:20px 16px 28px;color:#5d6d8a;font-size:12px}\n</style></head><body>\n<div class=\"top\"><div class=\"logo\">7</div><b>7 سيف</b></div>\n<div class=\"hero\"><h1>نزّل أي فيديو<br>من غير علامة مائية</h1><p>الصق الرابط وخلاص. بسرعة وببلاش.</p></div>\n<div class=\"card\"><input id=\"u\" placeholder=\"الصق رابط الفيديو هنا\" inputmode=\"url\"><button id=\"b\">تحميل</button><div id=\"r\"></div></div>\n<div class=\"chips\"><span>تيك توك</span><span>انستجرام</span><span>فيسبوك</span><span>X</span><span>يوتيوب</span></div>\n<div class=\"feat\"><div><i>✓</i>خفيف وسريع حتى مع النت الضعيف</div><div><i>✓</i>من غير علامة مائية</div><div><i>✓</i>من غير تسجيل ولا بيانات</div></div>\n<small>للاستخدام الشخصي. المسؤولية عن حقوق الفيديو على المستخدم.</small>\n<script>\nconst API=window.SAVE7_API||\"\";\nb.onclick=async()=>{const url=u.value.trim();if(!url)return;r.textContent=\"جاري التحضير...\";\ntry{const x=await fetch(API+\"/api/info?url=\"+encodeURIComponent(url));const j=await x.json();\nif(!x.ok)throw new Error(j.detail||\"خطأ\");\nr.innerHTML=(j.thumbnail?'<img src=\"'+j.thumbnail+'\">':'')+'<p>'+(j.title||'')+'</p><a class=\"d\" href=\"'+API+'/api/download?url='+encodeURIComponent(url)+'\">حفظ الفيديو'+(j.height?' ('+j.height+'p)':'')+'</a>';\n}catch(e){r.textContent=e.message}};\nif('serviceWorker'in navigator)navigator.serviceWorker.register('sw.js');\n</script></body></html>\n", "manifest.json": "{\"name\":\"7 سيف\",\"short_name\":\"7 سيف\",\"start_url\":\".\",\"display\":\"standalone\",\"background_color\":\"#0f172a\",\"theme_color\":\"#0f172a\",\"icons\":[{\"src\":\"icon.svg\",\"sizes\":\"any\",\"type\":\"image/svg+xml\"}]}\n", "icon.svg": "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 100 100\"><rect width=\"100\" height=\"100\" rx=\"22\" fill=\"#0f172a\"/><path d=\"M50 18v44M32 46l18 18 18-18M28 80h44\" stroke=\"#22c55e\" stroke-width=\"9\" fill=\"none\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/></svg>\n", "sw.js": "self.addEventListener('fetch',()=>{});\n"}

MT={"index.html":"text/html","manifest.json":"application/manifest+json","icon.svg":"image/svg+xml","sw.js":"application/javascript"}
@app.get("/")
def home():
    return HTMLResponse(FILES["index.html"])
@app.get("/{name}")
def asset(name: str):
    if name in FILES:
        return Response(FILES[name], media_type=MT[name])
    raise HTTPException(404)
