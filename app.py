import re, os, shutil, tempfile, urllib.parse, asyncio
from fastapi import FastAPI, HTTPException, Body, Header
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
def download(url: str, mode: str = "video", q: int = 0, d: str = ""):
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "bad url")
    _r = _dev(d)
    if _r and _r[3]:
        raise HTTPException(403, "الجهاز ده موقوف. كلم الدعم.")
    if _r and not _prem(_r) and not _take(_r[0]):
        _log(d, "limit", url, _plat(url))
        raise HTTPException(429, "خلصت تحميلات النهارده. فعّل بريميوم وفك الحد")
    td = tempfile.mkdtemp()
    o = {"quiet": True, "noplaylist": True, "outtmpl": td + "/%(id)s.%(ext)s", "js_runtimes": {"node": {}},
         "socket_timeout": 20, "max_filesize": 300 * 1024 * 1024}
    if mode == "audio":
        o["format"] = "bestaudio/best"
        o["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    else:
        h = f"[height<={q}]" if q else ""
        o["format"] = f"best{h}[format_id!*=download][ext=mp4]/best{h}[ext=mp4]/best{h}/best"
    try:
        with yt_dlp.YoutubeDL(o) as y:
            i = y.extract_info(url, download=True)
        f = sorted(os.listdir(td))[0]
    except Exception as e:
        shutil.rmtree(td, ignore_errors=True)
        _log(d, "fail", url, _plat(url), str(e)[:300])
        raise HTTPException(422, "تعذر التحميل: " + str(e)[:150])
    path = os.path.join(td, f)
    ext = f.rsplit(".", 1)[-1]
    name = re.sub(r"[^\w\-]+", "_", i.get("title") or "video")[:60] + "." + ext
    _log(d, "download", url, _plat(url), mode + (" " + str(q) if q else ""))
    return FileResponse(path, filename=name, background=BackgroundTask(shutil.rmtree, td, True))

# ---------------- devices, codes, admin (Neon Postgres) ----------------
import hashlib as _hl, secrets as _sec, datetime as _dt
DB = os.environ.get("DATABASE_URL", "")
for _junk in ("&channel_binding=require", "?channel_binding=require"):
    DB = DB.replace(_junk, "")
ADMIN = os.environ.get("ADMIN_KEY", "")
FREE_LIMIT = int(os.environ.get("FREE_LIMIT", "5"))

_SCHEMA = """
create table if not exists devices(id text primary key, created timestamptz default now(), last_seen timestamptz default now(),
  plan text not null default 'free', until timestamptz, note text, ua text, blocked bool not null default false);
create table if not exists codes(code text primary key, days int not null default 30, created timestamptz default now(),
  used_by text, used_at timestamptz, note text);
create table if not exists events(id bigserial primary key, device text, kind text, url text, platform text, msg text,
  ts timestamptz default now());
create table if not exists settings(key text primary key, value text);
drop table if exists dl;
create table if not exists dls(device text not null, day date not null, n int not null default 0, primary key(device,day));
create table if not exists blocked(id bigserial primary key, kind text, value text, ts timestamptz default now());
"""

def _db():
    import psycopg
    return psycopg.connect(DB, autocommit=True)

try:
    if DB:
        with _db() as _c:
            _c.execute(_SCHEMA)
except Exception as _e:
    print("db init failed:", _e)

_DEFAULTS = {"banner": "", "price": "قريب", "free_limit": "5", "sub_note": "التفعيل بتحويل فودافون كاش أو إنستاباي، وأبعتلك كود التفعيل.", "vcash": "", "instapay": "", "pay_note": "حوّل المبلغ وابعت صورة التحويل على واتساب عشان أفعّلك."}

def _settings():
    out = dict(_DEFAULTS)
    try:
        with _db() as c:
            cur = c.execute("select key,value from settings")
            for k, v in cur.fetchall():
                if k in out:
                    out[k] = v or ""
    except Exception:
        pass
    return out

def _log(dev, kind, url="", platform="", msg=""):
    try:
        with _db() as c:
            cur = c.execute("insert into events(device,kind,url,platform,msg) values(%s,%s,%s,%s,%s)",
                      (dev, kind, url[:500], platform[:40], msg[:400]))
    except Exception:
        pass

def _plat(url):
    m = re.search(r"https?://([^/]+)", url or "")
    h = (m.group(1) if m else "").lower()
    for k, v in (("tiktok", "tiktok"), ("instagram", "instagram"), ("facebook", "facebook"), ("fb.watch", "facebook"),
                 ("youtu", "youtube"), ("twitter", "x"), ("x.com", "x"), ("snapchat", "snapchat"), ("pinterest", "pinterest")):
        if k in h:
            return v
    return h[:40] or "other"

def _dev(did, ua=""):
    if not did or not DB:
        return None
    did = did.strip()[:64]
    try:
        with _db() as c:
            cur = c.execute("""insert into devices(id,ua) values(%s,%s)
                         on conflict(id) do update set last_seen=now(), ua=coalesce(nullif(devices.ua,''), excluded.ua)
                         returning id,plan,until,blocked,created""", (did, (ua or "")[:300]))
            return cur.fetchone()
    except Exception:
        return None

def _prem(row):
    if not row:
        return False
    plan, until = row[1], row[2]
    if plan != "premium":
        return False
    return until is None or until > _dt.datetime.now(_dt.timezone.utc)

def _left(did):
    try:
        with _db() as c:
            cur = c.execute("select n from dls where device=%s and day=current_date", (did,))
            r = cur.fetchone()
            return max(0, _limit() - (r[0] if r else 0))
    except Exception:
        return _limit()

def _limit():
    try:
        return int(_settings().get("free_limit") or 5)
    except Exception:
        return FREE_LIMIT

def _take(did):
    try:
        with _db() as c:
            cur = c.execute("""insert into dls(device,day,n) values(%s,current_date,1)
                         on conflict(device,day) do update set n=dls.n+1
                         where dls.n < %s returning n""", (did, _limit()))
            return cur.fetchone() is not None
    except Exception:
        return True

@app.get("/api/config")
def config():
    s = _settings()
    return {"banner": s.get("banner", ""), "price": s.get("price", ""), "free_limit": _limit(), "sub_note": s.get("sub_note", ""), "vcash": s.get("vcash", ""), "instapay": s.get("instapay", ""), "pay_note": s.get("pay_note", "")}

@app.get("/api/me")
def me(d: str = "", ua: str = ""):
    row = _dev(d, ua)
    if not row:
        raise HTTPException(401, "معرف الجهاز مش متسجل")
    if row[3]:
        return {"device": row[0], "blocked": True, "premium": False, "until": None, "left": 0, "limit": _limit()}
    return {"device": row[0], "blocked": False, "premium": _prem(row),
            "until": row[2].isoformat() if row[2] else None, "left": _left(row[0]), "limit": _limit()}

@app.post("/api/activate")
def activate(body: dict = Body(...)):
    dev = (body.get("device") or "").strip()[:64]
    code = (body.get("code") or "").strip().upper()
    if not dev or not code:
        raise HTTPException(400, "الكود مش تمام")
    try:
        with _db() as c:
            cur = c.execute("select days, used_by from codes where code=%s", (code,))
            r = cur.fetchone()
            if not r:
                raise HTTPException(404, "الكود ده مش موجود، راجع اللي بعتهولك")
            if r[1] and r[1] != dev:
                raise HTTPException(409, "الكود ده مستخدم على جهاز تاني")
            cur = c.execute("update codes set used_by=%s, used_at=coalesce(used_at, now()) where code=%s", (dev, code))
            cur = c.execute("""insert into devices(id) values(%s) on conflict(id) do nothing""", (dev,))
            cur = c.execute("""update devices set plan='premium',
                         until=greatest(coalesce(until, now()), now()) + make_interval(days=>%s)
                         where id=%s returning until""", (r[0], dev))
            until = cur.fetchone()[0]
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "السيرفر مشغول، جرب تاني")
    _log(dev, "activate", "", "", code)
    return {"ok": True, "until": until.isoformat(), "days": r[0]}

@app.post("/api/log")
def log(body: dict = Body(...)):
    _log((body.get("device") or "")[:64], (body.get("kind") or "note")[:30],
         (body.get("url") or ""), _plat(body.get("url") or ""), (body.get("msg") or ""))
    return {"ok": True}


# ---------------- admin brute-force guard ----------------
import time as _time
from fastapi import Request as _Req
from fastapi.responses import JSONResponse as _JR

_TRIES = {}
_GLOBAL = {"n": 0, "until": 0.0}
_WINDOW = 900
_MAX_IP = 5
_WINDOW = 900

@app.middleware("http")
async def _admin_guard(request: _Req, call_next):
    path = request.url.path
    if path.startswith("/api/admin"):
        now = _time.time()
        _xf = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        ip = _xf or (request.client.host if request.client else "?")
        rec = _TRIES.get(ip)
        if rec and rec[1] > now:
            return _JR({"detail": "محاولات كتير غلط من الشبكة دي. استنى ربع ساعة."}, status_code=429)
        key = request.headers.get("x-admin-key", "")
        if not _adm(key):
            n = (rec[0] if rec else 0) + 1
            _TRIES[ip] = [n, (now + _WINDOW) if n >= _MAX_IP else 0]
            try:
                await asyncio.sleep(min(0.4 * (2 ** (n - 1)), 4.0))
            except Exception:
                pass
            return _JR({"detail": "مفتاح الأدمن غلط"}, status_code=401)
        _TRIES.pop(ip, None)
    return await call_next(request)

# ---------------- admin ----------------
def _adm(k):
    if not k:
        return False

    try:
        with _db() as c:
            _r = c.execute("select value from settings where key='admin_key'").fetchone()
        dk = (_r[0] if _r else "") or ""
    except Exception:
        dk = ""
    if dk:
        return _sec.compare_digest(k, dk)
    return bool(ADMIN) and _sec.compare_digest(k, ADMIN)

@app.get("/api/admin/overview")
def a_overview(x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    out = {}
    with _db() as c:
        cur = c.execute("select count(*) from devices"); out["devices"] = cur.fetchone()[0]
        cur = c.execute("select count(*) from devices where plan='premium' and (until is null or until>now())"); out["premium"] = cur.fetchone()[0]
        cur = c.execute("select count(*) from devices where blocked"); out["blocked"] = cur.fetchone()[0]
        cur = c.execute("select count(*) from codes where used_by is null"); out["codes_free"] = cur.fetchone()[0]
        cur = c.execute("select count(*) from events where kind='download' and ts>current_date"); out["dl_today"] = cur.fetchone()[0]
        cur = c.execute("select count(*) from events where kind='download' and ts>now()-interval '7 days'"); out["dl_week"] = cur.fetchone()[0]
        cur = c.execute("select count(*) from events where kind in ('error','fail') and ts>now()-interval '24 hours'"); out["err_24h"] = cur.fetchone()[0]
        cur = c.execute("select count(*) from devices where last_seen>now()-interval '24 hours'"); out["active_24h"] = cur.fetchone()[0]
    return out

@app.get("/api/admin/devices")
def a_devices(q: str = "", x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    with _db() as c:
        if q:
            cur = c.execute("""select d.id,d.plan,d.until,d.created,d.last_seen,d.blocked,
                         (select count(*) from events e where e.device=d.id and e.kind='download') dl
                         from devices d where d.id ilike %s order by d.last_seen desc limit 200""", ("%" + q + "%",))
        else:
            cur = c.execute("""select d.id,d.plan,d.until,d.created,d.last_seen,d.blocked,
                         (select count(*) from events e where e.device=d.id and e.kind='download') dl
                         from devices d order by d.last_seen desc limit 200""")
        rows = cur.fetchall()
    return {"devices": [{"id": r[0], "plan": r[1], "until": r[2].isoformat() if r[2] else None,
                         "created": r[3].isoformat() if r[3] else None, "last_seen": r[4].isoformat() if r[4] else None,
                         "blocked": r[5], "downloads": r[6]} for r in rows]}

@app.post("/api/admin/device")
def a_device(body: dict = Body(...), x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    dev = (body.get("id") or "").strip()[:64]
    act = body.get("action")
    with _db() as c:
        if act == "stop":
            cur = c.execute("update devices set plan='free', until=null where id=%s", (dev,))
        elif act == "grant":
            days = int(body.get("days") or 30)
            cur = c.execute("update devices set plan='premium', until=greatest(coalesce(until,now()),now())+make_interval(days=>%s) where id=%s", (days, dev))
        elif act == "block":
            cur = c.execute("update devices set blocked=%s where id=%s", (bool(body.get("on")), dev))
        elif act == "delete":
            cur = c.execute("delete from devices where id=%s", (dev,))
        else:
            raise HTTPException(400, "action غير معروف")
    return {"ok": True}

@app.get("/api/admin/codes")
def a_codes(x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    with _db() as c:
        cur = c.execute("select code,days,created,used_by,used_at,note from codes order by created desc limit 300")
        rows = cur.fetchall()
    return {"codes": [{"code": r[0], "days": r[1], "created": r[2].isoformat() if r[2] else None,
                       "used_by": r[3], "used_at": r[4].isoformat() if r[4] else None, "note": r[5]} for r in rows]}

@app.post("/api/admin/codes")
def a_new_codes(body: dict = Body(...), x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    days = int(body.get("days") or 30)
    n = max(1, min(50, int(body.get("count") or 1)))
    note = (body.get("note") or "")[:100]
    made = []
    alphabet = "ACDEFGHJKLMNPQRTUVWXY3456789"
    with _db() as c:
        for _ in range(n):
            for _try in range(6):
                code = "S7-" + "".join(_sec.choice(alphabet) for _ in range(4)) + "-" + "".join(_sec.choice(alphabet) for _ in range(4))
                try:
                    cur = c.execute("insert into codes(code,days,note) values(%s,%s,%s)", (code, days, note))
                    made.append(code)
                    break
                except Exception:
                    continue
    return {"codes": made, "days": days}

@app.post("/api/admin/code_del")
def a_code_del(body: dict = Body(...), x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    with _db() as c:
        cur = c.execute("delete from codes where code=%s", ((body.get("code") or "").strip().upper(),))
    return {"ok": True}

@app.get("/api/admin/stats")
def a_stats(days: int = 14, x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    days = max(1, min(90, days))
    with _db() as c:
        cur = c.execute("""select to_char(d::date,'YYYY-MM-DD'), count(e.id) from generate_series(current_date-(%s::int-1), current_date, interval '1 day') d
                     left join events e on e.ts::date=d::date and e.kind='download' group by 1 order by 1""", (days,))
        by_day = [{"day": r[0], "n": r[1]} for r in cur.fetchall()]
        cur = c.execute("""select coalesce(platform,'other'), count(*) from events where kind='download'
                     and ts>current_date-(%s::int-1) group by 1 order by 2 desc limit 12""", (days,))
        by_plat = [{"platform": r[0], "n": r[1]} for r in cur.fetchall()]
        cur = c.execute("""select coalesce(url,''), count(*) from events where kind='download'
                     and ts>current_date-(%s::int-1) group by 1 order by 2 desc limit 15""", (days,))
        top = [{"url": r[0], "n": r[1]} for r in cur.fetchall()]
        cur = c.execute("""select kind,count(*) from events where kind<>'download' and ts>now()-interval '7 days' group by 1 order by 2 desc""")
        kinds = [{"kind": r[0], "n": r[1]} for r in cur.fetchall()]
    return {"by_day": by_day, "by_platform": by_plat, "top_links": top, "kinds": kinds}

@app.get("/api/admin/events")
def a_events(kind: str = "", limit: int = 100, x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    limit = max(1, min(300, limit))
    with _db() as c:
        if kind:
            cur = c.execute("select ts,device,kind,platform,url,msg from events where kind=%s order by ts desc limit %s", (kind, limit))
        else:
            cur = c.execute("select ts,device,kind,platform,url,msg from events order by ts desc limit %s", (limit,))
        rows = cur.fetchall()
    return {"events": [{"ts": r[0].isoformat(), "device": r[1], "kind": r[2], "platform": r[3], "url": r[4], "msg": r[5]} for r in rows]}

APK_PATH = os.path.join(tempfile.gettempdir(), "app.apk")

@app.post("/api/admin/apk")
def a_apk(body: dict = Body(...), x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    import base64, io, zipfile
    raw = base64.b64decode((body.get("b64") or ""))
    if len(raw) < 50000:
        raise HTTPException(400, "الملف صغير")
    if raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".apk")]
            if not names:
                raise HTTPException(400, "مفيش apk جوه الملف")
            raw = z.read(names[0])
    with open(APK_PATH, "wb") as f:
        f.write(raw)
    return {"ok": True, "bytes": len(raw)}

@app.get("/.well-known/assetlinks.json")
def g_assetlinks():
    return _JR([{"relation": ["delegate_permission/common.handle_all_urls"], "target": {"namespace": "android_app", "package_name": "com.save7.app", "sha256_cert_fingerprints": ["34:9A:81:8C:4C:58:93:47:F5:5D:13:3E:1E:9E:A4:C2:25:5A:19:F9:8B:3D:2A:1A:CB:EB:BA:08:89:23:EC:85"]}}])

@app.get("/app.apk")
def g_apk():
    if not os.path.exists(APK_PATH):
        raise HTTPException(404, "مفيش ملف")
    return FileResponse(APK_PATH, media_type="application/vnd.android.package-archive", filename="7save.apk")

@app.post("/api/admin/setkey")
def a_setkey(body: dict = Body(...), x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    nk = (body.get("key") or "").strip()
    if len(nk) < 3:
        raise HTTPException(400, "المفتاح قصير")
    with _db() as c:
        c.execute("insert into settings(key,value) values('admin_key',%s) on conflict(key) do update set value=%s", (nk, nk))
    return {"ok": True}

@app.get("/api/admin/settings")
def a_get_settings(x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    return _settings()

@app.post("/api/admin/settings")
def a_set_settings(body: dict = Body(...), x_admin_key: str = Header(default="")):
    if not _adm(x_admin_key):
        raise HTTPException(401, "مفتاح الأدمن غلط")
    with _db() as c:
        for k in _DEFAULTS:
            if k in body:
                cur = c.execute("insert into settings(key,value) values(%s,%s) on conflict(key) do update set value=excluded.value",
                          (k, str(body[k])[:400]))
    return _settings()

@app.get("/api/health")
def health():
    ok = False
    err = ""
    try:
        with _db() as c:
            cur = c.execute("select 1")
            ok = cur.fetchone() is not None
    except Exception as e:
        err = (type(e).__name__ + ": " + str(e))[:220]
    return {"db": ok, "admin_key": bool(ADMIN), "free_limit": FREE_LIMIT, "err": err}

import base64
FILES={}
FILES["index.html"]="<!doctype html><html lang=\"ar\" dir=\"rtl\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>7 سيف</title><link rel=\"manifest\" href=\"manifest.json\"><link rel=\"apple-touch-icon\" href=\"icon-180.png\"><meta name=\"apple-mobile-web-app-capable\" content=\"yes\"><meta name=\"apple-mobile-web-app-status-bar-style\" content=\"black-translucent\"><meta name=\"apple-mobile-web-app-title\" content=\"7 سيف\"><meta name=\"mobile-web-app-capable\" content=\"yes\"><meta name=\"theme-color\" content=\"#0d1a33\"><style>\n*{box-sizing:border-box}\nbody{margin:0;font-family:system-ui,Tahoma,sans-serif;color:#eaf0fb;padding-bottom:130px;min-height:100vh;\nbackground:radial-gradient(120% 60% at 50% -10%,#1d3a6b 0%,#0d1a33 45%,#070d1b 100%) fixed}\n.top{display:flex;align-items:center;gap:10px;padding:16px 18px}\n.logo{width:42px;height:42px;border-radius:14px;display:grid;place-items:center;font-weight:900;color:#052414;font-size:22px;\nbackground:linear-gradient(160deg,#6ee7a0,#22c55e 55%,#0ea5e9);box-shadow:0 6px 0 #0f7a3a,0 12px 20px rgba(0,0,0,.45),inset 0 2px 0 rgba(255,255,255,.55);transform:rotate(-4deg)}\n.top b{font-size:20px;flex:1;text-shadow:0 2px 0 rgba(0,0,0,.4)}\n.pill{font-size:12px;padding:6px 12px;border-radius:99px;color:#b9c8e3;background:linear-gradient(#1a2c50,#12203d);box-shadow:0 3px 0 #0a1429,inset 0 1px 0 rgba(255,255,255,.12)}\nh2{font-size:22px;margin:8px 18px 14px;text-shadow:0 3px 0 rgba(0,0,0,.45);transform:rotate(-.6deg)}\n.card{margin:14px 16px;border-radius:22px;padding:16px;background:linear-gradient(165deg,#18284a,#101c36);\nbox-shadow:0 1px 0 rgba(255,255,255,.1) inset,0 10px 0 -4px #0a1226,0 22px 34px rgba(0,0,0,.5);border:1px solid #243a64}\n.note{font-size:13px;color:#9fb2d4;margin:2px 4px 10px;transform:rotate(-.8deg)}\ninput{width:100%;padding:15px;border-radius:15px;border:0;background:#0a1328;color:#fff;font-size:15px;\nbox-shadow:inset 0 4px 8px rgba(0,0,0,.65),inset 0 -1px 0 rgba(255,255,255,.08),0 1px 0 rgba(255,255,255,.07)}\n.btn{display:block;width:100%;margin-top:12px;padding:15px;border:0;border-radius:16px;font-size:18px;font-weight:900;text-align:center;color:#04210f;\nbackground:linear-gradient(180deg,#7df2a9,#22c55e 55%,#16a34a);box-shadow:0 7px 0 #0d6b32,0 14px 22px rgba(0,0,0,.45),inset 0 2px 0 rgba(255,255,255,.6);text-shadow:0 1px 0 rgba(255,255,255,.4)}\n.btn.alt{color:#dbe6fa;background:linear-gradient(180deg,#26406e,#1a2d52);box-shadow:0 6px 0 #0c1731,0 12px 20px rgba(0,0,0,.4),inset 0 2px 0 rgba(255,255,255,.18);text-shadow:none;font-weight:700}\n.seg{display:flex;gap:10px;margin-top:12px}.seg div{flex:1;text-align:center;padding:11px;border-radius:14px;font-size:14px;color:#9fb2d4;background:linear-gradient(#1c3058,#14233f);box-shadow:0 4px 0 #0a1429,inset 0 1px 0 rgba(255,255,255,.14)}\n.seg .on{color:#052414;font-weight:800;background:linear-gradient(#7df2a9,#22c55e);box-shadow:0 4px 0 #0d6b32,inset 0 1px 0 rgba(255,255,255,.6)}\n.chips{display:flex;gap:9px;overflow:hidden;margin:6px 16px 10px}.chips span{white-space:nowrap;border-radius:99px;padding:8px 15px;font-size:13px;color:#c3d1ec;background:linear-gradient(#1c3058,#14233f);box-shadow:0 4px 0 #0a1429,inset 0 1px 0 rgba(255,255,255,.14)}\n.chips .on{color:#052414;font-weight:800;background:linear-gradient(#7df2a9,#22c55e);box-shadow:0 4px 0 #0d6b32,inset 0 1px 0 rgba(255,255,255,.6)}\n.item{display:flex;gap:12px;align-items:center;padding:11px 0;border-bottom:1px solid #1f3258}.item:last-child{border:0}\n.th{width:56px;height:56px;border-radius:15px;display:grid;place-items:center;color:#bfe9ff;font-size:21px;font-weight:900;background:linear-gradient(150deg,#2f5f9a,#16294a);box-shadow:0 5px 0 #0a1429,0 10px 14px rgba(0,0,0,.4),inset 0 2px 0 rgba(255,255,255,.25)}\n.item div.t{flex:1}.item b{display:block;font-size:14px}.item small{color:#8ea3c8;font-size:12px}\n.tabs{position:fixed;bottom:10px;left:12px;right:12px;display:flex;padding:9px 6px;border-radius:24px;background:linear-gradient(#182b50,#0f1c38);box-shadow:0 8px 0 #060b18,0 18px 30px rgba(0,0,0,.55),inset 0 1px 0 rgba(255,255,255,.15)}\n.tabs div{flex:1;text-align:center;font-size:11px;color:#7f93b6}.tabs i{display:block;font-style:normal;font-size:20px;font-weight:900;margin-bottom:2px}.tabs .on{color:#6ee7a0;text-shadow:0 0 10px rgba(34,197,94,.7)}\n.plan{border-radius:22px;padding:16px;margin:16px;background:linear-gradient(165deg,#18284a,#101c36);box-shadow:0 10px 0 -4px #0a1226,0 22px 34px rgba(0,0,0,.5);border:1px solid #243a64}\n.plan.best{border:1.5px solid #34d27b;background:linear-gradient(165deg,#173b3a,#10253a);transform:perspective(700px) rotateX(2deg) scale(1.02);box-shadow:0 12px 0 -4px #08301f,0 26px 40px rgba(0,0,0,.55),0 0 28px rgba(34,197,94,.18)}\n.plan h3{margin:0 0 4px;font-size:18px}.plan .p{font-size:30px;font-weight:900;color:#6ee7a0;text-shadow:0 3px 0 rgba(0,0,0,.4)}\n.plan ul{margin:8px 0 0;padding:0 18px 0 0;color:#cfdaf0;font-size:14px;line-height:1.9}\n.bar{height:10px;border-radius:9px;background:#0a1328;box-shadow:inset 0 3px 5px rgba(0,0,0,.7);margin-top:8px}.bar i{display:block;height:100%;width:60%;border-radius:9px;background:linear-gradient(#7df2a9,#22c55e);box-shadow:0 2px 6px rgba(34,197,94,.6)}\n.step{display:flex;gap:10px;align-items:center;font-size:14px;color:#cfdaf0;margin:10px 0}.step b{width:28px;height:28px;border-radius:50%;display:grid;place-items:center;color:#6ee7a0;font-size:13px;background:linear-gradient(#1c3058,#14233f);box-shadow:0 3px 0 #0a1429,inset 0 1px 0 rgba(255,255,255,.15)}\n.hide{display:none}\n.err{margin-top:10px;font-size:13px;line-height:1.5;color:#ffb4b4}\n.foot{text-align:center;font-size:11px;color:#7f93b6;margin:22px 20px 6px}\n.dl{display:block;margin-top:12px;text-align:center}\n#prev img{width:100%;border-radius:14px;margin-top:12px;box-shadow:0 8px 18px rgba(0,0,0,.5)}\n.empty{color:#8ea3c8;font-size:14px;padding:14px 4px;text-align:center}\n.item a{color:#6ee7a0;font-size:13px;text-decoration:none}\nbody.light{background:#f1ede4;color:#26211c}\nbody.light .card,body.light .plan{background:#fffdf8;border-color:#ddd3c3;box-shadow:0 8px 0 -4px #d6ccba,0 16px 24px rgba(0,0,0,.12)}\nbody.light .tabs{background:#fffdf8;box-shadow:0 6px 0 #d6ccba,0 14px 24px rgba(0,0,0,.15)}\nbody.light .note,body.light small,body.light .foot,body.light .item small{color:#7a6f61}\nbody.light input,body.light textarea{background:#fff;color:#26211c}\nbody.light .pill,body.light .seg div,body.light .chips span{background:#efe8da;color:#4a4036;box-shadow:0 3px 0 #d6ccba}\nbody.light .top b,body.light h2{text-shadow:none}\ntextarea{width:100%;min-height:78px;padding:13px;border-radius:15px;border:0;background:#0a1328;color:#fff;font-size:14px;direction:ltr;text-align:left;box-shadow:inset 0 4px 8px rgba(0,0,0,.65)}\nselect{width:100%;padding:12px;border-radius:13px;border:0;background:#14233f;color:inherit;margin-top:10px;font-size:14px}\nvideo,audio{width:100%;margin-top:12px;border-radius:14px}\n.sm{display:inline-block;margin:8px 0 0 8px;padding:8px 14px;border-radius:12px;font-size:13px;font-weight:700;background:linear-gradient(#26406e,#1a2d52);color:#dbe6fa;box-shadow:0 3px 0 #0c1731}\ninput[type=file].fi{display:none}\n.pick{display:block;margin-top:10px;padding:13px;border-radius:14px;text-align:center;font-weight:700;color:#dbe6fa;background:linear-gradient(#26406e,#1a2d52);box-shadow:0 4px 0 #0c1731,inset 0 1px 0 rgba(255,255,255,.14)}\nbody.light .pick{background:#efe8da;color:#4a4036;box-shadow:0 4px 0 #d6ccba}\n</style></head><body>\n<div class=\"top\"><div class=\"logo\">7</div><b>7 سيف</b><span class=\"pill\" id=\"pill\">حسابك مجاني</span></div>\n<div id=\"banner\" class=\"hide\" style=\"margin:10px 16px;padding:11px 14px;border-radius:14px;font-size:13px;background:linear-gradient(#2a4a1f,#1d3316);color:#c9f5b0;border:1px solid #3d6b2a\"></div>\n<div id=\"home\" class=\"s\"><h2>الصق اللينك وخلاص</h2><div class=\"card\"><div class=\"note\">فيديو ولا أغنية؟ اختار وانزّل</div>\n<textarea id=\"u\" placeholder=\"حط اللينك هنا (تقدر تحط كذا لينك، كل واحد في سطر)\"></textarea><select id=\"q\"><option value=\"0\">أعلى جودة</option><option value=\"720\">720</option><option value=\"480\">480</option><option value=\"360\">360 (نت ضعيف)</option></select>\n<div class=\"seg\"><div id=\"mv\" class=\"on\">فيديو</div><div id=\"ma\">أغنية MP3</div></div>\n<div class=\"btn\" id=\"go\">نزّل</div><div class=\"err\" id=\"err\"></div><div id=\"prev\"></div></div>\n<div class=\"chips\"><span class=\"on\">تيك توك</span><span>انستا</span><span>فيسبوك</span><span>X</span><span>يوتيوب</span></div>\n<div class=\"note\" style=\"margin:0 20px\">يوتيوب أوقات بيفصل، والباقي شغال تمام.</div>\n<div class=\"card\"><b style=\"font-size:14px\">باقيلك النهاردة</b><small id=\"left\" style=\"color:#8ea3c8;display:block;margin-top:4px\"></small><div class=\"bar\"><i id=\"barf\"></i></div></div></div>\n<div id=\"lib\" class=\"s hide\"><h2>حاجاتي</h2><div class=\"chips\" id=\"flt\"><span class=\"on\" data-f=\"all\">الكل</span><span data-f=\"video\">فيديو</span><span data-f=\"audio\">صوت</span></div><div class=\"card\" id=\"list\"></div><div class=\"card\"><div class=\"note\">سمّي مجلد وحط فيه الحاجات من زر «مجلد» جنب كل ملف.</div><input id=\"fn\" placeholder=\"اسم مجلد جديد\"><div class=\"btn alt\" id=\"addf\" style=\"margin-top:10px;display:block;padding:13px;border-radius:14px;background:linear-gradient(#26406e,#1a2d52);color:#dbe6fa;text-align:center;font-weight:700\">+ مجلد</div></div></div>\n<div id=\"tools\" class=\"s hide\"><h2>أدوات</h2>\n<div class=\"card\"><b style=\"font-size:14px\">شغّل ملف من جهازك</b><div class=\"note\">فيديو أو صوت. السرعة والمكان اللي وقفت عنده بيتحفظوا.</div><input type=\"file\" id=\"pf\" accept=\"video/*,audio/*\" class=\"fi\"><label for=\"pf\" class=\"pick\" id=\"pfl\">اختار ملف من جهازك</label><div id=\"pl\"></div>\n<span class=\"sm\" data-sp=\"0.75\">0.75x</span><span class=\"sm\" data-sp=\"1\">1x</span><span class=\"sm\" data-sp=\"1.5\">1.5x</span><span class=\"sm\" data-sp=\"2\">2x</span></div>\n<div class=\"card\"><b style=\"font-size:14px\">صور لـ PDF</b><div class=\"note\">اختار صور JPG أو PNG وهتتحول PDF على جهازك، مفيش حاجة بتترفع.</div><input type=\"file\" id=\"ip\" accept=\"image/*\" multiple class=\"fi\"><label for=\"ip\" class=\"pick\" id=\"ipl\">اختار صور</label><div class=\"btn\" id=\"mkpdf\">اعمل PDF</div><div class=\"err\" id=\"perr\"></div></div>\n<div class=\"card\"><b style=\"font-size:14px\">شكل التطبيق</b><div class=\"seg\"><div id=\"thd\" class=\"on\">غامق</div><div id=\"thl\">فاتح</div></div></div></div>\n<div id=\"acc\" class=\"s hide\"><h2>حسابي</h2><div class=\"card\"><b style=\"font-size:15px\" id=\"devstat\">بيتحمّل...</b><div class=\"note\" id=\"devleft\" style=\"margin-top:6px\"></div><div class=\"note\" style=\"margin-top:10px;color:#8ea3c8\">معرف الجهاز: <span id=\"devid\" style=\"direction:ltr;display:inline-block\"></span></div></div><div class=\"card\"><b style=\"font-size:14px\">عندك كود تفعيل؟</b><div class=\"note\">الكود بيتبعت بعد ما تحوّل فودافون كاش أو إنستاباي، وبيتقفل على الجهاز ده.</div><input id=\"acode\" placeholder=\"S7-XXXX-XXXX\" style=\"direction:ltr;text-align:left;text-transform:uppercase\" autocomplete=\"off\"><div class=\"btn\" id=\"actcode\">فعّل الكود</div><div class=\"err\" id=\"aerr\"></div></div></div>\n<div id=\"sub\" class=\"s hide\"><h2>عايز أكتر؟</h2>\n<div class=\"plan\"><h3>مجاني</h3><div class=\"p\">0 ج</div><ul><li>5 تحميلات في اليوم</li><li>مكتبة على جهازك</li></ul></div>\n<div class=\"plan best\"><h3>بريميوم</h3><div class=\"p\" id=\"subprice\">قريب</div><ul><li>نزّل براحتك من غير حد</li><li>أعلى جودة موجودة</li></ul></div>\n<div class=\"card\" id=\"paybox\" style=\"display:none\"><b style=\"font-size:14px\">الدفع</b><div class=\"note\" id=\"pnote\"></div><div class=\"item\"><div class=\"t\"><b>فودافون كاش</b><small id=\"pvc\" style=\"direction:ltr;display:block;font-size:13px;color:#6ee7a0\"></small></div><a href=\"#\" data-cp=\"vc\">نسخ</a></div><div class=\"item\"><div class=\"t\"><b>إنستاباي</b><small id=\"pip\" style=\"direction:ltr;display:block;font-size:13px;color:#6ee7a0\"></small></div><a href=\"#\" data-cp=\"ip\">نسخ</a></div></div>\n<div class=\"card\"><b style=\"font-size:14px\">وصلك كود التفعيل؟</b><div class=\"note\">دخّله من تبويب «حسابي» ← خانة «عندك كود تفعيل؟» واضغط «فعّل الكود».</div><div class=\"btn alt\" id=\"gotocode\">افتح خانة الكود</div></div>\n<div class=\"card\"><div class=\"note\" id=\"subnote\">التفعيل بتحويل فودافون كاش أو إنستاباي، وأبعتلك كود التفعيل.</div><div class=\"note\" id=\"substat\" style=\"margin-top:8px;color:#6ee7a0\"></div></div></div>\n<div class=\"card hide\" id=\"apkcard\"><b style=\"font-size:14px\">تطبيق أندرويد</b><div class=\"note\">نزّل التطبيق على الموبايل مرة واحدة.</div><a class=\"btn\" id=\"apklink\" href=\"/app.apk\">حمّل APK</a></div>\n<div class=\"foot\">7 سيف · النسخة 0.9.2 · للاستخدام الشخصي، حقوق الفيديو على صاحبه</div>\n<div class=\"tabs\"><div id=\"t1\" class=\"on\" data-s=\"home\"><i>⌂</i>الرئيسية</div><div id=\"t2\" data-s=\"lib\"><i>▤</i>حاجاتي</div><div id=\"t5\" data-s=\"tools\"><i>✦</i>أدوات</div><div id=\"t3\" data-s=\"acc\"><i>●</i>حسابي</div><div id=\"t4\" data-s=\"sub\"><i>★</i>بريميوم</div></div>\n<script>\nconst $=id=>document.getElementById(id),API=\"\";let mode=\"video\",flt=\"all\";\nconst today=()=>new Date().toISOString().slice(0,10);\nconst st=()=>{let d=JSON.parse(localStorage.s7d||\"{}\");if(d.day!==today())d={day:today(),n:0};return d};\nconst lib=()=>JSON.parse(localStorage.s7l||\"[]\"),fol=()=>JSON.parse(localStorage.s7f||\"[]\");\nconst esc=t=>String(t).replace(/[<&>]/g,c=>({\"<\":\"&lt;\",\"&\":\"&amp;\",\">\":\"&gt;\"}[c]));\nfunction paint(){const d=st();$(\"left\").textContent=(d.n>=(CFG.free_limit||5)?\"خلصت النهاردة\":\"فاضلك \"+((CFG.free_limit||5)-d.n)+\" من \"+(CFG.free_limit||5));$(\"barf\").style.width=Math.max(0,((CFG.free_limit||5)-d.n)/(CFG.free_limit||5)*100)+\"%\";\nconst l=lib().map((x,i)=>({...x,i})).filter(x=>flt==\"all\"||x.m==flt);\n$(\"list\").innerHTML=l.length?l.map(x=>'<div class=\"item\"><div class=\"th\">'+(x.m==\"audio\"?\"♪\":\"▶\")+'</div><div class=\"t\"><b>'+esc(x.t)+'</b><small>'+(x.m==\"audio\"?\"MP3\":\"فيديو\")+' · '+x.d+(x.f?' · مجلد '+esc(x.f):'')+'</small></div><a href=\"'+API+'/api/download?mode='+x.m+'&q='+(x.q||0)+'&d='+DID()+'&url='+encodeURIComponent(x.u)+'\">تاني</a> <a href=\"#\" data-sh=\"'+x.i+'\">شير</a> <a href=\"#\" data-mv=\"'+x.i+'\">مجلد</a> <a href=\"#\" data-rm=\"'+x.i+'\">مسح</a></div>').join(\"\"):'<div class=\"empty\">لسه مفيش حاجة هنا.</div>'}\ndocument.addEventListener(\"click\",e=>{const a=e.target.closest(\"a[data-sh],a[data-mv],a[data-rm]\");if(!a)return;e.preventDefault();const l=lib();\nif(a.dataset.rm){l.splice(+a.dataset.rm,1)}\nelse if(a.dataset.sh){const x=l[+a.dataset.sh];if(navigator.share)navigator.share({title:x.t,url:x.u}).catch(()=>{});else{navigator.clipboard&&navigator.clipboard.writeText(x.u);alert(\"اللينك اتنسخ\")}return}\nelse{const f=fol();if(!f.length){alert(\"اعمل مجلد الأول\");return}const n=prompt(\"اكتب اسم المجلد: \"+f.join(\"، \"));if(n&&f.includes(n))l[+a.dataset.mv].f=n}\nlocalStorage.s7l=JSON.stringify(l);paint()});\n$(\"flt\").onclick=e=>{if(!e.target.dataset.f)return;flt=e.target.dataset.f;[...$(\"flt\").children].forEach(c=>c.classList.toggle(\"on\",c==e.target));paint()};\n$(\"addf\").onclick=()=>{const n=$(\"fn\").value.trim();if(!n)return;const f=fol();if(!f.includes(n))f.push(n);localStorage.s7f=JSON.stringify(f);$(\"fn\").value=\"\";alert(\"اتعمل مجلد \"+n)};\ndocument.querySelectorAll(\".tabs div\").forEach(t=>t.onclick=()=>{document.querySelectorAll(\".s\").forEach(x=>x.classList.add(\"hide\"));$(t.dataset.s).classList.remove(\"hide\");document.querySelectorAll(\".tabs div\").forEach(x=>x.classList.remove(\"on\"));t.classList.add(\"on\");paint()});\n$(\"mv\").onclick=()=>{mode=\"video\";$(\"mv\").className=\"on\";$(\"ma\").className=\"\"};$(\"ma\").onclick=()=>{mode=\"audio\";$(\"ma\").className=\"on\";$(\"mv\").className=\"\"};\n$(\"go\").onclick=async()=>{const urls=$(\"u\").value.split(/\\s+/).filter(Boolean),e=$(\"err\");e.textContent=\"\";$(\"prev\").innerHTML=\"\";\nif(!urls.length||urls.some(u=>!/^https?:\\/\\//.test(u))){e.textContent=\"الصق لينك صح، لازم يبدأ بـ http\";return}\nif(st().n+urls.length>(CFG.free_limit||5)){e.textContent=\"مش هينفع، باقيلك \"+Math.max(0,(CFG.free_limit||5)-st().n)+\" تحميلات النهاردة.\";return}\n$(\"go\").textContent=\"ثواني...\";const q=$(\"q\").value;\nfor(const url of urls){try{const x=await fetch(API+\"/api/info?url=\"+encodeURIComponent(url));const j=await x.json();if(!x.ok)throw new Error(\"اللينك ده مش بيفتح: \"+url.slice(0,40));\nconst box=document.createElement(\"div\");box.innerHTML=(j.thumbnail&&urls.length==1?'<img src=\"'+esc(j.thumbnail)+'\" referrerpolicy=\"no-referrer\">':'')+'<div class=\"note\" style=\"margin-top:10px\">'+esc(j.title||\"\")+'</div><a class=\"btn dl\" href=\"'+API+'/api/download?mode='+mode+'&q='+q+'&d='+DID()+'&url='+encodeURIComponent(url)+'\">'+(mode==\"audio\"?\"حمّل MP3\":\"احفظ الفيديو\")+'</a>';\nbox.querySelector(\"a\").onclick=()=>{const d=st();d.n++;localStorage.s7d=JSON.stringify(d);const l=lib();l.unshift({t:j.title||\"بدون اسم\",u:url,m:mode,q:+q,d:new Date().toLocaleDateString(\"ar-EG\")});localStorage.s7l=JSON.stringify(l.slice(0,100));setTimeout(paint,300)};\n$(\"prev\").appendChild(box)}catch(er){logit(\"error\",er.message,url);e.textContent=er.message.includes(\"Failed\")?\"النت واقع أو السيرفر لسه صاحي، جرب كمان شوية.\":er.message}}\n$(\"go\").textContent=\"نزّل\"};\n/* player */\nlet cur=null;$(\"pf\").onchange=e=>{const f=e.target.files[0];if(!f)return;$(\"pfl\").textContent=\"الملف: \"+f.name.slice(0,28);const k=\"s7p\"+f.name+f.size,v=document.createElement(f.type.startsWith(\"audio\")?\"audio\":\"video\");v.controls=true;v.src=URL.createObjectURL(f);$(\"pl\").innerHTML=\"\";$(\"pl\").appendChild(v);cur=v;\nv.onloadedmetadata=()=>{const p=JSON.parse(localStorage[k]||\"{}\");if(p.t)v.currentTime=p.t;if(p.r)v.playbackRate=p.r};v.ontimeupdate=()=>{localStorage[k]=JSON.stringify({t:v.currentTime,r:v.playbackRate})}};\ndocument.querySelectorAll(\"[data-sp]\").forEach(b=>b.onclick=()=>{if(cur)cur.playbackRate=+b.dataset.sp});\n/* photos -> pdf (JPEG pages, built in browser) */\n$(\"ip\").onchange=e=>{const n=e.target.files.length;if(n)$(\"ipl\").textContent=n+\" صور مختارة\"};\n$(\"mkpdf\").onclick=async()=>{const fs=[...$(\"ip\").files],pe=$(\"perr\");pe.textContent=\"\";if(!fs.length){pe.textContent=\"اختار صور الأول\";return}\nconst pages=[];for(const f of fs){const im=await new Promise((r,j)=>{const i=new Image();i.onload=()=>r(i);i.onerror=j;i.src=URL.createObjectURL(f)}).catch(()=>null);if(!im){pe.textContent=\"صورة مش بتفتح: \"+f.name;return}\nconst c=document.createElement(\"canvas\");c.width=im.naturalWidth;c.height=im.naturalHeight;const x=c.getContext(\"2d\");x.fillStyle=\"#fff\";x.fillRect(0,0,c.width,c.height);x.drawImage(im,0,0);\nconst b=atob(c.toDataURL(\"image/jpeg\",.85).split(\",\")[1]);const u=new Uint8Array(b.length);for(let i=0;i<b.length;i++)u[i]=b.charCodeAt(i);pages.push({w:c.width,h:c.height,u})}\nconst enc=new TextEncoder(),parts=[],offs=[];let len=0;const add=d=>{const a=typeof d==\"string\"?enc.encode(d):d;parts.push(a);len+=a.length};\nadd(\"%PDF-1.4\\n\");const n=pages.length;offs[1]=len;add(\"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\\n\");offs[2]=len;add(\"2 0 obj<</Type/Pages/Count \"+n+\"/Kids[\"+pages.map((_,i)=>(3+i*3)+\" 0 R\").join(\" \")+\"]>>endobj\\n\");\npages.forEach((p,i)=>{const pg=3+i*3,ct=pg+1,im=pg+2,s=Math.min(595/p.w,842/p.h),W=p.w*s,H=p.h*s,cs=\"q \"+W.toFixed(1)+\" 0 0 \"+H.toFixed(1)+\" 0 0 cm /I Do Q\";\noffs[pg]=len;add(pg+\" 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 \"+W.toFixed(1)+\" \"+H.toFixed(1)+\"]/Contents \"+ct+\" 0 R/Resources<</XObject<</I \"+im+\" 0 R>>>>>>endobj\\n\");\noffs[ct]=len;add(ct+\" 0 obj<</Length \"+cs.length+\">>stream\\n\"+cs+\"\\nendstream endobj\\n\");\noffs[im]=len;add(im+\" 0 obj<</Type/XObject/Subtype/Image/Width \"+p.w+\"/Height \"+p.h+\"/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/DCTDecode/Length \"+p.u.length+\">>stream\\n\");add(p.u);add(\"\\nendstream endobj\\n\")});\nconst tot=3+n*3,xr=len;add(\"xref\\n0 \"+tot+\"\\n0000000000 65535 f \\n\");for(let i=1;i<tot;i++)add(String(offs[i]).padStart(10,\"0\")+\" 00000 n \\n\");add(\"trailer<</Size \"+tot+\"/Root 1 0 R>>\\nstartxref\\n\"+xr+\"\\n%%EOF\");\nconst a=document.createElement(\"a\");a.href=URL.createObjectURL(new Blob(parts,{type:\"application/pdf\"}));a.download=\"7save.pdf\";a.click()};\n/* theme */\nfunction th(l){document.body.classList.toggle(\"light\",l);localStorage.s7t=l?\"l\":\"d\";$(\"thd\").className=l?\"\":\"on\";$(\"thl\").className=l?\"on\":\"\"}\n$(\"thd\").onclick=()=>th(false);$(\"thl\").onclick=()=>th(true);th(localStorage.s7t==\"l\");\n\n/* device + activation */\ndocument.addEventListener('click',e=>{const a=e.target.closest('a[data-cp]');if(!a)return;e.preventDefault();\n  const v=a.dataset.cp==='vc'?CFG.vcash:CFG.instapay;if(!v)return;navigator.clipboard&&navigator.clipboard.writeText(v);a.textContent='اتنسخ'});\nconst CK=n=>{const m=document.cookie.match(new RegExp('(?:^|; )'+n+'=([^;]*)'));return m?decodeURIComponent(m[1]):''};\nconst DID=()=>{let d=localStorage.s7dev||CK('s7dev');if(!d){d='d'+Math.random().toString(36).slice(2,10)+Date.now().toString(36).slice(-4)}\n  localStorage.s7dev=d;if(CK('s7dev')!==d)document.cookie='s7dev='+encodeURIComponent(d)+';path=/;max-age=31536000;SameSite=Lax';return d};\nlet CFG={banner:\"\",price:\"قريب\",free_limit:5,sub_note:\"\"};\nasync function cfg(){try{const r=await fetch(API+\"/api/config\");if(r.ok)CFG=await r.json()}catch(e){}\n  const b=$(\"banner\");if(b){b.textContent=CFG.banner||\"\";b.classList.toggle(\"hide\",!CFG.banner)}\n  const n=$(\"subnote\");if(n&&CFG.sub_note)n.textContent=CFG.sub_note;\n  const pr=$(\"subprice\");if(pr&&CFG.price)pr.textContent=CFG.price;\n  const pb=$(\"paybox\");if(pb){const has=CFG.vcash||CFG.instapay;pb.style.display=has?\"block\":\"none\";\n    const rv=$(\"pvc\").closest(\".item\"),ri=$(\"pip\").closest(\".item\");\n    $(\"pvc\").textContent=CFG.vcash||\"\";if(rv)rv.style.display=CFG.vcash?\"flex\":\"none\";\n    $(\"pip\").textContent=CFG.instapay||\"\";if(ri)ri.style.display=CFG.instapay?\"flex\":\"none\";\n    $(\"pnote\").textContent=CFG.pay_note||\"\";}}\nfunction logit(kind,msg,url){try{fetch(API+\"/api/log\",{method:\"POST\",headers:{\"Content-Type\":\"application/json\"},\n  body:JSON.stringify({device:DID(),kind:kind,msg:msg||\"\",url:url||\"\"})})}catch(e){}}\nasync function paintDev(){\n  $(\"devid\").textContent=DID();\n  let m=null;\n  try{const r=await fetch(API+\"/api/me?d=\"+encodeURIComponent(DID())+\"&ua=\"+encodeURIComponent(navigator.userAgent.slice(0,120)));\n    if(r.ok)m=await r.json()}catch(e){}\n  if(!m){$(\"devstat\").textContent=\"مش قادر أوصل للسيرفر\";$(\"devleft\").textContent=\"\";return}\n  if(m.blocked){$(\"devstat\").textContent=\"الجهاز موقوف\";$(\"devleft\").textContent=\"كلم الدعم.\";return}\n  $(\"devstat\").textContent=m.premium?(\"بريميوم مفعّل\"+(m.until?\" لحد \"+new Date(m.until).toLocaleDateString(\"ar-EG\"):\"\")):\"النسخة المجانية\";\n  $(\"devleft\").textContent=m.premium?\"مفيش حد للتحميل، نزّل براحتك.\":(\"فاضلك \"+m.left+\" من \"+m.limit+\" تحميلات النهاردة\");\n  const s=$(\"substat\");if(s)s.textContent=m.premium?\"حسابك بريميوم شغال، مفيش حد للتحميل.\":\"فعّل بريميوم وخلّص من حد الـ\"+m.limit+\" تحميلات.\";\n}\n$(\"gotocode\").onclick=()=>{document.querySelector('.tabs div[data-s=\"acc\"]').click();setTimeout(()=>{const a=$(\"acode\");a.scrollIntoView({block:\"center\"});a.focus()},150)};\n$(\"actcode\").onclick=async()=>{\n  const e=$(\"aerr\");e.textContent=\"\";const code=$(\"acode\").value.trim().toUpperCase();\n  if(!code){e.textContent=\"اكتب الكود الأول\";return}\n  try{const r=await fetch(API+\"/api/activate\",{method:\"POST\",headers:{\"Content-Type\":\"application/json\"},\n    body:JSON.stringify({device:DID(),code:code})});\n    const j=await r.json();if(!r.ok)throw new Error(j.detail||\"الكود مش مظبوط\");\n    $(\"acode\").value=\"\";e.style.color=\"#6ee7a0\";e.textContent=\"تم التفعيل ✅ بريميوم لحد \"+new Date(j.until).toLocaleDateString(\"ar-EG\");\n    paintDev();\n  }catch(er){e.style.color=\"#ffb4b4\";e.textContent=er.message}\n};\nfetch('/app.apk',{method:'HEAD'}).then(r=>{if(r.ok){$('apkcard').classList.remove('hide')}}).catch(()=>{});\ncfg();paintDev();\npaint();if('serviceWorker'in navigator)navigator.serviceWorker.register('sw.js');\n</script></body></html>"
FILES["manifest.json"]="{\"id\": \"/\", \"name\": \"7 سيف — تحميل فيديو وأغاني\", \"short_name\": \"7 سيف\", \"description\": \"نزّل فيديوهات وأغاني MP3 من تيك توك وانستا وفيسبوك وX.\", \"start_url\": \"/\", \"scope\": \"/\", \"display\": \"standalone\", \"orientation\": \"portrait\", \"background_color\": \"#0d1a33\", \"theme_color\": \"#0d1a33\", \"lang\": \"ar\", \"dir\": \"rtl\", \"categories\": [\"utilities\", \"entertainment\"], \"icons\": [{\"src\": \"icon-192.png\", \"sizes\": \"192x192\", \"type\": \"image/png\", \"purpose\": \"any\"}, {\"src\": \"icon-512.png\", \"sizes\": \"512x512\", \"type\": \"image/png\", \"purpose\": \"any\"}, {\"src\": \"icon-512-maskable.png\", \"sizes\": \"512x512\", \"type\": \"image/png\", \"purpose\": \"maskable\"}, {\"src\": \"icon.svg\", \"sizes\": \"any\", \"type\": \"image/svg+xml\"}], \"shortcuts\": [{\"name\": \"حاجاتي\", \"url\": \"/#lib\"}, {\"name\": \"أدوات\", \"url\": \"/#tools\"}]}"
FILES["sw.js"]="const C='s7v3';\nself.addEventListener('install',e=>{self.skipWaiting()});\nself.addEventListener('activate',e=>{e.waitUntil((async()=>{try{const ks=await caches.keys();await Promise.all(ks.map(k=>caches.delete(k)))}catch(x){}await self.clients.claim()})())});\nself.addEventListener('fetch',e=>{const r=e.request;\n if(r.method!=='GET'){return}\n const htm=r.mode==='navigate'||(r.headers.get('accept')||'').indexOf('text/html')>=0;\n e.respondWith(htm?fetch(r,{cache:'no-store'}).catch(()=>caches.match(r)):fetch(r).catch(()=>caches.match(r)))});\n"
FILES["icon.svg"]="<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 100 100\"><rect width=\"100\" height=\"100\" rx=\"22\" fill=\"#0f172a\"/><path d=\"M50 18v44M32 46l18 18 18-18M28 80h44\" stroke=\"#22c55e\" stroke-width=\"9\" fill=\"none\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/></svg>"
FILES["icon-180.png"]=base64.b64decode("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")
FILES["icon-192.png"]=base64.b64decode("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")
FILES["icon-512.png"]=base64.b64decode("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")
FILES["icon-512-maskable.png"]=base64.b64decode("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")

FILES["admin"]="<!doctype html><html lang=\"ar\" dir=\"rtl\"><head><meta charset=\"utf-8\">\n<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>7 سيف — لوحة التحكم</title>\n<meta name=\"robots\" content=\"noindex\">\n<style>\n*{box-sizing:border-box}body{margin:0;font-family:system-ui,Tahoma,sans-serif;color:#eaf0fb;min-height:100vh;padding:14px 12px 70px;\nbackground:radial-gradient(120% 60% at 50% -10%,#1d3a6b 0%,#0d1a33 45%,#070d1b 100%)}\nh1{font-size:18px;margin:4px 4px 12px}\n.card{background:linear-gradient(165deg,#18284a,#101c36);border:1px solid #243a64;border-radius:18px;padding:14px;\nbox-shadow:0 8px 0 -4px #0a1226,0 18px 28px rgba(0,0,0,.45);margin-bottom:12px}\ninput,select,textarea{width:100%;padding:12px;border-radius:12px;border:0;background:#0a1328;color:#fff;font-size:14px;margin-bottom:8px;box-shadow:inset 0 3px 7px rgba(0,0,0,.6)}\n.btn{display:block;width:100%;padding:12px;border:0;border-radius:13px;font-size:15px;font-weight:800;color:#04210f;\nbackground:linear-gradient(180deg,#7df2a9,#22c55e 55%,#16a34a);box-shadow:0 5px 0 #0d6b32,inset 0 2px 0 rgba(255,255,255,.5);margin-top:4px}\n.btn.alt{color:#dbe6fa;background:linear-gradient(#26406e,#1a2d52);box-shadow:0 4px 0 #0c1731}\n.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}\n.kpi{background:#0f1e39;border:1px solid #21365c;border-radius:14px;padding:10px;text-align:center}\n.kpi b{display:block;font-size:20px;color:#6ee7a0}.kpi small{color:#8ea3c8;font-size:11px}\n.u{border-bottom:1px solid #1f3258;padding:10px 0}.u:last-child{border:0}\n.u b{display:block;font-size:13px;direction:ltr;text-align:right;word-break:break-all}\n.u small{color:#8ea3c8;font-size:11px}\n.acts{display:flex;gap:6px;margin-top:7px;flex-wrap:wrap}\n.acts button{border:0;border-radius:9px;padding:6px 10px;font-size:11px;font-weight:700;color:#04210f;background:#6ee7a0}\n.acts button.off{color:#ffd9d9;background:#5b2130}.acts button.grey{color:#dbe6fa;background:#26406e}\n.tag{font-size:10px;padding:2px 8px;border-radius:99px;background:#14233f;color:#9fb2d4}\n.tag.p{background:#123a26;color:#6ee7a0}.tag.b{background:#4a1b26;color:#ffb4b4}\n.tabs{position:fixed;bottom:8px;left:8px;right:8px;display:flex;padding:8px 4px;border-radius:18px;background:linear-gradient(#182b50,#0f1c38);\nbox-shadow:0 6px 0 #060b18,0 14px 22px rgba(0,0,0,.5)}\n.tabs div{flex:1;text-align:center;font-size:10px;color:#7f93b6;padding:2px}\n.tabs .on{color:#6ee7a0}\n.err{color:#ffb4b4;font-size:12px;margin-top:6px;min-height:16px}\n.ok{color:#6ee7a0;font-size:12px;margin-top:6px}\n.bar{display:flex;align-items:center;gap:6px;font-size:11px;color:#8ea3c8;margin:4px 0}\n.bar i{display:block;height:8px;border-radius:5px;background:linear-gradient(90deg,#22c55e,#6ee7a0)}\ncode{background:#0a1328;padding:2px 6px;border-radius:6px;direction:ltr;display:inline-block}\n</style></head><body>\n<h1>7 سيف — لوحة التحكم</h1>\n<div id=\"login\" class=\"card\">\n  <b style=\"font-size:14px\">مفتاح الأدمن</b>\n  <input id=\"k\" type=\"password\" placeholder=\"المفتاح\" style=\"margin-top:8px\" autocomplete=\"current-password\">\n  <button class=\"btn\" id=\"go\">دخول</button>\n  <div class=\"err\" id=\"le\"></div>\n</div>\n<div id=\"app\" class=\"hide\">\n  <div id=\"v-over\" class=\"v\"></div>\n  <div id=\"v-dev\" class=\"v hide\"></div>\n  <div id=\"v-code\" class=\"v hide\"></div>\n  <div id=\"v-stats\" class=\"v hide\"></div>\n  <div id=\"v-ev\" class=\"v hide\"></div>\n  <div id=\"v-set\" class=\"v hide\"></div>\n  <div class=\"tabs\">\n    <div data-v=\"over\" class=\"on\">نظرة</div><div data-v=\"dev\">أجهزة</div><div data-v=\"code\">أكواد</div>\n    <div data-v=\"stats\">إحصائيات</div><div data-v=\"ev\">سجل</div><div data-v=\"set\">إعدادات</div>\n  </div>\n</div>\n<script>const CK=n=>{const m=document.cookie.match(new RegExp(\"(?:^|; )\"+n+\"=([^;]*)\"));return m?decodeURIComponent(m[1]):\"\"};\n\nconst $=id=>document.getElementById(id),API=\"\";\nconst K=()=>(localStorage.s7adm||CK(\"s7adm\")||\"\");\nconst H=()=>({\"Content-Type\":\"application/json\",\"X-Admin-Key\":K()});\nasync function api(path,body){\n  const r=await fetch(API+path,{method:body?\"POST\":\"GET\",headers:H(),body:body?JSON.stringify(body):undefined});\n  const j=await r.json().catch(()=>({}));\n  if(!r.ok)throw new Error(j.detail||\"خطأ\");\n  return j;\n}\nconst fmt=u=>u?new Date(u).toLocaleString(\"ar-EG\",{day:\"2-digit\",month:\"2-digit\",hour:\"2-digit\",minute:\"2-digit\"}):\"—\";\nconst esc=t=>String(t==null?\"\":t).replace(/[<&>]/g,c=>({\"<\":\"&lt;\",\"&\":\"&amp;\",\">\":\"&gt;\"}[c]));\nlet CUR=\"over\";\nfunction show(v){CUR=v;document.querySelectorAll(\".v\").forEach(e=>e.classList.add(\"hide\"));\n  $(\"v-\"+v).classList.remove(\"hide\");document.querySelectorAll(\".tabs div\").forEach(d=>d.classList.toggle(\"on\",d.dataset.v===v));\n  if(v===\"over\")over();if(v===\"dev\")devs();if(v===\"code\")codes();if(v===\"stats\")stats();if(v===\"ev\")events();if(v===\"set\")settings();}\n$(\"go\").onclick=()=>{localStorage.s7adm=$(\"k\").value;document.cookie=\"s7adm=\"+encodeURIComponent($(\"k\").value)+\";path=/;max-age=31536000;SameSite=Lax\";boot()};\ndocument.querySelectorAll(\".tabs div\").forEach(d=>d.onclick=()=>show(d.dataset.v));\n\nasync function over(){\n  const el=$(\"v-over\");el.innerHTML='<div class=\"card\">بيتحمّل...</div>';\n  try{const o=await api(\"/api/admin/overview\");\n    el.innerHTML='<div class=\"card\"><div class=\"grid\">'+\n      '<div class=\"kpi\"><b>'+o.devices+'</b><small>أجهزة</small></div>'+\n      '<div class=\"kpi\"><b>'+o.premium+'</b><small>مشتركين</small></div>'+\n      '<div class=\"kpi\"><b>'+o.dl_today+'</b><small>تحميلات النهاردة</small></div>'+\n      '<div class=\"kpi\"><b>'+o.dl_week+'</b><small>آخر ٧ أيام</small></div>'+\n      '<div class=\"kpi\"><b>'+o.active_24h+'</b><small>نشط ٢٤ ساعة</small></div>'+\n      '<div class=\"kpi\"><b>'+o.codes_free+'</b><small>أكواد متاحة</small></div>'+\n      '</div></div>'+\n      '<div class=\"card\"><b style=\"font-size:13px\">محتاج تدخل</b><div class=\"acts\">'+\n      '<button class=\"grey\" onclick=\"show(\\'ev\\')\">أخطاء ٢٤ ساعة: '+o.err_24h+'</button>'+\n      '<button class=\"grey\" onclick=\"show(\\'dev\\')\">الأجهزة</button>'+\n      '<button class=\"grey\" onclick=\"show(\\'code\\')\">أكواد جديدة</button></div></div>';\n  }catch(e){el.innerHTML='<div class=\"card\"><div class=\"err\">'+esc(e.message)+'</div></div>'}\n}\nasync function devs(q){\n  const el=$(\"v-dev\");el.innerHTML='<div class=\"card\"><input id=\"dq\" placeholder=\"دور بمعرف الجهاز\" value=\"'+esc(q||\"\")+'\"><button class=\"btn alt\" id=\"ds\">بحث</button></div><div id=\"dlist\" class=\"card\">بيتحمّل...</div>';\n  $(\"ds\").onclick=()=>devs($(\"dq\").value.trim());\n  try{const j=await api(\"/api/admin/devices?q=\"+encodeURIComponent(q||\"\"));\n    const list=j.devices||[];\n    $(\"dlist\").innerHTML=list.length?list.map(d=>{\n      const prem=d.plan===\"premium\";\n      return '<div class=\"u\"><b>'+esc(d.id)+'</b><small>'+fmt(d.last_seen)+' · '+d.downloads+' تحميل · '+\n      (prem?'<span class=\"tag p\">بريميوم لحد '+fmt(d.until)+'</span>':'<span class=\"tag\">مجاني</span>')+\n      (d.blocked?' <span class=\"tag b\">موقوف</span>':'')+'</small><div class=\"acts\">'+\n      '<button data-a=\"grant\" data-d=\"'+esc(d.id)+'\" data-days=\"30\">+٣٠ يوم</button>'+\n      '<button data-a=\"grant\" data-d=\"'+esc(d.id)+'\" data-days=\"90\">+٩٠</button>'+\n      (prem?'<button class=\"off\" data-a=\"stop\" data-d=\"'+esc(d.id)+'\">إيقاف</button>':'')+\n      '<button class=\"grey\" data-a=\"block\" data-d=\"'+esc(d.id)+'\" data-on=\"'+(d.blocked?\"0\":\"1\")+'\">'+(d.blocked?\"فك الحجب\":\"حجب\")+'</button>'+\n      '</div></div>'}).join(\"\"):'<div style=\"text-align:center;color:#8ea3c8;padding:10px\">مفيش أجهزة</div>';\n  }catch(e){$(\"dlist\").innerHTML='<div class=\"err\">'+esc(e.message)+'</div>'}\n}\nasync function codes(){\n  const el=$(\"v-code\");\n  el.innerHTML='<div class=\"card\"><b style=\"font-size:13px\">أكواد جديدة</b>'+\n    '<div class=\"grid\" style=\"margin-top:8px\"><input id=\"cd\" type=\"number\" value=\"30\" placeholder=\"أيام\"><input id=\"cn\" type=\"number\" value=\"1\" placeholder=\"عدد\"></div>'+\n    '<input id=\"cm\" placeholder=\"ملاحظة (اسم العميل مثلًا)\"><button class=\"btn\" id=\"cg\">اعمل أكواد</button>'+\n    '<div class=\"ok\" id=\"cout\"></div><div class=\"err\" id=\"cerr\"></div></div><div id=\"clist\" class=\"card\">بيتحمّل...</div>';\n  $(\"cg\").onclick=async()=>{\n    $(\"cout\").textContent=\"\";$(\"cerr\").textContent=\"\";\n    try{const j=await api(\"/api/admin/codes\",{days:+$(\"cd\").value||30,count:+$(\"cn\").value||1,note:$(\"cm\").value});\n      const _m=\"اتعملوا: \"+j.codes.join(\" , \");await codes();$(\"cout\").textContent=_m;\n    }catch(e){$(\"cerr\").textContent=e.message}};\n  try{const j=await api(\"/api/admin/codes\");\n    const list=j.codes||[];\n    $(\"clist\").innerHTML=list.length?list.map(c=>'<div class=\"u\"><b><code>'+esc(c.code)+'</code></b><small>'+c.days+' يوم · '+\n      (c.used_by?'<span class=\"tag p\">مستخدم على '+esc(c.used_by.slice(0,14))+'</span>':'<span class=\"tag\">متاح</span>')+\n      (c.note?' · '+esc(c.note):'')+' · '+fmt(c.created)+'</small><div class=\"acts\">'+\n      '<button class=\"grey\" data-copy=\"'+esc(c.code)+'\">نسخ</button>'+\n      '<button class=\"off\" data-del=\"'+esc(c.code)+'\">حذف</button></div></div>').join(\"\"):'<div style=\"text-align:center;color:#8ea3c8;padding:10px\">مفيش أكواد</div>';\n  }catch(e){$(\"clist\").innerHTML='<div class=\"err\">'+esc(e.message)+'</div>'}\n}\nasync function stats(){\n  const el=$(\"v-stats\");el.innerHTML='<div class=\"card\">بيتحمّل...</div>';\n  try{const j=await api(\"/api/admin/stats?days=14\");\n    const max=Math.max(1,...j.by_day.map(d=>d.n));\n    el.innerHTML='<div class=\"card\"><b style=\"font-size:13px\">تحميلات آخر ١٤ يوم</b>'+\n      j.by_day.map(d=>'<div class=\"bar\"><span style=\"width:58px;direction:ltr\">'+d.day.slice(5)+'</span><i style=\"width:'+Math.round(d.n/max*180)+'px\"></i><span>'+d.n+'</span></div>').join(\"\")+'</div>'+\n      '<div class=\"card\"><b style=\"font-size:13px\">حسب المنصة</b>'+j.by_platform.map(p=>'<div class=\"bar\"><span style=\"width:70px\">'+esc(p.platform)+'</span><span>'+p.n+'</span></div>').join(\"\")+'</div>'+\n      '<div class=\"card\"><b style=\"font-size:13px\">أكثر اللينكات</b>'+(j.top_links.length?j.top_links.map(t=>'<div class=\"u\"><small style=\"direction:ltr;display:block;word-break:break-all\">'+esc(t.url)+'</small><small>'+t.n+' مرة</small></div>').join(\"\"):'<div style=\"color:#8ea3c8\">لسه مفيش</div>')+'</div>'+\n      '<div class=\"card\"><b style=\"font-size:13px\">أحداث تانية (٧ أيام)</b>'+j.kinds.map(k=>'<div class=\"bar\"><span style=\"width:80px\">'+esc(k.kind)+'</span><span>'+k.n+'</span></div>').join(\"\")+'</div>';\n  }catch(e){el.innerHTML='<div class=\"card\"><div class=\"err\">'+esc(e.message)+'</div></div>'}\n}\nasync function events(kind){\n  const el=$(\"v-ev\");\n  el.innerHTML='<div class=\"card\"><div class=\"grid\"><button class=\"btn alt\" onclick=\"events()\">الكل</button><button class=\"btn alt\" onclick=\"events(\\'fail\\')\">فشل التحميل</button></div></div><div id=\"elist\" class=\"card\">بيتحمّل...</div>';\n  try{const j=await api(\"/api/admin/events?limit=120\"+(kind?\"&kind=\"+kind:\"\"));\n    const list=j.events||[];\n    $(\"elist\").innerHTML=list.length?list.map(e=>'<div class=\"u\"><b>'+esc(e.kind)+(e.platform?\" · \"+esc(e.platform):\"\")+'</b><small>'+\n      fmt(e.ts)+' · '+esc((e.device||\"\").slice(0,16))+(e.msg?' · '+esc(e.msg.slice(0,90)):'')+\n      (e.url?'<br><span style=\"direction:ltr;display:block;word-break:break-all;color:#6f86ad\">'+esc(e.url.slice(0,80))+'</span>':'')+'</small></div>').join(\"\"):'<div style=\"text-align:center;color:#8ea3c8;padding:10px\">مفيش أحداث</div>';\n  }catch(e){$(\"elist\").innerHTML='<div class=\"err\">'+esc(e.message)+'</div>'}\n}\nasync function settings(){\n  const el=$(\"v-set\");el.innerHTML='<div class=\"card\">بيتحمّل...</div>';\n  try{const s=await api(\"/api/admin/settings\");\n    el.innerHTML='<div class=\"card\"><b style=\"font-size:13px\">الإعدادات</b>'+\n      '<label style=\"font-size:12px;color:#8ea3c8\">بانر إعلان في الرئيسية (سيبه فاضي لو مش عايزه)</label><textarea id=\"sb\">'+esc(s.banner)+'</textarea>'+\n      '<label style=\"font-size:12px;color:#8ea3c8\">سعر البريميوم اللي يظهر</label><input id=\"sp\" value=\"'+esc(s.price)+'\">'+\n      '<label style=\"font-size:12px;color:#8ea3c8\">حد التحميلات المجانية في اليوم</label><input id=\"sf\" type=\"number\" value=\"'+esc(s.free_limit)+'\">'+\n      '<label style=\"font-size:12px;color:#8ea3c8\">جملة التفعيل في صفحة بريميوم</label><textarea id=\"sn\">'+esc(s.sub_note)+'</textarea>'+\n      '<label style=\"font-size:12px;color:#8ea3c8\">رقم فودافون كاش اللي يظهر للعميل</label><input id=\"sv\" value=\"'+esc(s.vcash)+'\" style=\"direction:ltr;text-align:left\">'+\n      '<label style=\"font-size:12px;color:#8ea3c8\">عنوان إنستاباي</label><input id=\"si\" value=\"'+esc(s.instapay)+'\" style=\"direction:ltr;text-align:left\">'+\n      '<label style=\"font-size:12px;color:#8ea3c8\">ملاحظة الدفع</label><textarea id=\"spn\">'+esc(s.pay_note)+'</textarea>'+\n      '<button class=\"btn\" id=\"ss\">حفظ</button><div class=\"ok\" id=\"sok\"></div><div class=\"err\" id=\"serr\"></div></div>'+\n      '<div class=\"card\"><button class=\"btn alt\" id=\"out\">خروج من اللوحة</button></div>';\n    $(\"ss\").onclick=async()=>{$(\"sok\").textContent=\"\";$(\"serr\").textContent=\"\";\n      try{await api(\"/api/admin/settings\",{banner:$(\"sb\").value,price:$(\"sp\").value,free_limit:$(\"sf\").value,sub_note:$(\"sn\").value,vcash:$(\"sv\").value,instapay:$(\"si\").value,pay_note:$(\"spn\").value});\n        $(\"sok\").textContent=\"اتحفظ\"}catch(e){$(\"serr\").textContent=e.message}};\n    $(\"out\").onclick=()=>{localStorage.removeItem(\"s7adm\");document.cookie=\"s7adm=;path=/;max-age=0\";location.reload()};\n  }catch(e){el.innerHTML='<div class=\"card\"><div class=\"err\">'+esc(e.message)+'</div></div>'}\n}\ndocument.addEventListener(\"click\",async e=>{\n  const b=e.target.closest(\"button\");if(!b)return;\n  if(b.dataset.copy){navigator.clipboard&&navigator.clipboard.writeText(b.dataset.copy);b.textContent=\"اتنسخ\";return}\n  if(b.dataset.del){try{await api(\"/api/admin/code_del\",{code:b.dataset.del});codes()}catch(er){}return}\n  if(b.dataset.a){try{await api(\"/api/admin/device\",{id:b.dataset.d,action:b.dataset.a,days:+b.dataset.days||30,on:b.dataset.on===\"1\"});devs($(\"dq\")?$(\"dq\").value:\"\")}catch(er){}return}\n});\nasync function boot(){\n  $(\"k\").value=K();\n  if(!K())return;\n  try{await api(\"/api/admin/overview\");$(\"login\").classList.add(\"hide\");$(\"app\").classList.remove(\"hide\");show(\"over\")}\n  catch(e){$(\"le\").textContent=e.message;$(\"login\").classList.remove(\"hide\");$(\"app\").classList.add(\"hide\")}\n}\nboot();\n</script></body></html>\n"
MT={"index.html":"text/html","manifest.json":"application/manifest+json","icon.svg":"image/svg+xml","sw.js":"application/javascript","admin":"text/html","icon-180.png":"image/png","icon-192.png":"image/png","icon-512.png":"image/png","icon-512-maskable.png":"image/png"}
@app.get("/")
def home():
    return HTMLResponse(FILES["index.html"])
@app.get("/{name}")
def asset(name: str):
    if name in FILES:
        return Response(FILES[name], media_type=MT[name])
    raise HTTPException(404)
