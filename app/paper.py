"""Papier im Foto finden, geführt von den erkannten Textstellen.

1. Papierfarbe an den Textboxen messen, die Fläche per GrabCut vom Untergrund trennen.
2. Bild in Leserichtung drehen. Farbige Kopf- und Fußzeilen und Seitenleisten gehören zum Papier (_Sides.blocks).
3. Je Seite eine Gerade robust an den Umriss der Fläche legen. Sie muss auf einer Farb-/Helligkeitskante oder am
   Bildrand liegen. Ist die Fläche ausgelaufen (weißes Papier auf weißem Tisch), gilt stattdessen die innerste
   durchgehende Kante außerhalb der Schrift, die keine gedruckte Linie ist (_printed).
4. Bleibt eine Seite unbelegt, ist das Viereck nicht mit Papier gefüllt oder läge eine Zeile außerhalb: None.
"""
from __future__ import annotations

import cv2
import numpy as np

SIZE = 480                          # Rechengröße (längste Seite); alle Pixelmaße unten gelten dafür
TOP, RIGHT, BOTTOM, LEFT = range(4)
# Eine Seite ist die Gerade p = a + b*s: s läuft entlang der Seite (x oder y), p quer dazu und wächst nach außen.
OUT = (-1, 1, 1, -1)
_LINEAR, _NEAREST = cv2.INTER_LINEAR, cv2.INTER_NEAREST


def _sizes(t):
    return np.linalg.norm(t[:, 1] - t[:, 0], axis=1), np.linalg.norm(t[:, 3] - t[:, 0], axis=1)


def _angles(t):
    """Winkel der langen Boxkante, auf ±45° gefaltet, mit Gewicht (quadratische Boxen sagen wenig)."""
    a, b = _sizes(t)
    d = np.where((a >= b)[:, None], t[:, 1] - t[:, 0], t[:, 3] - t[:, 0])
    n, h = np.maximum(a, b), np.minimum(a, b)
    return (np.degrees(np.arctan2(d[:, 1], d[:, 0])) + 45) % 90 - 45, np.where(n > 2 * h, n, .05 * n)


def _tilt(t):
    a, w = _angles(t)
    mode = a[np.argmax([(w * (np.abs((a - x + 45) % 90 - 45) < 5)).sum() for x in a])]
    a = (a - mode + 45) % 90 - 45                    # um den häufigsten Winkel falten, sonst reißt ±45° auseinander
    o = np.argsort(a)
    cum = np.cumsum(w[o])
    tilt = float(a[o][np.searchsorted(cum, cum[-1] / 2)] + mode)
    # Lange Zeilen verraten, ob das Foto weiter als 45° gedreht ist (-38° wären dann in Wahrheit 52°)
    s, n = _sizes(t), np.max(_sizes(t), 0)
    d = np.where((s[0] >= s[1])[:, None], t[:, 1] - t[:, 0], t[:, 3] - t[:, 0])
    off = np.abs((np.degrees(np.arctan2(d[:, 1], d[:, 0])) - tilt + 90) % 180 - 90)
    long = n > 2 * np.min(s, 0)
    turned = tilt - np.copysign(90, tilt)
    return turned if abs(turned) < 65 and n[long & (off > 45)].sum() > 2 * n[long & (off <= 45)].sum() else tilt


def _fill(shape, polys):
    m = np.zeros(shape, np.uint8)
    for p in polys:
        cv2.fillConvexPoly(m, np.round(p).astype(np.int32), 1)
    return m


def _feat(img):
    """Log-Helligkeit und zwei Farbverhältnisse: Schatten ändern fast nur die Helligkeit."""
    l = np.log(img.astype(np.float32) + 12)
    return np.dstack([l.mean(2), l[..., 0] - l[..., 1], l[..., 2] - l[..., 1]])


def _wedges(raw, text):
    """Einfarbige Keile am Rand (Foto wurde schon einmal gedreht gespeichert): mehrere Flächen exakt gleicher Farbe."""
    h, w = text.shape
    k = np.ones((3, 3), np.uint8)
    flat = ((cv2.dilate(raw, k) - cv2.erode(raw, k)).max(2) <= 2).astype(np.uint8)
    _, cc, st, _ = cv2.connectedComponentsWithStats(flat, connectivity=4)
    found = []
    for i in np.flatnonzero(st[:, 4] > .004 * h * w):
        x, y, bw, bh = st[i, :4]
        m = cc == i
        if i and (min(x, y) < .02 * w or x + bw > .98 * w or y + bh > .98 * h) and not text[m].any():
            c = raw[m].astype(float)
            if c.std(0).max() < 1.2 and c.mean() < 235:      # überstrahltes Weiß kann Papier sein
                found.append((c.mean(0), m))
    out = np.zeros((h, w), np.uint8)
    for i, (c, m) in enumerate(found):
        if any(j != i and np.abs(c - d).max() < 2 for j, (d, _) in enumerate(found)):
            out[m] = 1
    return cv2.dilate(out, np.ones((5, 5), np.uint8)) > 0


def _paper_boxes(f, t):
    """Welche Boxen liegen auf Papier? Farbgruppen bilden: Licht und Schatten sind große Gruppen, Fehlboxen kleine."""
    col = np.array([np.median(f[m], 0) if (m := _fill(f.shape[:2], [b]) > 0).any() else [9e9] * 3 for b in t])
    near = (np.abs(col[:, None] - col[None]) < [.35, .08, .08]).all(2).astype(np.float32)
    for _ in range(6):
        near = (near @ near > 0).astype(np.float32)
    area = np.prod(_sizes(t), 0)
    share = near @ area
    main = near[share.argmax()] > 0
    mid = np.median(col[main], 0)
    return main | (near.sum(1) >= 3) & (share > .05 * area.sum()) & (np.abs(col - mid) < [1.2, .18, .18]).all(1), mid


def _grabcut(g, gc):
    """Grob auf halber Größe trennen, dann nur den Saum um die Grenze in voller Größe (sonst Sekunden je Bild)."""
    h, w = gc.shape
    bg, fg, k = np.zeros((1, 65)), np.zeros((1, 65)), np.ones((7, 7), np.uint8)
    small = cv2.resize(gc, (w // 2, h // 2), interpolation=_NEAREST)
    if np.ptp(small % 2) == 0:                       # höchstens ein, zwei Punkte breiter Rest: nichts zu trennen
        return (gc % 2).astype(np.uint8)
    cv2.grabCut(cv2.resize(g, (w // 2, h // 2), interpolation=cv2.INTER_AREA), small, None, bg, fg, 3, cv2.GC_INIT_WITH_MASK)
    m = cv2.resize(small % 2, (w, h), interpolation=_NEAREST)
    new = np.where(m > 0, cv2.GC_PR_FGD, cv2.GC_PR_BGD).astype(np.uint8)
    new[cv2.erode(m, k) > 0] = cv2.GC_FGD
    new[cv2.dilate(m, k) == 0] = cv2.GC_BGD
    new = np.where(gc < 2, gc, new)                  # 0/1 = sicherer Hinter-/Vordergrund
    cv2.grabCut(g, new, None, bg, fg, 1, cv2.GC_EVAL)
    return (new % 2).astype(np.uint8)


def _light_text(img, t, k):
    """Welche Boxen enthalten helle Schrift auf dunklem Grund?"""
    gray, out = img.mean(2), np.zeros(len(t), bool)
    for j, b in enumerate(t):
        (x0, y0), (x1, y1) = np.maximum(np.floor(b.min(0)) - k, 0).astype(int), np.ceil(b.max(0)).astype(int) + k + 1
        a = gray[y0:y1, x0:x1]
        box = _fill(a.shape, [b - [x0, y0]]) > 0
        ring = (cv2.dilate(box.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & ~box if box.any() else box
        if ring.any():
            ground = np.median(a[ring])
            out[j] = np.quantile(a[box], .95) > 1.5 * ground and ground < 1.2 * np.quantile(a[box], .1) + 20
    return out


def _segment(img, raw, t):
    """Papiermasken (bevorzugte zuerst), Merkmalsbild ohne Schrift samt Abstand zur Papierfarbe, Boxen auf Papier."""
    h, w = img.shape[:2]
    k = max(5, int(np.median(np.min(_sizes(t), 0)))) | 1
    kk = np.ones((k, k), np.uint8)
    # Schrift durch ihren Hintergrund ersetzen, sonst lernt das Farbmodell Tinte
    near, light = cv2.dilate(_fill((h, w), t), kk), _light_text(img, t, k)
    f = np.where(near[..., None] > 0, cv2.morphologyEx(img, cv2.MORPH_CLOSE, kk), img)
    if light.any():
        f = np.where(cv2.dilate(_fill((h, w), t[light]), kk)[..., None] > 0, cv2.morphologyEx(img, cv2.MORPH_OPEN, kk), f)
    f = _feat(cv2.medianBlur(f, 3))
    good, mid = _paper_boxes(f, t)
    seed = _fill((h, w), t[good])
    if not seed.any():
        return [], f, good
    lab = cv2.distanceTransformWithLabels(1 - seed, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)[1]
    base = np.zeros((lab.max() + 1, 3), np.float32)
    base[lab[seed > 0]] = cv2.blur(f, (k, k))[seed > 0]
    dev = f - base[lab]                              # Abweichung von der Papierfarbe an der nächsten Textstelle
    light, hue = dev[..., 0], np.abs(dev[..., 1:]).max(2)
    wedge = _wedges(raw, near)
    gc = np.where((np.abs(light) < .22) & (hue < .07), cv2.GC_PR_FGD, cv2.GC_PR_BGD).astype(np.uint8)
    gc[seed > 0], gc[wedge] = cv2.GC_FGD, cv2.GC_BGD
    g = np.clip((f - mid.astype(np.float32)) * [90, 260, 260] + 128, 0, 255).astype(np.uint8)
    m = _grabcut(g, gc) if (gc % 2 == 0).sum() > 50 else gc % 2
    masks, rest = [m], m == 0
    if rest.any():
        # Papier im Schatten, wo keine Schrift steht: gleiches Farbverhältnis, nur dunkler. Trägt nur bei farbigem Tisch.
        dim = (hue < np.clip(.3 * np.median(hue[rest]), .05, .15)) & (light < -.15) & (light > -1.3) & ~wedge
        if 0 < (dim & rest).sum() < .3 * rest.sum():
            masks.insert(0, m | cv2.morphologyEx(dim.astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9), np.uint8)))
    dist = np.sqrt((light / .05) ** 2 + (dev[..., 1] / .03) ** 2 + (dev[..., 2] / .03) ** 2)
    return [x for m in masks if (x := _written(m, t[good], seed)) is not None], np.dstack([f, dist]), good


def _written(m, t, seed):
    """Teile der Maske, auf denen Schrift steht. Mehrere Teile mit viel Schrift = mehrere Belege: alle behalten."""
    # Erst Löcher (Logos, schwarze Balken) füllen, dann dünne Brücken in die Maserung kappen
    m = cv2.drawContours(m.copy(), cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], -1, 1, -1)
    r = max(3, int(.012 * max(m.shape))) | 1
    n, cc = cv2.connectedComponents(cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (r, r))))
    area = np.bincount(cc[(seed > 0) & (cc > 0)], minlength=n)
    count = np.bincount([cc[_fill(m.shape, [b]) > 0].max(initial=0) for b in t], minlength=n)
    keep = np.flatnonzero((area > 0) & ((area == area.max()) | (area > .1 * area.sum()) & (count >= 3)))
    return np.isin(cc, keep).astype(np.uint8) if len(keep) else None


class _Sides:
    """Maske, Kanten und Textboxen in Leserichtung gedreht."""

    def __init__(self, f, mask, t, good):
        h, w = mask.shape
        r = cv2.getRotationMatrix2D((w / 2, h / 2), _tilt(t[good]), 1)
        c = cv2.transform(np.float32([[[0, 0], [w, 0], [w, h], [0, h]]]), r)[0]
        r[:, 2] -= c.min(0) - 6
        size = tuple(int(v) for v in np.ceil(np.ptp(c, 0) + 12))
        self.R, self.mask = r, cv2.warpAffine(mask, r, size, flags=_NEAREST)
        self.valid = cv2.erode(cv2.warpAffine(np.ones((h, w), np.uint8), r, size, flags=_NEAREST), np.ones((5, 5), np.uint8))
        self.t = cv2.transform(t.reshape(1, -1, 2), r).reshape(-1, 4, 2)
        # Text = Box in Papierfarbe oder Zeile in Leserichtung, die ganz auf oder dicht an der Fläche liegt (farbiger
        # Streifen) oder knapp über/unter der übrigen Schrift (Kopf im Schatten, weiß auf schwarzem Balken).
        # Alles andere sind Fehlboxen auf Maserung oder Gegenständen.
        a, weight = _angles(self.t)
        self.line = (np.abs(a) < 8) & (weight > 2 * np.min(_sizes(self.t), 0))
        self.g = g = cv2.warpAffine(f, r, size, flags=_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        for _ in range(2):                           # zweimal: Seitenleiste neben Papier samt Fußzeile
            self.mask |= self.blocks(self.mask)
        far = cv2.distanceTransform(1 - self.mask, cv2.DIST_L2, 5)
        off = np.array([max(self.at(far, BOTTOM, x, y) for x, y in b) for b in self.t])
        self.good, self.level = good, np.abs(a) < 8
        self.text = good | self.line & (off < .05 * max(h, w))
        for _ in range(4):
            lo, hi = self.t[self.text].min((0, 1)), self.t[self.text].max((0, 1))
            over = np.maximum(lo - self.t.min(1), self.t.max(1) - hi)[:, 0]          # Überstand zur Seite
            gap = np.maximum(lo - self.t.max(1), self.t.min(1) - hi)[:, 1]           # Abstand nach oben/unten
            self.text |= self.level & (over < .02 * max(h, w)) & (gap < .08 * max(h, w))
        # Kantenstärke quer zur Seite: Mittel innen gegen Mittel außen (5 px breit, 9 px entlang). `rim` zählt nur
        # Kanten mit Papierfarbe innen und Fremdem außen, 5 px Toleranz für krumme Ränder.
        self.dist = g[..., 3]
        self.edge, self.any, self.rim = [], [], [None] * 4
        for ax in (0, 1):
            m = cv2.blur(g, (9, 5) if ax == 0 else (5, 9))
            q = np.roll(m, -4, ax) - np.roll(m, 4, ax)
            z = np.sqrt((q[..., 0] / .05) ** 2 + (q[..., 1] / .03) ** 2 + (q[..., 2] / .03) ** 2)
            e, wide = np.clip(z - .5, 0, 1), np.ones((5, 1) if ax == 0 else (1, 5), np.uint8)
            self.edge.append(np.minimum(z, 8))
            self.any.append(cv2.dilate(e, wide))
            for i in (ax, ax + 2):
                paper = (OUT[i] * q[..., 3] > -.5) & (np.roll(m[..., 3], OUT[i] * 4, ax) < 4)
                self.rim[i] = cv2.dilate(e * paper, wide)

    def blocks(self, mask):
        """Einfarbige Balken, genau so breit wie das Papier und direkt daran (Kopf- und Fußzeile, Seitenleiste), gehören
        zum Beleg. Ein einfarbiger Tisch reicht dagegen um das Papier herum oder bis zum Bildrand."""
        big, found = max(mask.shape), np.zeros_like(mask)
        for i in range(4):
            def turn(a, i=i):                        # Seite nach oben: Zeile 0 liegt am weitesten außen
                a = a if i % 2 == 0 else a.swapaxes(0, 1)
                return a if OUT[i] < 0 else a[::-1]
            m, v, c = turn(mask), turn(self.valid), turn(self.g)[..., :3]
            s = np.flatnonzero(m.any(0))
            top = m.argmax(0)
            s = s[(s > np.quantile(s, .15)) & (s < np.quantile(s, .85))]
            p = top[s] - np.arange(8, 14, 2)[:, None]
            s = np.broadcast_to(s, p.shape)
            ok = p >= 0
            ok[ok] = v[p[ok], s[ok]] > 0
            if ok.mean() < .9:
                continue
            tone = np.median(c[p[ok], s[ok]], 0)
            same = (np.abs(c - tone) < [.2, .08, .08]).all(2) & (v > 0) & (m == 0)
            if same[p[ok], s[ok]].mean() < .6:
                continue
            _, cc = cv2.connectedComponents(cv2.morphologyEx(same.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)))
            b = cc == np.bincount(cc[p[ok], s[ok]]).argmax()
            y1 = int(np.median(top[s[0]]))
            near = m[y1 + 6:y1 + 6 + max(8, big // 20)]
            near, rows = near[near.any(1)], np.flatnonzero(b.any(1))
            if not len(near):
                continue
            def ends(a):
                return a.argmax(1), a.shape[1] - 1 - a[:, ::-1].argmax(1)
            (x0, x1), (left, right) = map(np.median, ends(near)), ends(b[rows])
            slack = 2 + min(.025 * big, .05 * (x1 - x0))
            rows = rows[(np.abs(left - x0) < slack) & (np.abs(right - x1) < slack)]
            if not len(rows) or len(rows) < .7 * (y1 - rows[0]) or b.sum() > 1.15 * (x1 - x0) * (y1 - rows[0]):
                continue
            # Balken samt Logo, Siegel oder QR-Code darin
            b = np.zeros_like(m)
            b[rows[0]:y1 + 1, int(min(x0, np.median(left))):int(max(x1, np.median(right))) + 1] = 1
            b &= (v > 0).astype(np.uint8)
            x, y = self.t.mean(1).T.astype(int)
            text = self.line & (self.lay(b, i)[np.clip(y, 0, mask.shape[0] - 1), np.clip(x, 0, mask.shape[1] - 1)] > 0)
            deep = y1 - rows[0]
            inside = deep > 8 and v[rows[0] + 3:y1 - 3, [max(0, int(x0) - 6), min(v.shape[1] - 1, int(x1) + 6)]].mean() > .5
            if (text.any() or inside) and deep < (.7 if text.any() else .35) * np.ptp(np.flatnonzero(m.any(1))):
                found |= self.lay(b, i)
        k = np.ones((9, 9), np.uint8)
        return found if not found.any() else cv2.morphologyEx(mask | found, cv2.MORPH_CLOSE, k)

    @staticmethod
    def lay(b, i):
        """Von „Seite oben“ zurück in die Leserichtung."""
        b = b if OUT[i] < 0 else b[::-1]
        return b if i % 2 == 0 else b.swapaxes(0, 1)

    def at(self, a, i, s, p):
        """Bildwerte an Seitenkoordinaten; außerhalb 0."""
        s, p = np.broadcast_arrays(np.rint(s).astype(int), np.rint(p * OUT[i]).astype(int))
        x, y = (s, p) if i % 2 == 0 else (p, s)
        ok = (x >= 0) & (y >= 0) & (x < a.shape[1]) & (y < a.shape[0])
        return np.where(ok, a[np.clip(y, 0, a.shape[0] - 1), np.clip(x, 0, a.shape[1] - 1)], 0)

    def corners(self, L):
        q = []
        for h, v in ((TOP, LEFT), (TOP, RIGHT), (BOTTOM, RIGHT), (BOTTOM, LEFT)):
            (a, b), (c, d) = np.multiply(L[h], OUT[h]), np.multiply(L[v], OUT[v])      # y = a+b*x, x = c+d*y
            y = (a + b * c) / (1 - b * d)
            q.append((c + d * y, y))
        return np.array(q)

    def span(self, L, i):
        a, b = ((0, 1), (1, 2), (3, 2), (0, 3))[i]
        return self.corners(L)[[a, b], i % 2]

    def support(self, L, i):
        """Anteil der sichtbaren Seite, der auf einer Kante liegt; None, wenn sie (fast) ganz außerhalb des Fotos liegt."""
        s = np.linspace(*self.span(L, i), 80)[4:-4]
        p = L[i][0] + L[i][1] * s
        v = self.at(self.valid, i, s, p) > 0
        return float(self.at(self.any[i % 2], i, s, p)[v].mean()) if v.mean() > .25 else None

    def cover(self, L):
        """Papieranteil im sichtbaren Viereck."""
        z = cv2.fillPoly(np.zeros_like(self.mask), [np.round(self.corners(L)).astype(np.int32)], 1) & self.valid
        return float(self.mask[z > 0].mean()) if z.any() else 0.


def _fit(s, p, tol):
    """Robuste Gerade: Papier außerhalb kostet dreifach, einzelne Ausreißer (Finger, Klammer) höchstens tol."""
    k = np.linspace(0, len(s) - 1, min(len(s), 60)).astype(int)
    s, p = s[k].astype(float), p[k].astype(float)
    i, j = np.triu_indices(len(s), 1)
    far = s[j] - s[i] > .35 * np.ptp(s)
    i, j = i[far], j[far]
    b = (p[j] - p[i]) / (s[j] - s[i])
    a = p[i] - b * s[i]
    e = p - (a[:, None] + b[:, None] * s)
    best = (np.minimum(np.where(e > 0, 3 * e, -e), tol).sum(1) + 1e4 * (np.abs(b) > .36)).argmin()
    return a[best], b[best]


def _text_slope(S, i):
    """Neigung der Zeilen nahe dem oberen/unteren Rand (Perspektive lässt Zeilen fächern) und ob sie verlässlich ist."""
    t = S.t[S.good & S.line]
    if len(t) < 4:
        return 0., False
    k = np.argsort(-OUT[i] * t.mean(1)[:, 1])[:max(4, len(t) // 4)]
    return OUT[i] * float(np.tan(np.radians(np.median(_angles(t)[0][k])))), True


def _from_mask(S):
    """Vier Geraden am Umriss der Papiermaske."""
    ys, xs = np.nonzero(S.mask)
    ext = (xs.min(), xs.max()), (ys.min(), ys.max())
    tol = .04 * max(np.ptp(xs), np.ptp(ys))
    L, prof = [None] * 4, []
    for i in range(4):                               # äußerstes Papierpixel je Spalte bzw. Zeile
        a = S.mask if i % 2 == 0 else S.mask.T
        s = np.flatnonzero(a.any(0))
        prof.append((s, OUT[i] * (a.argmax(0) if OUT[i] < 0 else a.shape[0] - 1 - a[::-1].argmax(0))[s]))
    for _ in range(3):
        spans = [S.span(L, i) for i in range(4)] if all(L) else [ext[i % 2] for i in range(4)]
        for i, (s, p) in enumerate(prof):
            s0, s1 = spans[i]
            k = (s >= s0 + .05 * (s1 - s0)) & (s <= s1 - .05 * (s1 - s0))     # Ecken sind oft rund oder geknickt
            s, p = s[k], p[k]
            if len(s) < 8:
                return None
            level = i % 2 == 0
            want, sure = _text_slope(S, i) if level else (-(L[(i + 2) % 4] or (0, 0))[1], False)
            free = S.at(S.valid, i, s, p + 2) > 0
            if free.mean() > .3 and np.ptp(s[free]) > .3 * (s1 - s0):
                L[i] = _fit(s[free], p[free], tol)
                # Oben/unten bestimmt, wie gerade die Schrift wird: Ist die Kante schräg abgerissen, zählt die Schrift
                limit = (.06 if sure else .14) if level else 9
            else:                                    # Papier läuft aus dem Foto: Bildrand, wenn er halbwegs parallel liegt
                L[i] = _fit(s, p, tol)
                limit = .035 if level else .1
            if abs(L[i][1] - want) > limit:
                L[i] = (np.quantile(p - want * s, .99), want)
    return L


def _printed(S, i, s, a, b, mid, ends):
    """Gedruckte Linie, Strichcode oder Rahmen statt Papierrand? Dann endet die Kante vor den Ecken des Papiers, oder
    dahinter kommt wieder dasselbe Papier."""
    near = [x + inward * np.linspace(1, max(2, .025 * np.ptp(s)), 5) for x, inward in ends]
    if near and all(S.at(S.any[i % 2], i, x, a + b * (x - mid)).mean() < .3 for x in near):
        return True
    p = a + b * (s - mid)
    here = np.median(S.at(S.dist, i, s, p - 7))
    for off in range(8, 24, 3):
        v = S.at(S.valid, i, s, p + off) > 0
        if v.mean() < .6:
            return False
        if (np.abs(S.at(S.dist, i, s, p + off)[v] - here) < .8).mean() > .9:
            return True
    return False


def _from_edges(S, t):
    """Je Seite die innerste durchgehende Kante außerhalb der Schrift, über die Spanne der Schrift gemessen."""
    hull, L = [(t[..., k].min(), t[..., k].max()) for k in (0, 1)], [None] * 4
    for i in (LEFT, RIGHT, TOP, BOTTOM):
        s = np.linspace(*hull[i % 2], 48)
        d = s - s.mean()
        p0 = max(OUT[i] * v for v in hull[1 - i % 2])
        a = np.arange(p0, S.mask.shape[i % 2] if OUT[i] > 0 else 0, 1.5)[:, None, None]
        b = np.linspace(-.2, .2, 41)
        p = a + b[None, :, None] * d
        v = S.at(S.valid, i, s, p) > 0
        e = (S.at(S.rim[i], i, s, p) * v).sum(2) / np.maximum(v.sum(2), 1)
        e[(v.mean(2) < .5) | (p.min(2) < p0)] = 0
        ends = [(OUT[k] * (L[k][0] + L[k][1] * p0 * OUT[i]), -OUT[k]) for k in (LEFT, RIGHT) if i % 2 == 0 and L[k]]
        hit = [k for k in np.flatnonzero(e.max(1) > .85)
               if not _printed(S, i, s, a[k, 0], b[e[k].argmax()], s.mean(), ends)]
        if not hit:
            continue
        # Der Filter spricht schon vor der Kante an: auf den Gipfel der Kantenstärke nachziehen
        a = a[hit[0], 0, 0] + np.arange(-2, 11)
        b = b[e[hit[0]].argmax()] + np.linspace(-.04, .04, 17)
        e = S.at(S.edge[i % 2], i, s, a[:, None, None] + b[None, :, None] * d).mean(2)
        j, k = np.unravel_index(e.argmax(), e.shape)
        L[i] = float(a[j] + 1 - b[k] * s.mean()), float(b[k])
    return L


def _level(S, L):
    """Steht die Schrift nach dem Entzerren noch schief (gewölbtes Papier), oberen und unteren Rand nachdrehen."""
    t = S.t[S.line & S.text]
    if len(t) < 6:
        return L
    x, y = t.mean(1).T
    (a, b), (c, d) = np.multiply(L[TOP], -1), L[BOTTOM]
    v = np.clip((y - a - b * x) / (c + d * x - a - b * x), 0, 1)
    rest = np.tan(np.radians(_angles(t)[0])) - (1 - v) * b - v * d
    turn = float(np.median(rest))
    # Unter 1° ist es Messrauschen, über 5° oder bei uneinigen Zeilen stimmt etwas anderes nicht
    if not .017 < abs(turn) < .09 or np.median(np.abs(rest - turn)) > .03:
        return L
    new = list(L)
    for i in (TOP, BOTTOM):
        b = L[i][1] + OUT[i] * turn
        new[i] = (max(L[i][0] + (L[i][1] - b) * s for s in S.span(L, i)), b)
    return new


def _choose(S):
    """Das Viereck um die ganze Schrift. Liegt eine Zeile außerhalb, muss sie auch hinein, oder es gibt keinen Zuschnitt."""
    q, missed = _quad(S)
    if missed is not None:
        S.text = S.text | missed
        q, missed = _quad(S)
    return q if missed is None else None


def _quad(S):
    """Je Seite die Gerade der Maske, solange eine Kante sie belegt, sonst die innerste Kante; dazu die Zeilen, die
    außerhalb liegen. (None, None), wenn eine Seite unbelegt bleibt."""
    text = S.t[S.text]

    def grow(L):                                     # die Schrift muss hinein
        out = []
        for i, (a, b) in enumerate(L):
            s, p = text[..., i % 2].ravel(), text[..., 1 - i % 2].ravel() * OUT[i]
            out.append((a + max(0., float((p - a - b * s).max()) + 1), b))
        return out

    def leaky(i):
        """Weiter innen liegt eine Kante und dazwischen ist nicht durchgehend Papier: Maske ist hier ausgelaufen."""
        s = np.linspace(*S.span([e or m for e, m in zip(E, M)], i), 50)[3:-3]
        p0, p1 = E[i][0] + E[i][1] * s, M[i][0] + M[i][1] * s
        band = [S.at(S.mask, i, s, p0 + (p1 - p0) * f).mean() for f in np.linspace(.1, .9, 9)]
        return (p1 - p0).mean() > .03 * max(S.mask.shape) and np.mean(band) < .8

    M, E, tries = _from_mask(S), _from_edges(S, text), []
    if M:
        M = grow(M)
        sup = [S.support(M, i) for i in range(4)]
        weak = [E[i] and (x is None or x < .7 or x < .95 and leaky(i)) for i, x in enumerate(sup)]
        tries = [[E[i] if weak[i] else M[i] for i in range(4)], [e or m for e, m in zip(E, M)]]
    elif all(E):
        tries = [E]
    size = np.prod(_sizes(S.t), 0)
    large = size > .3 * np.median(size[S.line]) if S.line.any() else np.ones(len(size), bool)
    # Einzelne Wörter (kurze Boxen) zählen nur über oder unter der übrigen Schrift, sonst sind es oft Fehlboxen
    beside = (S.t[..., 0].max(1) < text[..., 0].min()) | (S.t[..., 0].min(1) > text[..., 0].max())
    must = S.good & S.line | large & (S.line | S.level & ~beside)
    for L in map(grow, tries):
        bad = sum(x is not None and x < .6 for x in (S.support(L, i) for i in range(4)))
        if S.cover(L) < (.93 if bad else .82) or bad > 1:    # eine Seite darf verdeckt sein (Stift, Finger)
            continue
        q = S.corners(_level(S, L))
        out = must & [cv2.pointPolygonTest(np.float32(q), tuple(map(float, b.mean(0))), False) < 0 for b in S.t]
        return q, out if out.any() else None
    return None, None


def _own(S, q):
    """Flächen im Viereck in fremder Farbe, die sich außerhalb nicht fortsetzen: Logo oder Stempel am Rand, kein Tisch."""
    page = cv2.fillPoly(np.zeros_like(S.mask), [np.round(q).astype(np.int32)], 1)
    out, own = (page == 0) & (S.valid > 0), np.zeros_like(S.mask)
    n, cc, st, _ = cv2.connectedComponentsWithStats(page & S.valid & (1 - S.mask), connectivity=4)
    for j in range(1, n):
        if min(st[j, 2:]) < 6:                       # schmale Splitter sind immer Tisch oder Schatten
            continue
        m = cc == j
        rim = (cv2.dilate(m.astype(np.uint8), np.ones((21, 21), np.uint8)) > 0) & out
        rim = rim if rim.sum() > 20 else out
        same = (np.abs(S.g[rim] - np.median(S.g[m], 0))[:, :3] < [.35, .08, .08]).all(1)
        if not rim.any() or same.mean() < .03:
            own[m] = 1
    return own


def find_page(rgb: np.ndarray, texts: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """(Ecken, Papiermaske) oder None, wenn das Papier nicht sicher erkennbar ist.

    Ecken: oben links, oben rechts, unten rechts, unten links in Leserichtung. Läuft das Papier schräg aus dem Foto,
    liegen Ecken außerhalb des Bildes: Nur so bleibt die Schrift gerade. Die Maske (0/1) ist auf SIZE verkleinert."""
    cv2.setRNGSeed(1)
    H, W = rgb.shape[:2]
    z = min(1., SIZE / max(H, W))
    t = np.asarray(texts, float).reshape(-1, 4, 2) * z
    if len(t) < 2:
        return None
    size = (max(8, round(W * z)), max(8, round(H * z)))
    small, raw = (cv2.resize(rgb, size, interpolation=i) for i in (cv2.INTER_AREA, _NEAREST))
    masks, f, good = _segment(small, raw, t)
    for mask in masks:
        S = _Sides(f, mask, t, good)
        q = _choose(S)
        if q is not None:
            page = cv2.fillPoly(np.zeros_like(S.mask), [np.round(q).astype(np.int32)], 1) & S.valid
            if (wider := S.blocks(page)).any():
                S.mask = wider
                more = _choose(S)
                q = q if more is None else more
            back = cv2.invertAffineTransform(S.R)
            mask = mask | cv2.warpAffine(S.mask | _own(S, q), back, size, flags=_NEAREST)
            return (cv2.transform(q[None], back)[0] + .5) / z - .5, mask
    return None


def text_tilt(texts: np.ndarray) -> float | None:
    """Schräglage der Zeilen in Grad (im Uhrzeigersinn), None bei zu wenigen oder uneinigen Zeilen."""
    t = np.asarray(texts, float).reshape(-1, 4, 2)
    a, n = _angles(t) if len(t) else (np.zeros(0), np.zeros(0))
    long = n > 2 * np.min(_sizes(t), 0) if len(t) else np.zeros(0, bool)
    if long.sum() < 5:
        return None
    tilt = _tilt(t[long])
    fits = np.abs((a - tilt + 45) % 90 - 45) < 3
    return tilt if n[long & fits].sum() > .7 * n[long].sum() else None
