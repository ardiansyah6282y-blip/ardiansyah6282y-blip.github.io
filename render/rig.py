#!/usr/bin/env python3
"""Rig tulang cut-out 2D (keluarga DragonBones/Spine) untuk Nai AI.

Karakter digambar per bagian berlapis (kepala, rambut, badan, lengan atas,
lengan bawah, tangan, paha, betis, sepatu, mulut viseme, mata kedip) dan
sendinya digerakkan prosedural mengikuti emosi + amplitudo suara. Ini teknik
animasi tangan kartun 2D beneran: yang bergerak anggota badannya, bukan
kamera. Jalan CPU murni (PIL), cocok GitHub Actions dan 30 menit bertahap.
"""
import math
from PIL import Image, ImageDraw

OUTLINE = (28, 22, 30, 255)
SKIN = (255, 205, 160, 255)
SKIN_SH = (240, 178, 128, 255)
HAIR = (38, 30, 44, 255)
HAIR_HI = (92, 74, 104, 255)

PALETTES = [
    # shirt, pants/skirt, shoes, accent
    ((248, 250, 252, 255), (100, 116, 139, 255), (30, 30, 38, 255), (220, 38, 38, 255)),
    ((56, 189, 248, 255), (30, 58, 138, 255), (248, 250, 252, 255), (250, 204, 21, 255)),
    ((251, 146, 60, 255), (55, 65, 81, 255), (248, 250, 252, 255), (22, 163, 74, 255)),
    ((244, 114, 182, 255), (124, 58, 237, 255), (248, 250, 252, 255), (250, 204, 21, 255)),
]


def _rot(p, c, a):
    ca, sa = math.cos(a), math.sin(a)
    x, y = p[0] - c[0], p[1] - c[1]
    return (c[0] + x * ca - y * sa, c[1] + x * sa + y * ca)


def _limb(d, p0, p1, w0, w1, fill, outline_w):
    """Segmen anggota badan meruncing dengan outline tebal + highlight."""
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    L = math.hypot(dx, dy) or 1
    nx, ny = -dy / L, dx / L
    pts = [(p0[0] + nx * w0 / 2, p0[1] + ny * w0 / 2),
           (p1[0] + nx * w1 / 2, p1[1] + ny * w1 / 2),
           (p1[0] - nx * w1 / 2, p1[1] - ny * w1 / 2),
           (p0[0] - nx * w0 / 2, p0[1] - ny * w0 / 2)]
    d.polygon(pts, fill=fill)
    d.line(pts + [pts[0]], fill=OUTLINE, width=outline_w, joint="curve")
    # sendi bulat supaya sambungan mulus saat menekuk
    for p, w in ((p0, w0), (p1, w1)):
        d.ellipse([p[0] - w / 2, p[1] - w / 2, p[0] + w / 2, p[1] + w / 2], fill=fill)
    # highlight sisi atas
    hl = [(p0[0] + nx * w0 * 0.28, p0[1] + ny * w0 * 0.28),
          (p1[0] + nx * w1 * 0.28, p1[1] + ny * w1 * 0.28)]
    d.line(hl, fill=(255, 255, 255, 70), width=max(2, outline_w))


def _hand(d, p, r, ang, ow):
    d.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=SKIN, outline=OUTLINE, width=ow)
    for i in (-1, 0, 1):
        a = ang + i * 0.42
        tip = (p[0] + math.cos(a) * r * 1.25, p[1] + math.sin(a) * r * 1.25)
        d.line([p, tip], fill=OUTLINE, width=max(2, ow))
        d.line([p, tip], fill=SKIN, width=max(2, ow - 1))
        d.ellipse([tip[0] - r * 0.34, tip[1] - r * 0.34, tip[0] + r * 0.34, tip[1] + r * 0.34],
                  fill=SKIN, outline=OUTLINE, width=max(2, ow - 1))


def _shoe(d, p, s, flip, color, ow):
    w, h = s * 0.175, s * 0.075
    x0 = p[0] - w * 0.35 if flip > 0 else p[0] - w * 0.65
    d.rounded_rectangle([x0, p[1] - h, x0 + w, p[1] + h * 0.35], radius=h * 0.55,
                        fill=color, outline=OUTLINE, width=ow)
    d.line([(x0, p[1] + h * 0.35), (x0 + w, p[1] + h * 0.35)], fill=(248, 250, 252, 255), width=ow + 2)


def pose_angles(expr, t, amp, phase=0.0):
    """Sudut sendi per emosi. Semua gerakan easing sinus berlapis, tidak linear."""
    tt = t + phase
    talk = amp
    a = {
        "lean": math.sin(tt * 1.5) * 0.03 + talk * 0.05 * math.sin(tt * 7.0),
        "head_tilt": math.sin(tt * 0.9) * 0.06 + talk * 0.10 * math.sin(tt * 6.3),
        "head_nod": talk * 0.10 * abs(math.sin(tt * 6.3)) + math.sin(tt * 1.45) * 0.02,
        "bounce": abs(math.sin(tt * 2.2)) * 0.012 + talk * 0.02 * abs(math.sin(tt * 6.3)),
        # lengan: bahu (dari vertikal bawah), siku tekukan
        "sh_l": 0.38 + math.sin(tt * 1.7) * 0.10, "el_l": -0.55 - talk * 0.5 * (0.5 + 0.5 * math.sin(tt * 6.3)),
        "sh_r": -0.38 - math.sin(tt * 1.7 + 1.2) * 0.10, "el_r": 0.55 + talk * 0.5 * (0.5 + 0.5 * math.sin(tt * 6.3 + 2.4)),
        "hip_l": 0.10 + math.sin(tt * 1.3) * 0.03, "knee_l": 0.08,
        "hip_r": -0.10 - math.sin(tt * 1.3) * 0.03, "knee_r": 0.08,
        "squash": 1.0 + math.sin(tt * 2.9) * 0.012,
    }
    if expr == "ketawa":
        a.update(bounce=abs(math.sin(tt * 7.5)) * 0.045, lean=-0.10 + math.sin(tt * 7.5) * 0.05,
                 head_tilt=math.sin(tt * 7.5) * 0.14, head_nod=0.16,
                 sh_l=0.95, el_l=-1.85 + math.sin(tt * 7.5) * 0.25,
                 sh_r=-0.95, el_r=1.85 - math.sin(tt * 7.5) * 0.25,
                 squash=1.0 + math.sin(tt * 15) * 0.03)
    elif expr == "panik":
        w = math.sin(tt * 16)
        a.update(bounce=abs(math.sin(tt * 9)) * 0.05, lean=0.06 * w,
                 head_tilt=0.18 * math.sin(tt * 11), head_nod=0.05,
                 sh_l=2.75 + w * 0.45, el_l=-0.5 - abs(w) * 0.7,
                 sh_r=-2.75 - w * 0.45, el_r=0.5 + abs(w) * 0.7,
                 hip_l=0.28, knee_l=0.35, hip_r=-0.28, knee_r=0.35)
    elif expr == "kaget":
        j = math.exp(-t * 3.5)  # lompat kaget di awal adegan
        a.update(bounce=0.10 * j + abs(math.sin(tt * 5)) * 0.015, lean=-0.08,
                 head_tilt=0.10, head_nod=-0.06,
                 sh_l=1.55, el_l=-2.45, sh_r=-1.55, el_r=2.45)
    elif expr == "mikir":
        a.update(lean=0.07, head_tilt=0.20 + math.sin(tt * 0.8) * 0.05, head_nod=0.14,
                 sh_l=0.30, el_l=-0.35, sh_r=-0.72, el_r=2.55,
                 hip_l=0.16, knee_l=0.22, hip_r=-0.20, knee_r=0.05)
    elif expr == "marah":
        a.update(lean=0.16 + talk * 0.06 * math.sin(tt * 9), head_tilt=-0.06, head_nod=0.08,
                 sh_l=0.55, el_l=-1.9, sh_r=-1.85 + talk * 0.22 * math.sin(tt * 9), el_r=0.12,
                 hip_l=0.24, knee_l=0.18, hip_r=-0.24, knee_r=0.18)
    elif expr == "sedih":
        a.update(bounce=0.0, lean=0.14, head_tilt=0.10, head_nod=0.30,
                 sh_l=0.22, el_l=-0.18, sh_r=-0.22, el_r=0.18, squash=0.985)
    elif expr == "jalan":
        s = math.sin(tt * 6.8)
        a.update(bounce=abs(math.cos(tt * 6.8)) * 0.035, lean=0.10,
                 head_tilt=s * 0.05, head_nod=0.05,
                 sh_l=0.42 + s * 0.65, el_l=-0.7 - max(0, -s) * 0.5,
                 sh_r=-0.42 + s * 0.65, el_r=0.7 + max(0, s) * 0.5,
                 hip_l=s * 0.46, knee_l=max(0.0, math.sin(tt * 6.8 + 2.2)) * 0.85,
                 hip_r=-s * 0.46, knee_r=max(0.0, math.sin(tt * 6.8 + 2.2 + math.pi)) * 0.85)
    elif expr == "lambai":
        a.update(sh_r=-2.85 + math.sin(tt * 9) * 0.5, el_r=0.35 + math.sin(tt * 9) * 0.45,
                 bounce=abs(math.sin(tt * 4.5)) * 0.03, head_tilt=0.12)
    return a


def draw_character(base, cx, ground, s, gender="pria", expr="ngobrol", t=0.0,
                   amp=0.0, phase=0.0, palette=0, flip=1, blink=0.0):
    """Gambar karakter rig di atas base RGBA. s = tinggi karakter px.
    amp 0..1 amplitudo suara (mulut + gestur). blink 0..1."""
    shirt, pants, shoe_c, accent = PALETTES[palette % len(PALETTES)]
    a = pose_angles(expr, t, amp, phase)
    ow = max(3, int(s * 0.011))
    bounce = a["bounce"] * s
    hip_y = ground - s * 0.46 - bounce
    hip = (cx, hip_y)
    # bayangan tanah
    sh = Image.new("RGBA", base.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.ellipse([cx - s * 0.30, ground - s * 0.035, cx + s * 0.30, ground + s * 0.035],
               fill=(0, 0, 0, 85))
    base.alpha_composite(sh)
    d = ImageDraw.Draw(base)
    lean = a["lean"] * flip

    def joint(p, ang, length):
        return (p[0] + math.sin(ang) * length * flip, p[1] + math.cos(ang) * length)

    # --- kaki (belakang dulu) ---
    for side in ("r", "l"):
        hip_p = (cx + (s * 0.085 if side == "l" else -s * 0.085) * flip, hip_y)
        knee = joint(hip_p, a[f"hip_{side}"], s * 0.235)
        ankle = joint(knee, a[f"hip_{side}"] - a[f"knee_{side}"], s * 0.225)
        if gender == "wanita":
            _limb(d, knee, ankle, s * 0.085, s * 0.065, SKIN, ow)
            _limb(d, hip_p, knee, s * 0.13, s * 0.10, pants, ow)
        else:
            _limb(d, hip_p, knee, s * 0.145, s * 0.115, pants, ow)
            _limb(d, knee, ankle, s * 0.115, s * 0.085, pants, ow)
            # manset celana
            d.ellipse([ankle[0] - s * 0.05, ankle[1] - s * 0.035,
                       ankle[0] + s * 0.05, ankle[1] + s * 0.035], fill=pants, outline=OUTLINE, width=ow)
        _shoe(d, (ankle[0], ground - bounce * 0.4 if expr != "jalan" else ankle[1] + s * 0.02),
              s, flip, shoe_c, ow)

    # --- rambut panjang belakang (cewek) ---
    shoulder_y = hip_y - s * 0.30
    neck = (cx + math.sin(lean) * s * 0.30, shoulder_y)
    head_c = (neck[0] + math.sin(lean + a["head_tilt"]) * s * 0.16,
              neck[1] - s * 0.205 + a["head_nod"] * s * 0.05)
    hr = s * 0.205  # radius kepala besar ala kartun
    if gender == "wanita":
        sway = math.sin(t * 2.1 + phase) * s * 0.02
        pts = []
        for i in range(13):
            ang = math.pi * (0.95 + i / 12 * 1.1)
            pts.append((head_c[0] + math.cos(ang) * hr * 1.28 + sway * (i / 12),
                        head_c[1] + math.sin(ang) * hr * 0.4 + (i / 12) * s * 0.42))
        for i in range(12, -1, -1):
            ang = math.pi * (0.95 + i / 12 * 1.1)
            pts.append((head_c[0] - math.cos(ang) * hr * 1.28 + sway * (i / 12),
                        head_c[1] + math.sin(ang) * hr * 0.4 + (i / 12) * s * 0.42))
        d.polygon(pts, fill=HAIR)
        d.line(pts + [pts[0]], fill=OUTLINE, width=ow, joint="curve")

    # --- lengan belakang (kanan karakter) ---
    def arm(side):
        sh_p = (neck[0] + (s * 0.155 if side == "l" else -s * 0.155) * flip, shoulder_y + s * 0.02)
        elb = joint(sh_p, a[f"sh_{side}"], s * 0.20)
        wrist = joint(elb, a[f"sh_{side}"] + a[f"el_{side}"], s * 0.185)
        _limb(d, sh_p, elb, s * 0.105, s * 0.085, shirt, ow)          # lengan baju
        _limb(d, elb, wrist, s * 0.088, s * 0.070, SKIN, ow)         # lengan bawah
        _hand(d, wrist, s * 0.052, a[f"sh_{side}"] + a[f"el_{side}"] + math.pi / 2, ow)
        return sh_p
    arm("r")

    # --- badan ---
    sq = a["squash"]
    bw_top, bw_bot = s * 0.165, s * 0.150
    torso = [(neck[0] - bw_top * flip, shoulder_y - s * 0.01),
             (neck[0] + bw_top * flip, shoulder_y - s * 0.01),
             (hip[0] + bw_bot * flip, hip_y + s * 0.045),
             (hip[0] - bw_bot * flip, hip_y + s * 0.045)]
    torso = [(x, shoulder_y + (y - shoulder_y) * sq) for x, y in torso]
    d.polygon(torso, fill=shirt)
    d.line(torso + [torso[0]], fill=OUTLINE, width=ow + 1, joint="curve")
    # bayangan sisi + highlight dada
    dark = tuple(int(c * 0.82) for c in shirt[:3]) + (255,)
    d.polygon([torso[1], torso[2], (hip[0] + bw_bot * 0.35 * flip, hip_y + s * 0.045),
               (neck[0] + bw_top * 0.35 * flip, shoulder_y)], fill=dark)
    # kerah V + dasi/aksen + saku + kancing
    d.polygon([(neck[0] - s * 0.075 * flip, shoulder_y), (neck[0] + s * 0.075 * flip, shoulder_y),
               (neck[0], shoulder_y + s * 0.10)], fill=SKIN, outline=OUTLINE, width=ow)
    d.polygon([(neck[0] - s * 0.030 * flip, shoulder_y + s * 0.055),
               (neck[0] + s * 0.030 * flip, shoulder_y + s * 0.055),
               (neck[0] + s * 0.018 * flip, shoulder_y + s * 0.20),
               (neck[0], shoulder_y + s * 0.24),
               (neck[0] - s * 0.018 * flip, shoulder_y + s * 0.20)], fill=accent, outline=OUTLINE, width=ow)
    for i in range(3):
        by = shoulder_y + s * (0.13 + i * 0.065)
        d.ellipse([neck[0] + s * 0.085 * flip - 3, by - 3, neck[0] + s * 0.085 * flip + 3, by + 3],
                  fill=(71, 85, 105, 255))
    if gender == "wanita":
        # rok berlipit di atas pinggul
        skirt = [(hip[0] - s * 0.17 * flip, hip_y - s * 0.06), (hip[0] + s * 0.17 * flip, hip_y - s * 0.06),
                 (hip[0] + s * 0.27 * flip, hip_y + s * 0.16), (hip[0] - s * 0.27 * flip, hip_y + s * 0.16)]
        d.polygon(skirt, fill=pants)
        d.line(skirt + [skirt[0]], fill=OUTLINE, width=ow + 1, joint="curve")
        for i in (-2, -1, 0, 1, 2):
            d.line([(hip[0] + i * s * 0.055 * flip, hip_y - s * 0.05),
                    (hip[0] + i * s * 0.085 * flip, hip_y + s * 0.15)], fill=(0, 0, 0, 45), width=ow)

    # --- lengan depan ---
    arm("l")

    # --- leher + kepala ---
    d.rectangle([neck[0] - s * 0.045, neck[1] - s * 0.09, neck[0] + s * 0.045, neck[1] + s * 0.02],
                fill=SKIN_SH, outline=OUTLINE, width=ow)
    tilt = a["head_tilt"] * flip
    # telinga
    for sgn in (-1, 1):
        ep = _rot((head_c[0] + sgn * hr * 0.96, head_c[1] + hr * 0.12), head_c, tilt)
        d.ellipse([ep[0] - hr * 0.16, ep[1] - hr * 0.20, ep[0] + hr * 0.16, ep[1] + hr * 0.20],
                  fill=SKIN, outline=OUTLINE, width=ow)
    # wajah
    face = []
    for i in range(37):
        ang = i / 36 * math.pi * 2
        rx, ry = hr * (0.92 + 0.08 * math.cos(ang)), hr * 1.02
        face.append(_rot((head_c[0] + math.cos(ang) * rx, head_c[1] + math.sin(ang) * ry), head_c, tilt))
    d.polygon(face, fill=SKIN)
    d.line(face + [face[0]], fill=OUTLINE, width=ow + 1, joint="curve")
    # pipi merona
    for sgn in (-1, 1):
        cp = _rot((head_c[0] + sgn * hr * 0.58, head_c[1] + hr * 0.34), head_c, tilt)
        d.ellipse([cp[0] - hr * 0.20, cp[1] - hr * 0.11, cp[0] + hr * 0.20, cp[1] + hr * 0.11],
                  fill=(251, 146, 160, 110))

    def fp(dx, dy):
        return _rot((head_c[0] + dx * hr * flip, head_c[1] + dy * hr), head_c, tilt)

    # mata
    eye_open = 1.0 - blink
    if expr == "ketawa":
        eye_open = min(eye_open, 0.12)
    look = math.sin(t * 0.7 + phase) * 0.10
    for sgn in (-1, 1):
        ep = fp(sgn * 0.36, -0.08)
        ew, eh = hr * 0.21, hr * 0.30 * max(0.06, eye_open)
        if expr in ("kaget", "panik"):
            ew, eh = hr * 0.25, hr * 0.36 * max(0.06, eye_open)
        d.ellipse([ep[0] - ew, ep[1] - eh, ep[0] + ew, ep[1] + eh],
                  fill=(255, 255, 255, 255), outline=OUTLINE, width=ow)
        if eye_open > 0.25:
            ip = (ep[0] + look * hr * flip, ep[1] + hr * 0.03)
            ir = hr * 0.115
            d.ellipse([ip[0] - ir, ip[1] - ir * 1.15, ip[0] + ir, ip[1] + ir * 1.15], fill=(92, 52, 28, 255))
            d.ellipse([ip[0] - ir * 0.55, ip[1] - ir * 0.65, ip[0] + ir * 0.55, ip[1] + ir * 0.65],
                      fill=(18, 14, 20, 255))
            d.ellipse([ip[0] - ir * 0.45, ip[1] - ir * 0.75, ip[0] + ir * 0.05, ip[1] - ir * 0.25],
                      fill=(255, 255, 255, 255))
            d.ellipse([ip[0] + ir * 0.25, ip[1] + ir * 0.30, ip[0] + ir * 0.60, ip[1] + ir * 0.62],
                      fill=(255, 255, 255, 200))
        if gender == "wanita":  # bulu mata
            for k in range(3):
                lp = fp(sgn * (0.50 + k * 0.05), -0.30 + k * 0.07)
                d.line([fp(sgn * 0.44, -0.24 + k * 0.06), lp], fill=OUTLINE, width=ow)
    # alis ekspresif
    brow = {"panik": (-0.62, 0.35), "kaget": (-0.66, 0.05), "marah": (-0.40, -0.55),
            "sedih": (-0.55, 0.45), "mikir": (-0.52, 0.18), "ketawa": (-0.58, 0.10)}.get(expr, (-0.52, 0.08))
    for sgn in (-1, 1):
        p0 = fp(sgn * 0.14, brow[0] + (brow[1] * 0.22 if sgn > 0 else 0))
        p1 = fp(sgn * 0.56, brow[0] - brow[1] * 0.22)
        mid = fp(sgn * 0.35, brow[0] - 0.07)
        d.line([p0, mid, p1], fill=OUTLINE, width=ow + 2, joint="curve")
    # hidung mungil
    np_ = fp(0.02, 0.22)
    d.arc([np_[0] - hr * 0.09, np_[1] - hr * 0.10, np_[0] + hr * 0.09, np_[1] + hr * 0.10],
          start=300, end=120, fill=SKIN_SH, width=ow)
    # mulut viseme dari amplitudo
    mp = fp(0, 0.52)
    open_amt = amp
    if expr == "ketawa":
        open_amt = max(0.75, amp)
    elif expr in ("kaget", "panik"):
        open_amt = max(0.65, amp)
    mw = hr * (0.34 if expr != "kaget" else 0.22)
    mh = hr * (0.05 + open_amt * 0.34)
    if expr == "sedih":
        d.arc([mp[0] - mw, mp[1] - mh, mp[0] + mw, mp[1] + mh * 2.2], start=200, end=340,
              fill=OUTLINE, width=ow + 1)
    elif open_amt < 0.12:
        d.arc([mp[0] - mw, mp[1] - mh * 2.4, mp[0] + mw, mp[1] + mh], start=15, end=165,
              fill=OUTLINE, width=ow + 1)
    else:
        d.ellipse([mp[0] - mw, mp[1] - mh * 0.55, mp[0] + mw, mp[1] + mh],
                  fill=(124, 45, 58, 255), outline=OUTLINE, width=ow)
        # gigi atas + lidah
        d.pieslice([mp[0] - mw, mp[1] - mh * 0.55, mp[0] + mw, mp[1] + mh * 0.35],
                   start=180, end=360, fill=(255, 255, 255, 255))
        d.ellipse([mp[0] - mw * 0.55, mp[1] + mh * 0.35, mp[0] + mw * 0.55, mp[1] + mh * 0.98],
                  fill=(244, 114, 140, 255))
        d.line([(mp[0] - mw, mp[1] - mh * 0.05), (mp[0] + mw, mp[1] - mh * 0.05)],
               fill=OUTLINE, width=max(2, ow - 1))
    # rambut depan swoop berlapis
    hair_pts = []
    for i in range(25):
        u = i / 24
        ang = math.pi * (1.02 - u * 1.04)
        wob = math.sin(u * 9 + phase) * hr * 0.045
        hair_pts.append(_rot((head_c[0] + math.cos(ang) * hr * 1.0,
                              head_c[1] - math.sin(ang) * hr * 0.98 + wob), head_c, tilt))
    fringe = []
    for i in range(24, -1, -1):
        u = i / 24
        fringe_y = -0.52 + math.sin(u * math.pi * 2.6 + 0.6) * 0.13 - (0.16 if gender == "wanita" else 0)
        fringe.append(_rot((head_c[0] + (u - 0.5) * 1.80 * hr, head_c[1] + fringe_y * hr), head_c, tilt))
    d.polygon(hair_pts + fringe, fill=HAIR)
    d.line(hair_pts + fringe + [hair_pts[0]], fill=OUTLINE, width=ow + 1, joint="curve")
    # helai highlight
    for i in range(4):
        u = 0.18 + i * 0.2
        p0 = fp((u - 0.5) * 1.5, -0.88 + abs(u - 0.5) * 0.35)
        p1 = fp((u - 0.42) * 1.5, -0.62 + abs(u - 0.5) * 0.3)
        d.line([p0, p1], fill=HAIR_HI, width=ow + 1)
    if gender == "wanita":
        cp = fp(0.62, -0.62)
        d.ellipse([cp[0] - hr * 0.10, cp[1] - hr * 0.06, cp[0] + hr * 0.10, cp[1] + hr * 0.06],
                  fill=(250, 204, 21, 255), outline=OUTLINE, width=ow)
    return base
