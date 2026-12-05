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

FILES={"index.html": "<!doctype html><html lang=\"ar\" dir=\"rtl\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>7 سيف</title><link rel=\"manifest\" href=\"manifest.json\"><meta name=\"theme-color\" content=\"#0d1a33\"><style>\n*{box-sizing:border-box}\nbody{margin:0;font-family:system-ui,Tahoma,sans-serif;color:#eaf0fb;padding-bottom:96px;min-height:100vh;\nbackground:radial-gradient(120% 60% at 50% -10%,#1d3a6b 0%,#0d1a33 45%,#070d1b 100%) fixed}\n.top{display:flex;align-items:center;gap:10px;padding:16px 18px}\n.logo{width:42px;height:42px;border-radius:14px;display:grid;place-items:center;font-weight:900;color:#052414;font-size:22px;\nbackground:linear-gradient(160deg,#6ee7a0,#22c55e 55%,#0ea5e9);box-shadow:0 6px 0 #0f7a3a,0 12px 20px rgba(0,0,0,.45),inset 0 2px 0 rgba(255,255,255,.55);transform:rotate(-4deg)}\n.top b{font-size:20px;flex:1;text-shadow:0 2px 0 rgba(0,0,0,.4)}\n.pill{font-size:12px;padding:6px 12px;border-radius:99px;color:#b9c8e3;background:linear-gradient(#1a2c50,#12203d);box-shadow:0 3px 0 #0a1429,inset 0 1px 0 rgba(255,255,255,.12)}\nh2{font-size:22px;margin:8px 18px 14px;text-shadow:0 3px 0 rgba(0,0,0,.45);transform:rotate(-.6deg)}\n.card{margin:14px 16px;border-radius:22px;padding:16px;background:linear-gradient(165deg,#18284a,#101c36);\nbox-shadow:0 1px 0 rgba(255,255,255,.1) inset,0 10px 0 -4px #0a1226,0 22px 34px rgba(0,0,0,.5);border:1px solid #243a64}\n.note{font-size:13px;color:#9fb2d4;margin:2px 4px 10px;transform:rotate(-.8deg)}\ninput{width:100%;padding:15px;border-radius:15px;border:0;background:#0a1328;color:#fff;font-size:15px;\nbox-shadow:inset 0 4px 8px rgba(0,0,0,.65),inset 0 -1px 0 rgba(255,255,255,.08),0 1px 0 rgba(255,255,255,.07)}\n.btn{display:block;width:100%;margin-top:12px;padding:15px;border:0;border-radius:16px;font-size:18px;font-weight:900;text-align:center;color:#04210f;\nbackground:linear-gradient(180deg,#7df2a9,#22c55e 55%,#16a34a);box-shadow:0 7px 0 #0d6b32,0 14px 22px rgba(0,0,0,.45),inset 0 2px 0 rgba(255,255,255,.6);text-shadow:0 1px 0 rgba(255,255,255,.4)}\n.btn.alt{color:#dbe6fa;background:linear-gradient(180deg,#26406e,#1a2d52);box-shadow:0 6px 0 #0c1731,0 12px 20px rgba(0,0,0,.4),inset 0 2px 0 rgba(255,255,255,.18);text-shadow:none;font-weight:700}\n.seg{display:flex;gap:10px;margin-top:12px}.seg div{flex:1;text-align:center;padding:11px;border-radius:14px;font-size:14px;color:#9fb2d4;background:linear-gradient(#1c3058,#14233f);box-shadow:0 4px 0 #0a1429,inset 0 1px 0 rgba(255,255,255,.14)}\n.seg .on{color:#052414;font-weight:800;background:linear-gradient(#7df2a9,#22c55e);box-shadow:0 4px 0 #0d6b32,inset 0 1px 0 rgba(255,255,255,.6)}\n.chips{display:flex;gap:9px;overflow:hidden;margin:6px 16px 10px}.chips span{white-space:nowrap;border-radius:99px;padding:8px 15px;font-size:13px;color:#c3d1ec;background:linear-gradient(#1c3058,#14233f);box-shadow:0 4px 0 #0a1429,inset 0 1px 0 rgba(255,255,255,.14)}\n.chips .on{color:#052414;font-weight:800;background:linear-gradient(#7df2a9,#22c55e);box-shadow:0 4px 0 #0d6b32,inset 0 1px 0 rgba(255,255,255,.6)}\n.item{display:flex;gap:12px;align-items:center;padding:11px 0;border-bottom:1px solid #1f3258}.item:last-child{border:0}\n.th{width:56px;height:56px;border-radius:15px;display:grid;place-items:center;color:#bfe9ff;font-size:21px;font-weight:900;background:linear-gradient(150deg,#2f5f9a,#16294a);box-shadow:0 5px 0 #0a1429,0 10px 14px rgba(0,0,0,.4),inset 0 2px 0 rgba(255,255,255,.25)}\n.item div.t{flex:1}.item b{display:block;font-size:14px}.item small{color:#8ea3c8;font-size:12px}\n.tabs{position:fixed;bottom:10px;left:12px;right:12px;display:flex;padding:9px 6px;border-radius:24px;background:linear-gradient(#182b50,#0f1c38);box-shadow:0 8px 0 #060b18,0 18px 30px rgba(0,0,0,.55),inset 0 1px 0 rgba(255,255,255,.15)}\n.tabs div{flex:1;text-align:center;font-size:11px;color:#7f93b6}.tabs i{display:block;font-style:normal;font-size:20px;font-weight:900;margin-bottom:2px}.tabs .on{color:#6ee7a0;text-shadow:0 0 10px rgba(34,197,94,.7)}\n.plan{border-radius:22px;padding:16px;margin:16px;background:linear-gradient(165deg,#18284a,#101c36);box-shadow:0 10px 0 -4px #0a1226,0 22px 34px rgba(0,0,0,.5);border:1px solid #243a64}\n.plan.best{border:1.5px solid #34d27b;background:linear-gradient(165deg,#173b3a,#10253a);transform:perspective(700px) rotateX(2deg) scale(1.02);box-shadow:0 12px 0 -4px #08301f,0 26px 40px rgba(0,0,0,.55),0 0 28px rgba(34,197,94,.18)}\n.plan h3{margin:0 0 4px;font-size:18px}.plan .p{font-size:30px;font-weight:900;color:#6ee7a0;text-shadow:0 3px 0 rgba(0,0,0,.4)}\n.plan ul{margin:8px 0 0;padding:0 18px 0 0;color:#cfdaf0;font-size:14px;line-height:1.9}\n.bar{height:10px;border-radius:9px;background:#0a1328;box-shadow:inset 0 3px 5px rgba(0,0,0,.7);margin-top:8px}.bar i{display:block;height:100%;width:60%;border-radius:9px;background:linear-gradient(#7df2a9,#22c55e);box-shadow:0 2px 6px rgba(34,197,94,.6)}\n.step{display:flex;gap:10px;align-items:center;font-size:14px;color:#cfdaf0;margin:10px 0}.step b{width:28px;height:28px;border-radius:50%;display:grid;place-items:center;color:#6ee7a0;font-size:13px;background:linear-gradient(#1c3058,#14233f);box-shadow:0 3px 0 #0a1429,inset 0 1px 0 rgba(255,255,255,.15)}\n.hide{display:none}\n.err{margin-top:10px;font-size:13px;line-height:1.5;color:#ffb4b4}\n.foot{text-align:center;font-size:11px;color:#7f93b6;margin:22px 20px 6px}\n.dl{display:block;margin-top:12px;text-align:center}\n#prev img{width:100%;border-radius:14px;margin-top:12px;box-shadow:0 8px 18px rgba(0,0,0,.5)}\n.empty{color:#8ea3c8;font-size:14px;padding:14px 4px;text-align:center}\n.item a{color:#6ee7a0;font-size:13px;text-decoration:none}\n</style></head><body>\n<div class=\"top\"><div class=\"logo\">7</div><b>7 سيف</b><span class=\"pill\" id=\"pill\">حسابك مجاني</span></div>\n<div id=\"home\" class=\"s\"><h2>الصق اللينك وخلاص</h2><div class=\"card\"><div class=\"note\">فيديو ولا أغنية؟ اختار وانزّل</div>\n<input id=\"u\" placeholder=\"حط اللينك هنا\" inputmode=\"url\" style=\"direction:ltr;text-align:left\">\n<div class=\"seg\"><div id=\"mv\" class=\"on\">فيديو</div><div id=\"ma\">أغنية MP3</div></div>\n<div class=\"btn\" id=\"go\">نزّل</div><div class=\"err\" id=\"err\"></div><div id=\"prev\"></div></div>\n<div class=\"chips\"><span class=\"on\">تيك توك</span><span>انستا</span><span>فيسبوك</span><span>X</span><span>يوتيوب</span></div>\n<div class=\"note\" style=\"margin:0 20px\">يوتيوب أوقات بيفصل، والباقي شغال تمام.</div>\n<div class=\"card\"><b style=\"font-size:14px\">باقيلك النهاردة</b><small id=\"left\" style=\"color:#8ea3c8;display:block;margin-top:4px\"></small><div class=\"bar\"><i id=\"barf\"></i></div></div></div>\n<div id=\"lib\" class=\"s hide\"><h2>حاجاتي</h2><div class=\"card\" id=\"list\"></div></div>\n<div id=\"acc\" class=\"s hide\"><h2>حسابي</h2><div class=\"card\"><div class=\"note\">الحسابات والمزامنة بين الأجهزة جاية قريب. لحد وقتها حاجاتك محفوظة على الجهاز ده بس.</div></div></div>\n<div id=\"sub\" class=\"s hide\"><h2>عايز أكتر؟</h2>\n<div class=\"plan\"><h3>مجاني</h3><div class=\"p\">0 ج</div><ul><li>5 تحميلات في اليوم</li><li>مكتبة على جهازك</li></ul></div>\n<div class=\"plan best\"><h3>بريميوم</h3><div class=\"p\">قريب</div><ul><li>نزّل براحتك من غير حد</li><li>أعلى جودة موجودة</li></ul></div>\n<div class=\"card\"><div class=\"note\">التفعيل هيبقى بتحويل فودافون كاش أو إنستاباي وأنا أفعّله لك بنفسي. السعر هتعرفه أول ما نفتح.</div></div></div>\n<div class=\"foot\">7 سيف · النسخة 0.4.0 · للاستخدام الشخصي، حقوق الفيديو على صاحبه</div>\n<div class=\"tabs\"><div id=\"t1\" class=\"on\" data-s=\"home\"><i>⌂</i>الرئيسية</div><div id=\"t2\" data-s=\"lib\"><i>▤</i>حاجاتي</div><div id=\"t3\" data-s=\"acc\"><i>●</i>حسابي</div><div id=\"t4\" data-s=\"sub\"><i>★</i>بريميوم</div></div>\n<script>\nconst $=id=>document.getElementById(id),API=\"\",LIM=5;let mode=\"video\";\nconst today=()=>new Date().toISOString().slice(0,10);\nconst st=()=>{let d=JSON.parse(localStorage.s7d||\"{}\");if(d.day!==today())d={day:today(),n:0};return d};\nconst lib=()=>JSON.parse(localStorage.s7l||\"[]\");\nfunction paint(){const d=st();$(\"left\").textContent=(d.n>=LIM?\"خلصت النهاردة\":\"فاضلك \"+(LIM-d.n)+\" من \"+LIM);$(\"barf\").style.width=Math.max(0,(LIM-d.n)/LIM*100)+\"%\";\nconst l=lib();$(\"list\").innerHTML=l.length?l.map(x=>'<div class=\"item\"><div class=\"th\">'+(x.m==\"audio\"?\"♪\":\"▶\")+'</div><div class=\"t\"><b>'+x.t.replace(/</g,\"&lt;\")+'</b><small>'+(x.m==\"audio\"?\"MP3\":\"فيديو\")+' · '+x.d+'</small></div><a href=\"'+API+'/api/download?mode='+x.m+'&url='+encodeURIComponent(x.u)+'\">نزّله تاني</a></div>').join(\"\"):'<div class=\"empty\">لسه مفيش حاجة. أول ما تنزّل حاجة هتلاقيها هنا.</div>'}\ndocument.querySelectorAll(\".tabs div\").forEach(t=>t.onclick=()=>{document.querySelectorAll(\".s\").forEach(x=>x.classList.add(\"hide\"));$(t.dataset.s).classList.remove(\"hide\");document.querySelectorAll(\".tabs div\").forEach(x=>x.classList.remove(\"on\"));t.classList.add(\"on\");paint()});\n$(\"mv\").onclick=()=>{mode=\"video\";$(\"mv\").className=\"on\";$(\"ma\").className=\"\"};$(\"ma\").onclick=()=>{mode=\"audio\";$(\"ma\").className=\"on\";$(\"mv\").className=\"\"};\n$(\"go\").onclick=async()=>{const url=$(\"u\").value.trim(),e=$(\"err\");e.textContent=\"\";$(\"prev\").innerHTML=\"\";\nif(!/^https?:\\/\\//.test(url)){e.textContent=\"الصق لينك صح، لازم يبدأ بـ http\";return}\nif(st().n>=LIM){e.textContent=\"خلصت تحميلات النهاردة. تعالى بكرة أو فعّل بريميوم.\";return}\n$(\"go\").textContent=\"ثواني...\";\ntry{const x=await fetch(API+\"/api/info?url=\"+encodeURIComponent(url));const j=await x.json();if(!x.ok)throw new Error(\"اللينك ده مش بيفتح. اتأكد إنه عام مش خاص وجرب تاني.\");\n$(\"prev\").innerHTML=(j.thumbnail?'<img src=\"'+j.thumbnail+'\" referrerpolicy=\"no-referrer\">':'')+'<div class=\"note\" style=\"margin-top:10px\">'+(j.title||\"\")+'</div><a class=\"btn dl\" id=\"save\" href=\"'+API+'/api/download?mode='+mode+'&url='+encodeURIComponent(url)+'\">'+(mode==\"audio\"?\"حمّل MP3\":\"احفظ الفيديو\")+'</a>';\n$(\"save\").onclick=()=>{const d=st();d.n++;localStorage.s7d=JSON.stringify(d);const l=lib();l.unshift({t:j.title||\"بدون اسم\",u:url,m:mode,d:new Date().toLocaleDateString(\"ar-EG\")});localStorage.s7l=JSON.stringify(l.slice(0,50));setTimeout(paint,300)}\n}catch(er){e.textContent=er.message.includes(\"Failed\")?\"النت واقع أو السيرفر لسه صاحي، جرب كمان شوية.\":er.message}\n$(\"go\").textContent=\"نزّل\"};\npaint();if('serviceWorker'in navigator)navigator.serviceWorker.register('sw.js');\n</script></body></html>", "icon.svg": "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 100 100\"><rect width=\"100\" height=\"100\" rx=\"22\" fill=\"#0f172a\"/><path d=\"M50 18v44M32 46l18 18 18-18M28 80h44\" stroke=\"#22c55e\" stroke-width=\"9\" fill=\"none\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/></svg>\n", "sw.js": "self.addEventListener('fetch',()=>{});\n", "manifest.json": "{\"name\":\"7 سيف\",\"short_name\":\"7 سيف\",\"start_url\":\".\",\"display\":\"standalone\",\"background_color\":\"#0f172a\",\"theme_color\":\"#0f172a\",\"icons\":[{\"src\":\"icon.svg\",\"sizes\":\"any\",\"type\":\"image/svg+xml\"}]}\n"}

MT={"index.html":"text/html","manifest.json":"application/manifest+json","icon.svg":"image/svg+xml","sw.js":"application/javascript"}
@app.get("/")
def home():
    return HTMLResponse(FILES["index.html"])
@app.get("/{name}")
def asset(name: str):
    if name in FILES:
        return Response(FILES[name], media_type=MT[name])
    raise HTTPException(404)
