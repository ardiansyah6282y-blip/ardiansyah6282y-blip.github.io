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
    "pria": ["en-US-AndrewMultilingualNeural", "id-ID-ArdiNeural", "en-US-BrianMultilingualNeural",
             "en-US-ChristopherNeural", "en-US-GuyNeural", "en-US-EricNeural", "en-GB-RyanNeural"],
    "wanita": ["en-US-AvaMultilingualNeural", "en-US-EmmaMultilingualNeural", "fil-PH-BlessicaNeural",
               "en-US-AriaNeural", "en-US-JennyNeural", "id-ID-GadisNeural", "en-GB-SoniaNeural"],
}
VOICE_ALIAS = {"andrew": VOICES["pria"][0], "ardi": VOICES["pria"][1], "brian": VOICES["pria"][2],
               "christopher": VOICES["pria"][3], "guy": VOICES["pria"][4], "eric": VOICES["pria"][5],
               "ryan": VOICES["pria"][6], "ava": VOICES["wanita"][0], "emma": VOICES["wanita"][1],
               "blessica": VOICES["wanita"][2], "aria": VOICES["wanita"][3], "jenny": VOICES["wanita"][4],
               "yasmin": VOICES["wanita"][5], "sonia": VOICES["wanita"][6], "narator": VOICES["pria"][0]}

def run(cmd, **kw):
    print("+", " ".join(str(c)[:120] for c in cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)

def probe_dur(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                   "-of", "csv=p=0", str(path)])
    return float(out.strip() or 0)

async def tts_one(text, voice, out):
    import edge_tts
    last = None
    # fallback: suara neural lain sesama gender, tidak pernah Google TTS
    gender = "wanita" if voice in VOICES["wanita"] else "pria"
    tries = [voice] + [v for v in VOICES[gender] if v != voice]
    for v in tries:
        try:
            await edge_tts.Communicate(text, v, rate="+2%").save(str(out))
            if out.exists() and out.stat().st_size > 1000:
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
                return v
        except Exception as e:
            last = e
    raise RuntimeError(f"TTS gagal semua suara neural: {last}")

STYLES = {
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

async def render_animasi(job):
    ratio = job.get("ratio", "9:16")
    w, h = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (960, 960)}.get(ratio, (720, 1280))
    scenes = job["scenes"][:600]
    # suara beda per karakter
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
    # TTS paralel terbatas
    sem = asyncio.Semaphore(6)
    async def do_tts(i, sc):
        out = WORK / f"aud-{i:04d}.mp3"
        async with sem:
            await tts_one(sc["text"][:600], char_voice[sc.get("speaker", "Narator")], out)
        return out
    audios = await asyncio.gather(*[do_tts(i, sc) for i, sc in enumerate(scenes)])
    style = job.get("style") or job.get("template") or "animasi-3d"
    if style not in STYLES:
        style = "animasi-3d"
    cast_desc, _ = cast_description(scenes, style)
    base_seed = int(hashlib.md5((job.get("title", "") + cast_desc).encode()).hexdigest()[:6], 16)
    # hemat kuota gambar: maks ~28 gambar unik per job, adegan sejenis memakai
    # ulang gambar lokasi+pembicara yang sama dengan variasi aksi bergilir
    uniq_cap = 28
    cache, segments, subs, tcur = {}, [], [], 0.0
    for i, (sc, aud) in enumerate(zip(scenes, audios)):
        dur = max(1.6, probe_dur(aud) + 0.35)
        loc = sc.get("bg") or sc.get("location") or "Indonesian street warung houses motorcycles"
        speaker = sc.get("speaker", "Narator")
        variant = i % 6
        prompt = (f"{STYLES[style]}. Main characters, keep exactly the same character design "
                  f"in every scene: {cast_desc}. {speaker} is in the foreground "
                  f"{ACTIONS[variant]}, mouth open speaking. Setting: {loc}, Indonesian daily life, "
                  f"real world props, houses, street, motorbikes, warung. "
                  f"{'vertical' if h > w else 'wide'} composition, characters in the upper two thirds. "
                  f"Story moment: {sc.get('text','')[:110]}. "
                  f"No text, no subtitles, no watermark, no logo.")
        if len(cache) >= uniq_cap:
            # pakai ulang gambar yang sudah ada secara bergilir
            keys = list(cache.keys())
            bg = cache[keys[i % len(keys)]]
        else:
            bg = scene_image(prompt, w, h, cache, base_seed + variant * 7)
        seg = WORK / f"seg-{i:04d}.mp4"
        frames = int(dur * 24)
        run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(bg), "-i", str(aud),
             "-filter_complex",
             f"[0:v]scale={w*2}:{h*2},zoompan=z='min(1+0.0006*on,1.12)':d={frames}:s={w}x{h}:fps=24,"
             f"format=yuv420p[v];[1:a]apad[a]",
             "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "128k", str(seg)])
        segments.append(seg)
        label = f"{sc.get('speaker','')}: {sc['text']}" if sc.get("speaker") and sc["speaker"] != "Narator" else sc["text"]
        subs.append((tcur, tcur + dur, label)); tcur += dur
        print(f"adegan {i+1}/{len(scenes)} {dur:.1f}s total {tcur/60:.1f} menit", flush=True)
    # gabung per babak (chunk 40 adegan) lalu gabung akhir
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
    # subtitle ASS + musik latar pelan hasil sintesis
    ass = WORK / "subs.ass"
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, Outline, Shadow, Alignment, MarginV\n"
            "Style: Sub,DejaVu Sans,%d,&H00FFFFFF,&H00000000,&H64000000,-1,3,1,2,%d\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Text\n") % (w, h, max(30, w // 18), int(h * 0.06))
    lines = [head] + [f"Dialogue: 0,{fmt_ass(a)},{fmt_ass(b)},Sub,{ass_escape(t)}" for a, b, t in subs]
    ass.write_text("\n".join(lines), encoding="utf-8")
    total = probe_dur(joined)
    final = WORK / "hasil.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-i", str(joined),
         "-f", "lavfi", "-i", f"sine=frequency=220:duration={total:.1f}",
         "-f", "lavfi", "-i", f"sine=frequency=330:duration={total:.1f}",
         "-filter_complex",
         f"[0:v]ass={ass}[v];[1:a][2:a]amix=inputs=2,volume=0.015[m];[0:a][m]amix=inputs=2:duration=first[a]",
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
         "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(final)])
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
