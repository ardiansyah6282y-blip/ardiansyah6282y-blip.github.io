#!/usr/bin/env python3
"""Render video animasi cerita / edit video dari URL di server GitHub Actions.
Job JSON: {id,title,ratio,scenes:[{speaker,gender,voice,text,bg}],edit:{url,ops:[...]}}
Suara: edge-tts neural (bukan Google TTS), beda orang per karakter.
Visual: gambar adegan AI (Cloudflare FLUX via Nai AI) tiap adegan DENGAN karakter
menyatu beraksi, konsisten antar adegan; fallback Pollinations lalu gradasi PIL.
Render per adegan -> per babak (chunk) -> gabung ffmpeg + subtitle ASS + musik latar pelan.
"""
import asyncio, hashlib, json, os, re, subprocess, sys, urllib.parse, urllib.request
from pathlib import Path

WORK = Path(os.environ.get("RENDER_WORK", "work"))
VOICES = {
    "pria": ["id-ID-ArdiNeural", "en-US-BrianMultilingualNeural", "en-US-ChristopherNeural", "en-US-AndrewMultilingualNeural",
             "en-US-GuyNeural", "en-US-EricNeural", "en-GB-RyanNeural"],
    "wanita": ["en-US-AvaMultilingualNeural", "en-US-EmmaMultilingualNeural",
               "en-US-AriaNeural", "fil-PH-BlessicaNeural", "en-US-JennyNeural", "en-GB-SoniaNeural"],
}
VOICE_ALIAS = {"ardi": VOICES["pria"][0], "brian": VOICES["pria"][1], "christopher": VOICES["pria"][2],
               "andrew": VOICES["pria"][3], "guy": VOICES["pria"][4], "eric": VOICES["pria"][5],
               "ryan": VOICES["pria"][6], "ava": VOICES["wanita"][0], "emma": VOICES["wanita"][1],
               "aria": VOICES["wanita"][2], "blessica": VOICES["wanita"][3], "jenny": VOICES["wanita"][4],
               "sonia": VOICES["wanita"][5], "narator": VOICES["pria"][0]}

def run(cmd, **kw):
    print("+", " ".join(str(c)[:120] for c in cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)

def probe_dur(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                   "-of", "csv=p=0", str(path)])
    return float(out.strip() or 0)

async def tts_one(text, voice, out, expr="ngobrol"):
    import edge_tts
    last = None
    # fallback: suara neural lain sesama gender, tidak pernah Google TTS
    gender = "wanita" if voice in VOICES["wanita"] else "pria"
    tries = [voice] + [v for v in VOICES[gender] if v != voice]
    for v in tries:
        try:
            pitch0, rate0 = VOICE_TUNE.get(v, ("+0Hz", "-3%"))
            dp, dr = EMOTION_TUNE.get(expr, (0, 0))
            pitch = "%+dHz" % (int(pitch0[:-2]) + dp)
            rate = "%+d%%" % (int(rate0.rstrip("%")) + dr)
            await edge_tts.Communicate(text, v, rate=rate, pitch=pitch).save(str(out))
            if out.exists() and out.stat().st_size > 1000 and probe_dur(out) >= max(0.8, len(text.split()) * 0.22):
                return v
        except Exception as e:
            last = e
    # fallback: endpoint suara neural Nai AI sendiri (tetap bukan Google TTS)
    rev = {v: k for k, v in VOICE_ALIAS.items()}
    for v in tries:
        alias = rev.get(v)
        if not alias:
            continue
        try:
            q = urllib.parse.urlencode({"voice": alias, "text": text[:500]})
            req = urllib.request.Request("https://ai.nainaai.eu.cc/api/tts?" + q,
                                         headers={"User-Agent": "Mozilla/5.0"})
            def _get(req=req):
                try:
                    return urllib.request.urlopen(req, timeout=60).read()
                except Exception as e:
                    partial = getattr(e, "partial", b"") or b""
                    if len(partial) > 1000:
                        return partial
                    raise
            data = await asyncio.to_thread(_get)
            if len(data) > 1000:
                out.write_bytes(data)
                if probe_dur(out) >= max(0.8, len(text.split()) * 0.22):
                    return v
        except Exception as e:
            last = e
    raise RuntimeError(f"TTS gagal semua suara neural: {last}")

STYLES = {
    "aset-3d": "aset 3D GLB asli chalidade",
    "animasi-3d": "Pixar 3D animation movie still, stylized cartoon characters with big expressive eyes and smooth rounded faces, subsurface scattering, octane render, vibrant colors, warm cinematic light",
    "dhot-design": "Indonesian 2D cartoon animation still, flat vector style with thick black outlines, big-headed characters, exaggerated funny facial expressions, simple colorful Indonesian village and school background, comedic slapstick humor, bright flat colors, clean simple shapes",
    "animasi-2.5d": "2.5D anime animation still, layered parallax depth, painterly detailed background, cute anime characters with expressive eyes in the foreground, soft cinematic light, vibrant colors",
    "anime-sinema": "beautiful cinematic anime film still, painterly detailed background, expressive anime characters, dramatic warm light, shallow depth of field, film grain",
    "cerita-shorts": "Pixar 3D animation movie still, stylized cartoon characters with big expressive eyes, octane render, vibrant colors, detailed everyday Indonesian street, warm golden hour light",
}
MALE_LOOKS = [
    "Indonesian man age 25, short black swoop hair, blue t-shirt, dark jeans, red sneakers",
    "Indonesian man age 30, short black hair, orange hoodie, black pants, white sneakers",
    "Indonesian man age 22, wavy black hair, green shirt, brown shorts, sandals",
    "Indonesian man age 28, buzz cut black hair, yellow shirt, dark pants, sneakers",
]
FEMALE_LOOKS = [
    "Indonesian woman age 24, long wavy black hair with yellow hair clip, pink dress, white sneakers",
    "Indonesian woman age 27, long straight black hair, purple blouse, long skirt, flat shoes",
    "Indonesian woman age 21, black ponytail hair, sky blue sweater, jeans, sneakers",
    "Indonesian woman age 26, long black hair with red ribbon, teal dress, white shoes",
]
ACTIONS = ["talking with an expressive face, gesturing with hands",
           "laughing happily together",
           "looking shocked and surprised, hands on cheeks",
           "walking and talking",
           "thinking with hand on chin, curious expression",
           "pointing and explaining excitedly"]

def cast_description(scenes, style):
    seen, cast = {}, []
    counters = {"pria": 0, "wanita": 0}
    for sc in scenes:
        name = sc.get("speaker", "Narator")
        if name in seen:
            continue
        gender = sc.get("gender", "pria")
        if style == "dhot-design":
            look = ("Indonesian school girl with big head, long black hair, white school shirt, grey skirt"
                    if gender == "wanita" else
                    "Indonesian school boy with big head, short black hair, white school shirt, grey trousers")
        else:
            pool = FEMALE_LOOKS if gender == "wanita" else MALE_LOOKS
            look = pool[counters.get(gender, 0) % len(pool)]
            counters[gender] = counters.get(gender, 0) + 1
        seen[name] = look
        cast.append(f"{name} ({look})")
    return " and ".join(cast[:4]), seen

def scene_image(prompt, w, h, cache, seed):
    """Gambar adegan AI berkarakter: endpoint Nai AI (FLUX klein) utama,
    Pollinations cadangan, gradasi PIL terakhir."""
    key = hashlib.md5(prompt.encode()).hexdigest()[:12]
    if key in cache:
        return cache[key]
    out = WORK / f"scene-{key}.jpg"
    if not out.exists() or out.stat().st_size < 8000:
        data = b""
        # utama: Cloudflare Workers AI FLUX via Nai AI
        for attempt in range(3):
            try:
                body = json.dumps({"prompt": prompt, "seed": seed, "width": w, "height": h,
                                   "model": "klein"})
                # curl lebih tahan koneksi putus daripada urllib di sebagian jaringan
                cp = subprocess.run(
                    ["curl", "-sS", "--max-time", "180", "-X", "POST",
                     "-H", "Content-Type: application/json", "-d", body,
                     "https://ai.nainaai.eu.cc/api/scene-image"],
                    capture_output=True, timeout=200)
                data = cp.stdout
                if len(data) < 8000:
                    raise ValueError(f"scene-image kecil rc={cp.returncode} {cp.stderr[:120]!r}")
                if len(data) >= 8000:
                    break
            except Exception as e:
                print("scene-image gagal, coba lagi:", e, flush=True)
                import time; time.sleep(6 * (attempt + 1))
        if len(data) < 8000:
            q = urllib.parse.quote(prompt)
            url = f"https://image.pollinations.ai/prompt/{q}?width={w}&height={h}&model=flux&nologo=true&seed={seed}"
            for attempt in range(3):
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    data = urllib.request.urlopen(req, timeout=120).read()
                    if len(data) >= 8000:
                        break
                except Exception:
                    import time; time.sleep(8 * (attempt + 1))
        try:
            if len(data) < 8000:
                raise ValueError("gambar kecil/gagal")
            out.write_bytes(data)
        except Exception as e:
            print("scene fallback gradasi:", e, flush=True)
            from PIL import Image, ImageDraw
            img = Image.new("RGB", (w, h))
            d = ImageDraw.Draw(img)
            sd = int(key, 16)
            top = (30 + sd % 60, 40 + sd % 50, 90 + sd % 80)
            bot = (180 + sd % 60, 110 + sd % 60, 60 + sd % 60)
            for y in range(h):
                t = y / h
                d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)))
            out = WORK / f"scene-{key}.png"
            img.save(out)
    cache[key] = out
    return out

def ass_escape(s):
    return s.replace("\\", " ").replace("{", "(").replace("}", ")").replace("\n", " ")

def fmt_ass(t):
    h, t = divmod(t, 3600); m, s = divmod(t, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"

def clean_subtitle(text):
    """Subtitle rapi: tanpa titik koma dan tanda baca lain."""
    t = re.sub(r"[.,!?;:\"'()\[\]{}<>|\\/@#$%^&*_+=~`–—-]", " ", str(text))
    return re.sub(r"\s+", " ", t).strip()

def expr_of(text):
    q = str(text).lower()
    if re.search(r"jangan panik|tenang|pelan pelan|santai", q):
        return "ketawa", "calm reassuring smile, relaxed happy expression, gentle hand gesture"
    if re.search(r"kaget|wah|loh|kok bisa|ternyata|astaga|masa", q) or "?" in q:
        return "kaget", "shocked surprised expression, huge wide eyes, mouth open in an O shape, hands on cheeks"
    if re.search(r"haha|ketawa|tawa|lucu|senang|bahagia|asyik|seru|mantap|berhasil|yeay", q):
        return "ketawa", "laughing happily, eyes squeezed shut with joy, big open smile, hands on belly"
    if re.search(r"aduh|panik|gawat|belum|telat|takut|bahaya|awas", q):
        return "panik", "panicked worried expression, sweat drops, wide eyes, mouth open in panic, hands on head"
    if re.search(r"mikir|pikir|hmm|kira|kenapa|bagaimana|gimana", q):
        return "mikir", "thinking hard, hand on chin, one eyebrow raised, looking up curiously"
    if re.search(r"sedih|menangis|nangis|kecewa|sakit|capek|lelah", q):
        return "sedih", "sad tired expression, droopy eyes, small frown, shoulders slumped"
    if re.search(r"marah|kesal|jangan|berhenti|diam", q):
        return "marah", "angry annoyed expression, furrowed brows, puffed cheeks, pointing finger"
    return "ngobrol", "talking cheerfully, expressive face, gesturing with one hand"

# nada/tempo per suara + emosi: suara lebih enak, tidak datar
VOICE_TUNE = {
    "id-ID-ArdiNeural": ("-4Hz", "-3%"), "en-US-BrianMultilingualNeural": ("-4Hz", "-3%"),
    "en-US-ChristopherNeural": ("-2Hz", "-3%"), "en-US-AndrewMultilingualNeural": ("-6Hz", "-3%"),
    "en-US-AvaMultilingualNeural": ("+2Hz", "-4%"), "en-US-EmmaMultilingualNeural": ("+2Hz", "-4%"),
    "en-US-AriaNeural": ("+0Hz", "-4%"), "fil-PH-BlessicaNeural": ("+0Hz", "-4%"),
}
EMOTION_TUNE = {"panik": (6, 7), "ketawa": (4, 3), "kaget": (5, 4), "mikir": (0, -6),
                "sedih": (-5, -8), "marah": (2, 4), "ngobrol": (0, 0)}

def comic_overlay(expr, w, h, out):
    """Efek komik transparan gaya Dhot: garis gerak, keringat, tanda seru."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    try:
        font_big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", int(w * 0.16))
        font_mid = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", int(w * 0.07))
    except Exception:
        font_big = font_mid = ImageFont.load_default()
    if expr in ("panik", "kaget", "marah"):
        import math
        cx, cy = w / 2, h * 0.40
        for i in range(18):
            ang = i / 18 * math.pi * 2
            r1 = w * 0.54
            d.line([(cx + math.cos(ang) * r1, cy + math.sin(ang) * r1 * 1.3),
                    (cx + math.cos(ang) * (r1 + w * 0.10), cy + math.sin(ang) * (r1 + w * 0.10) * 1.3)],
                   fill=(255, 255, 255, 190), width=max(3, w // 180))
    if expr == "panik":
        for i in range(6):
            x0, y0 = w * (0.24 + i * 0.10), h * (0.16 + (i % 3) * 0.035)
            d.ellipse([x0, y0, x0 + w * 0.028, y0 + w * 0.045], fill=(125, 211, 252, 235))
    if expr in ("kaget", "panik"):
        d.text((w * 0.84, h * 0.17), "!", font=font_big, fill=(250, 204, 21, 255),
               stroke_width=max(3, w // 120), stroke_fill=(10, 8, 16, 255), anchor="mm")
    elif expr == "ketawa":
        for i in range(3):
            d.text((w * (0.70 + i * 0.10), h * (0.20 - i * 0.02)), "ha", font=font_mid,
                   fill=(253, 224, 71, 255), stroke_width=3, stroke_fill=(10, 8, 16, 255), anchor="mm")
    elif expr == "mikir":
        d.text((w * 0.84, h * 0.17), "?", font=font_big, fill=(125, 211, 252, 255),
               stroke_width=max(3, w // 120), stroke_fill=(10, 8, 16, 255), anchor="mm")
    img.save(out)
    return out

def make_music_loop(out, seconds=16):
    """Musik latar lembut hasil sintesis: arpeggio akor C-Am-F-G, bukan dengung sine."""
    import math, struct, wave
    sr = 22050
    chords = [[261.63, 329.63, 392.00], [220.00, 261.63, 329.63],
              [174.61, 220.00, 261.63], [196.00, 246.94, 293.66]]
    frames = []
    total = int(sr * seconds)
    for n in range(total):
        t = n / sr
        chord = chords[int(t // 4) % 4]
        step = int((t % 4) / 0.5)
        freq = chord[step % 3] * (2 if step >= 6 else 1)
        lt = t % 0.5
        env = math.exp(-lt * 5) * 0.5 + 0.12
        v = (math.sin(2 * math.pi * freq * t) * 0.55
             + math.sin(2 * math.pi * freq * 2 * t) * 0.16
             + math.sin(2 * math.pi * chord[0] / 2 * t) * 0.30) * env
        fade = min(1.0, t / 0.4, (seconds - t) / 0.4)
        frames.append(struct.pack("<h", int(max(-1, min(1, v * 0.5 * fade)) * 32767)))
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
        wf.writeframes(b"".join(frames))
    return out

def hist_distance(a, b):
    try:
        from PIL import Image
        def hist(p):
            im = Image.open(p).convert("RGB").resize((64, 64))
            hst = im.histogram()
            tot = sum(hst) or 1
            return [x / tot for x in hst]
        ha, hb = hist(a), hist(b)
        return sum(abs(x - y) for x, y in zip(ha, hb)) / 2
    except Exception:
        return 0.0


# ===== Rig tulang cut-out v7 (gaya dhot-design) =====
# Karakter bukan lagi gambar AI diam: latar AI kosong, karakter rig
# berlapis digerakkan sendinya (kepala, mulut viseme, lengan, kaki)
# mengikuti emosi + amplitudo suara asli. CPU murni, lihat rig.py.
def audio_envelope(aud, fps=24):
    import struct as _st
    wav = WORK / (Path(aud).stem + "-env.wav")
    subprocess.run(["ffmpeg","-y","-v","error","-i",str(aud),"-ac","1","-ar","16000",str(wav)],check=True)
    raw = wav.read_bytes()
    # lewati header WAV 44 byte
    data = raw[44:]
    n = len(data)//2
    samples = _st.unpack("<%dh" % n, data[:n*2])
    per = max(1, 16000//fps)
    env=[]
    for i in range(0, n, per):
        chunk = samples[i:i+per]
        rms = (sum(x*x for x in chunk)/max(1,len(chunk)))**0.5/32768
        env.append(min(1.0, rms*4.2))
    # haluskan
    sm=[]
    for i,v in enumerate(env):
        lo=max(0,i-1); hi=min(len(env),i+2)
        sm.append(sum(env[lo:hi])/(hi-lo))
    return sm

def render_rig_segment(bg_path, aud, seg, w, h, dur, expr, cast, speaker, fx_path):
    """cast: [(name, gender, palette)]; speaker nama pembicara adegan ini."""
    from PIL import Image
    import rig as rigmod
    fps=24
    bg = Image.open(bg_path).convert("RGBA").resize((w,h))
    fx = Image.open(fx_path).convert("RGBA").resize((w,h)) if fx_path else None
    env = audio_envelope(aud, fps)
    frames = int(dur*fps)
    proc = subprocess.Popen(["ffmpeg","-y","-v","error","-f","rawvideo","-pix_fmt","rgb24",
        "-s",f"{w}x{h}","-r",str(fps),"-i","-","-i",str(aud),
        "-filter_complex","[1:a]loudnorm=I=-16:TP=-1.5:LRA=11,acompressor=threshold=-18dB:ratio=3:attack=5:release=120,apad[a]",
        "-map","0:v","-map","[a]","-t",f"{dur:.2f}","-c:v","libx264","-preset","veryfast",
        "-crf","23","-pix_fmt","yuv420p","-c:a","aac","-b:a","160k",str(seg)],
        stdin=subprocess.PIPE)
    # posisi: pembicara besar di kiri-tengah, pendengar di kanan
    others=[c for c in cast if c[0]!=speaker]
    spk=[c for c in cast if c[0]==speaker] or cast[:1]
    for fi in range(frames):
        t=fi/fps
        frame=bg.copy()
        amp=env[fi] if fi<len(env) else 0.0
        def blink(off):
            ph=(t+off)%3.4
            return max(0.0,1.0-abs(ph-0.09)/0.09)
        if others:
            name,gender,pal=others[0]
            lexpr="ketawa" if expr=="ketawa" else "ngobrol"
            rigmod.draw_character(frame,int(w*0.72),int(h*0.90),int(h*0.52),gender,lexpr,
                                  t=t,amp=0.0,phase=2.1,palette=pal,flip=-1,blink=blink(1.7))
            name,gender,pal=spk[0]
            rigmod.draw_character(frame,int(w*0.34),int(h*0.925),int(h*0.60),gender,expr,
                                  t=t,amp=amp,phase=0.0,palette=pal,flip=1,blink=blink(0.0))
        else:
            name,gender,pal=spk[0]
            rigmod.draw_character(frame,int(w*0.5),int(h*0.925),int(h*0.64),gender,expr,
                                  t=t,amp=amp,phase=0.0,palette=pal,flip=1,blink=blink(0.0))
        if fx is not None and t<1.8:
            a=1.0 if t<1.35 else max(0.0,1-(t-1.35)/0.45)
            if a>0:
                fxl=fx.copy()
                alpha=fxl.getchannel("A").point(lambda v:int(v*a))
                fxl.putalpha(alpha)
                frame.alpha_composite(fxl)
        proc.stdin.write(frame.convert("RGB").tobytes())
    proc.stdin.close(); proc.wait()
    if proc.returncode!=0: raise RuntimeError("render rig gagal")

def pick_aset3d(hay, explicit=None):
    """Pilih aset dari katalog chalidade (511 aset). Kredit wajib tampil."""
    import urllib.request as _u
    try:
        katalog = json.loads(_u.urlopen(
            "https://raw.githubusercontent.com/chalidade/character-3d/main/katalog.json", timeout=30).read())["aset"]
    except Exception:
        return ["pemuda", "warung-bu-tini", "motor-matic", "pohon-pisang"]
    by_id = {a["id"]: a for a in katalog}
    chosen, used, size = [], set(), 0
    def add(a):
        nonlocal size
        if not a or a["id"] in used or len(chosen) >= 7:
            return
        if size + a.get("ukuran", 3000000) > 30000000 and len(chosen) >= 3:
            return
        used.add(a["id"]); size += a.get("ukuran", 3000000); chosen.append(a)
    for i in (explicit or []):
        add(by_id.get(str(i).lower()))
    def find(words, jenis):
        best, bs = None, 0
        for a in katalog:
            if a["id"] in used or (jenis and a["jenis"] != jenis):
                continue
            sc = sum(3 if w in a["id"] else 2 if w in a.get("nama", "").lower() else 0 for w in words)
            if sc:
                sc -= a.get("ukuran", 0) / 20000000
            if sc > bs:
                bs, best = sc, a
        return best
    rules = [(r"pocong", ["pocong"], "hantu"), (r"kuntilanak", ["kuntilanak"], "hantu"),
             (r"hantu|horor|seram|mistis", ["pocong", "kuntilanak"], "hantu"),
             (r"kucing", ["kucing"], "hewan"), (r"ayam", ["ayam"], "hewan"),
             (r"becak", ["becak"], "kendaraan"), (r"motor", ["motor-matic", "motor"], "kendaraan"),
             (r"mobil|angkot|truk|bus", ["mobil", "angkot"], "kendaraan"),
             (r"warung|kios|lapak|jajan|makan|kopi|toko|pasar", ["warung"], "bangunan"),
             (r"sekolah|kelas|guru|murid", ["sekolah"], "bangunan"),
             (r"masjid|musholla", ["masjid", "musholla"], "bangunan"),
             (r"rumah|kos|kampung|desa|gang", ["rumah"], "bangunan"),
             (r"pohon|pisang|mangga|tumbuhan|kebun|sawah|hutan", ["pohon"], None),
             (r"cewek|wanita|perempuan|ibu|gadis", ["wanita", "perempuan", "ibu", "gadis"], "karakter"),
             (r"anak|bocah", ["anak"], "karakter")]
    for pat, words, jenis in rules:
        if re.search(pat, hay):
            add(find(words, jenis))
    if not any(a["jenis"] in ("karakter", "hantu") for a in chosen):
        add(by_id.get("pemuda"))
    if not any(a["jenis"] in ("bangunan", "lapak") for a in chosen):
        add(find(["warung"], "bangunan"))
    if len(chosen) < 4:
        add(find(["pohon"], None))
    return [a["id"] for a in chosen]

def render_aset3d_segment(seg_path, aud, w, h, dur, expr, assets, night, t0):
    """Frame three.js headless -> ffmpeg + audio neural + watermark Nai AI (kredit chalidade di kartu tamat/deskripsi)."""
    import shutil
    fps = 15
    outdir = WORK / ("aset3d-frames-" + seg_path.stem)
    if outdir.exists():
        shutil.rmtree(outdir)
    outdir.mkdir(parents=True)
    segj = WORK / ("aset3d-" + seg_path.stem + ".json")
    segj.write_text(json.dumps({"dur": dur, "w": w, "h": h, "fps": fps, "assets": assets,
                                "expr": expr, "night": night, "t0": t0,
                                "workdir": str((WORK / "aset3d").resolve()),
                                "outdir": str(outdir.resolve())}))
    script = Path(__file__).resolve().parent / "aset3d.mjs"
    run(["node", str(script), str(segj.resolve())])
    run(["ffmpeg", "-y", "-v", "error", "-framerate", str(fps), "-i", str(outdir / "f%05d.jpg"),
         "-i", str(aud), "-vf",
         "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:"
         "text='Nai AI':x=24:y=24:fontsize=28:fontcolor=white:"
         "borderw=3:bordercolor=black@0.75,fps=30,format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-c:a", "aac", "-b:a", "160k", "-t", f"{dur:.2f}", "-shortest", str(seg_path)])
    shutil.rmtree(outdir, ignore_errors=True)

async def render_animasi(job):
    ratio = job.get("ratio", "9:16")
    w, h = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (960, 960)}.get(ratio, (720, 1280))
    scenes = job["scenes"][:600]
    char_voice, counters = {}, {"pria": 0, "wanita": 0}
    for sc in scenes:
        name = sc.get("speaker", "Narator"); gender = sc.get("gender", "pria")
        if name not in char_voice:
            alias = str(sc.get("voice", "")).lower()
            if alias in VOICE_ALIAS:
                char_voice[name] = VOICE_ALIAS[alias]
            else:
                pool = VOICES.get(gender, VOICES["pria"])
                char_voice[name] = pool[counters[gender] % len(pool)]; counters[gender] += 1
    sem = asyncio.Semaphore(6)
    async def do_tts(i, sc):
        out = WORK / f"aud-{i:04d}.mp3"
        expr, _ = expr_of(sc["text"])
        async with sem:
            await tts_one(sc["text"][:600], char_voice[sc.get("speaker", "Narator")], out, expr)
        return out
    audios = await asyncio.gather(*[do_tts(i, sc) for i, sc in enumerate(scenes)])
    style = job.get("style") or job.get("template") or "animasi-3d"
    if style not in STYLES:
        style = "animasi-3d"
    cast_desc, _ = cast_description(scenes, style)
    rig_cast=[]; _seen=set(); _pal={"pria":0,"wanita":3}
    for _sc in scenes:
        _n=_sc.get("speaker","Narator"); _g=_sc.get("gender","pria")
        if _n not in _seen and _n!="Narator":
            _seen.add(_n); rig_cast.append((_n,_g,_pal.get(_g,0))); _pal[_g]=_pal.get(_g,0)+1
    if not rig_cast: rig_cast=[("Narator","pria",0)]
    base_seed = int(hashlib.md5((job.get("title", "") + cast_desc).encode()).hexdigest()[:6], 16)
    uniq_cap = 20  # pasangan pose per adegan unik
    cache, segments, subs, tcur = {}, [], [], 0.0
    ref_img = None
    overlays = {}
    for i, (sc, aud) in enumerate(zip(scenes, audios)):
        dur = max(1.6, probe_dur(aud) + 0.35)
        loc = sc.get("bg") or sc.get("location") or "Indonesian street warung houses motorcycles"
        speaker = sc.get("speaker", "Narator")
        expr, expr_prompt = expr_of(sc["text"])
        if style=="aset-3d":
            seg = WORK / f"seg-{i:04d}.mp4"
            hay_all = (job.get("title","") + " " + " ".join(x.get("text","") + " " + x.get("bg","") for x in scenes)).lower()
            assets = pick_aset3d(hay_all, job.get("assets"))
            render_aset3d_segment(seg, aud, w, h, dur, expr, assets,
                                  bool(re.search(r"malam|horor|hantu|seram", hay_all)), tcur)
            segments.append(seg)
            label = clean_subtitle(sc["text"])
            if sc.get("speaker") and sc["speaker"] != "Narator":
                label = f"{clean_subtitle(sc['speaker'])} {label}"
            subs.append((tcur, tcur + dur, label)); tcur += dur
            print(f"adegan aset-3d {i+1}/{len(scenes)} {dur:.1f}s aset {assets}", flush=True)
            continue
        if style=="dhot-design":
            prompt = (f"{STYLES[style]}. EMPTY background scene with NO people, NO characters, "
                      f"no humans, no animals: {loc}, Indonesian daily life, houses, street, "
                      f"motorbikes, warung, trees, sky, ground in lower third. "
                      f"{'vertical' if h > w else 'wide'} composition. "
                      f"No text, no subtitles, no watermark, no logo.")
        else:
            prompt = (f"{STYLES[style]}. Main characters, EXACTLY the same character design, same hair, "
                              f"same face, same outfit colors in every scene, never change hairstyle: {cast_desc}. "
                              f"{speaker} is in the foreground with {expr_prompt}, mouth open mid-speech, dynamic gesture. "
                              f"Setting: {loc}, Indonesian daily life, real world props, houses, street, motorbikes, warung. "
                              f"{'vertical' if h > w else 'wide'} composition, characters in the upper two thirds. "
                              f"Story moment: {clean_subtitle(sc.get('text',''))[:110]}. "
                              f"No text, no subtitles, no watermark, no logo.")
        # Pose B HANYA beda mata/mulut (pose, gesture, latar persis sama) supaya
        # kedip + jeda dialog natural, tidak ada wajah/badan dobel.
        prompt_b = (prompt + " IDENTICAL pose, identical hand gesture, identical body position, "
                    "identical background and framing, only difference: eyes gently closed blinking "
                    "and mouth closed in a soft smile.")
        if len(cache) >= uniq_cap * 2:
            keys = list(cache.keys())
            bg = cache[keys[(i * 2) % len(keys)]]; bg_b = cache[keys[(i * 2 + 1) % len(keys)]]
        else:
            bg = scene_image(prompt, w, h, cache, base_seed)
            # konsistensi: gambar yang berubah jauh dari referensi diregenerasi sekali
            if ref_img is None:
                ref_img = bg
            elif hist_distance(ref_img, bg) > 0.62:
                cache.pop(hashlib.md5(prompt.encode()).hexdigest()[:12], None)
                bg = scene_image(prompt + " Keep the exact same colors and character design as before.",
                                 w, h, cache, base_seed + 1)
            bg_b = bg if style=="dhot-design" else scene_image(prompt_b, w, h, cache, base_seed)
        if expr not in overlays:
            overlays[expr] = comic_overlay(expr, w, h, WORK / f"fx-{expr}.png")
        seg = WORK / f"seg-{i:04d}.mp4"
        if style=="dhot-design":
            render_rig_segment(bg, aud, seg, w, h, dur, expr, rig_cast, speaker, overlays[expr])
            segments.append(seg)
            label = clean_subtitle(sc["text"])
            if sc.get("speaker") and sc["speaker"] != "Narator":
                label = f"{clean_subtitle(sc['speaker'])} {label}"
            subs.append((tcur, tcur + dur, label)); tcur += dur
            print(f"adegan rig {i+1}/{len(scenes)} {dur:.1f}s ekspresi {expr}", flush=True)
            continue
        # Gerakan NATURAL v6: satu pose utama, transformasi berlapis halus.
        # - Napas: naik-turun lambat tidak beraturan (2 sinus beda frekuensi).
        # - Anggukan mengikuti ritme bicara: burst kecil yang meluruh tiap
        #   frasa, bukan getaran konstan. Miring kepala sangat kecil.
        # - Kamera: pan/zoom jauh lebih pelan dari v5 (tidak robotik).
        # - Pose B (mata/mulut tertutup, pose sama) hanya muncul sebagai
        #   kedip singkat timing wajar + di jeda akhir dialog. Tidak ada
        #   morph/crossfade terus-terusan, jadi tidak ada wajah dobel.
        ph = i * 1.37
        breath = f"(sin(t*1.45+{ph:.2f})*0.7+sin(t*0.83+{ph+1.1:.2f})*0.3)"
        nod = f"(sin(t*6.3+{ph:.2f})*exp(-mod(t+{ph:.2f},1.9)*1.6))"
        sway = f"(sin(t*0.62+{ph:.2f})*0.7+sin(t*1.13+{ph+2.0:.2f})*0.3)"
        crop_x = f"(iw-ow)/2+{sway}*{w*0.006:.1f}"
        crop_y = f"(ih-oh)/2+{breath}*{h*0.0035:.1f}+{nod}*{h*0.0028:.1f}"
        rot = f"0.0045*sin(t*0.71+{ph:.2f})+0.0035*sin(t*2.05+{ph:.2f})*exp(-mod(t+{ph:.2f},1.9)*1.6)"
        # kedip: interval tidak beraturan 2,6-4,4 dtk, durasi 0,14 dtk
        fades = []
        bt = 1.1 + (i % 3) * 0.7
        k = 0
        while bt < dur - 0.75:
            fades.append(f"fade=t=in:st={bt:.2f}:d=0.06:alpha=1")
            fades.append(f"fade=t=out:st={bt + 0.08:.2f}:d=0.06:alpha=1")
            bt += 2.6 + ((i * 7 + k * 3) % 5) * 0.45
            k += 1
        # jeda akhir dialog: pose istirahat masuk halus 0,3 dtk terakhir
        if dur > 1.2:
            fades.append(f"fade=t=in:st={dur - 0.55:.2f}:d=0.30:alpha=1")
        fade_chain = ",".join(fades) if fades else "null"
        # efek komik hanya momen awal adegan, lalu hilang
        fx_chain = "fade=t=in:st=0.05:d=0.20:alpha=1"
        if dur > 1.8:
            fx_chain += ",fade=t=out:st=1.35:d=0.45:alpha=1"
        fc = (
            f"[0:v]scale={int(w*1.12)}:{int(h*1.12)},"
            f"crop={w}:{h}:x='{crop_x}':y='{crop_y}',"
            f"rotate='{rot}':ow={w}:oh={h}:c=black@0,fps=30,format=yuv420p[pa];"
            f"[1:v]scale={int(w*1.12)}:{int(h*1.12)},"
            f"crop={w}:{h}:x='{crop_x}':y='{crop_y}',"
            f"rotate='{rot}':ow={w}:oh={h}:c=black@0,fps=30,format=rgba,{fade_chain}[pb];"
            f"[pa][pb]overlay=0:0:shortest=1[base];"
            f"[2:v]format=rgba,{fx_chain}[fx];"
            f"[base][fx]overlay=0:0:shortest=1[v];"
            f"[3:a]loudnorm=I=-16:TP=-1.5:LRA=11,acompressor=threshold=-18dB:ratio=3:attack=5:release=120,apad[a]")
        run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(bg), "-loop", "1", "-i", str(bg_b),
             "-loop", "1", "-i", str(overlays[expr]), "-i", str(aud),
             "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "160k", str(seg)])
        segments.append(seg)
        label = clean_subtitle(sc["text"])
        if sc.get("speaker") and sc["speaker"] != "Narator":
            label = f"{clean_subtitle(sc['speaker'])} {label}"
        subs.append((tcur, tcur + dur, label)); tcur += dur
        print(f"adegan {i+1}/{len(scenes)} {dur:.1f}s ekspresi {expr} total {tcur/60:.1f} menit", flush=True)
    chunks = []
    for ci in range(0, len(segments), 40):
        part = segments[ci:ci+40]
        lst = WORK / f"list-{ci}.txt"
        lst.write_text("\n".join(f"file '{s.resolve()}'" for s in part))
        chunk = WORK / f"chunk-{ci}.mp4"
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(chunk)])
        chunks.append(chunk)
    lst = WORK / "list-all.txt"
    lst.write_text("\n".join(f"file '{c.resolve()}'" for c in chunks))
    joined = WORK / "joined.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])
    # subtitle ASS karaoke per kata, bersih tanpa tanda baca
    ass = WORK / "subs.ass"
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Outline, Shadow, Alignment, MarginV\n"
            "Style: Sub,DejaVu Sans,%d,&H0000FFFF,&H00FFFFFF,&H00000000,&H64000000,-1,4,1,2,%d\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Text\n") % (w, h, max(34, w // 16), int(h * 0.055))
    lines = [head]
    for a, b, t in subs:
        words = t.split()
        if not words:
            continue
        per = max(8, int((b - a) * 100 / len(words)))
        kara = " ".join("{\\k%d}%s" % (per, ass_escape(word)) for word in words)
        lines.append(f"Dialogue: 0,{fmt_ass(a)},{fmt_ass(b)},Sub,{kara}")
    if style in ("aset-3d", "animasi-3d") and subs:
        _end = subs[-1][1]
        lines.append(f"Dialogue: 1,{fmt_ass(max(0, _end - 2.5))},{fmt_ass(_end)},Sub,{{\\an8}}Aset 3D oleh chalidade github.com/chalidade/character-3d")
    ass.write_text("\n".join(lines), encoding="utf-8")
    total = probe_dur(joined)
    music = make_music_loop(WORK / "musik.wav")
    final = WORK / "hasil.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-i", str(joined),
         "-stream_loop", "-1", "-i", str(music),
         "-filter_complex",
         f"[0:v]ass={ass}[v];[1:a]volume=0.10,atrim=0:{total:.2f}[m];"
         f"[m][0:a]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=300[duck];"
         f"[0:a][duck]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-15:TP=-1.5:LRA=11[a]",
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(final)])
    return final


def render_edit(job):
    edit = job["edit"]; url = edit["url"]
    src = WORK / "sumber.mp4"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=300) as r, open(src, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk: break
            f.write(chunk)
    cur = src
    for i, op in enumerate(edit.get("ops", [])):
        out = WORK / f"edit-{i}.mp4"; a = op.get("action")
        if a == "trim":
            run(["ffmpeg", "-y", "-v", "error", "-ss", str(op.get("start", 0)), "-i", str(cur),
                 "-t", str(op.get("duration", 60)), "-c", "copy", str(out)])
        elif a == "ratio":
            w, h = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (960, 960)}.get(op.get("ratio", "9:16"), (720, 1280))
            run(["ffmpeg", "-y", "-v", "error", "-i", str(cur), "-vf",
                 f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
                 "-c:a", "copy", str(out)])
        elif a == "compress":
            run(["ffmpeg", "-y", "-v", "error", "-i", str(cur), "-c:v", "libx264", "-preset", "medium",
                 "-crf", str(op.get("quality", 28)), "-c:a", "aac", "-b:a", "96k", str(out)])
        elif a == "speed":
            s = float(op.get("speed", 1))
            run(["ffmpeg", "-y", "-v", "error", "-i", str(cur), "-filter_complex",
                 f"[0:v]setpts={1/s:.3f}*PTS[v];[0:a]atempo={min(2,max(0.5,s)):.3f}[a]",
                 "-map", "[v]", "-map", "[a]", str(out)])
        else:
            raise ValueError(f"aksi edit tidak dikenal: {a}")
        cur = out
    final = WORK / "hasil.mp4"
    if cur != final:
        run(["ffmpeg", "-y", "-v", "error", "-i", str(cur), "-c", "copy", "-movflags", "+faststart", str(final)])
    return final

async def main():
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    WORK.mkdir(parents=True, exist_ok=True)
    # normalisasi chapters -> scenes
    if job.get("chapters") and not job.get("scenes"):
        scenes = []
        for ch in job["chapters"]:
            for line in ch.get("lines", []):
                if isinstance(line, str):
                    parts = [p.strip() for p in line.split("|")]
                    scenes.append({"speaker": parts[0] if parts else "Narator",
                                   "gender": parts[1] if len(parts) > 1 else "pria",
                                   "text": parts[2] if len(parts) > 2 else line,
                                   "bg": parts[3] if len(parts) > 3 else ch.get("location", "")})
                else:
                    line.setdefault("bg", ch.get("location", "")); scenes.append(line)
        job["scenes"] = scenes
    final = render_edit(job) if job.get("edit") else await render_animasi(job)
    dur = probe_dur(final)
    print(json.dumps({"ok": True, "file": str(final), "duration_sec": round(dur, 1),
                      "size_mb": round(final.stat().st_size / 1e6, 2)}))

if __name__ == "__main__":
    asyncio.run(main())
