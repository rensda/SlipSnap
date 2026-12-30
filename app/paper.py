"""Papier im Foto finden, geführt von den erkannten Textstellen.

1. Papierfarbe an den Textboxen messen, die Fläche per GrabCut vom Untergrund trennen.
2. Bild in Leserichtung drehen, je Seite eine Gerade robust an den Umriss der Fläche legen. Sie muss auf einer
   Farb-/Helligkeitskante oder am Bildrand liegen. Ist die Fläche ausgelaufen (weißes Papier auf weißem Tisch), gilt
   stattdessen die innerste durchgehende Kante außerhalb der Schrift, die keine gedruckte Linie ist (_printed).
3. Laufen die Seitenkanten darüber hinaus weiter, geht auch der Beleg weiter: farbige Kopf- und Fußzeile, schwarzer
   Balken, Zahlschein (_Sides.extend). Die Farbe spielt dabei keine Rolle.
4. Bleibt eine Seite unbelegt, ist das Viereck nicht mit Papier gefüllt oder läge eine Zeile außerhalb: None.
   Ausnahme: Schrift, die eindeutig auf dem Untergrund steht, etwa das Schild an einem Fahrradschloss (_on_table).
"""
from __future__ import annotations

import cv2
import numpy as np

SIZE = 480                          # Rechengröße (längste Seite); alle Pixelmaße unten gelten dafür
TOP, RIGHT, BOTTOM, LEFT = range(4)
ENDS = (0, 1), (1, 2), (3, 2), (0, 3)   # Ecken je Seite (oben links, oben rechts, unten rechts, unten links)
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
    dist = _strength(dev)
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


def _strength(q):
    """Farbunterschied, 1 = gerade noch sichtbar (5 % Helligkeit oder 3 % Farbton)."""
    return np.sqrt((q[..., 0] / .05) ** 2 + (q[..., 1] / .03) ** 2 + (q[..., 2] / .03) ** 2)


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
        far = cv2.distanceTransform(1 - self.mask, cv2.DIST_L2, 5)
        off = np.array([max(self.at(far, BOTTOM, x, y) for x, y in b) for b in self.t])
        # Papierfarben, aber abseits der Fläche: Teil des Belegs im Schatten oder ein helles Schild auf dem Tisch.
        # _choose versucht es erst ohne, dann mit ihnen.
        self.apart = good & (off > .05 * max(h, w))
        self.good, self.level = good & ~self.apart, np.abs(a) < 8
        self.text = self.good | self.line & (off < .05 * max(h, w))
        if not self.text.any():
            self.text = good
        for _ in range(4):
            lo, hi = self.t[self.text].min((0, 1)), self.t[self.text].max((0, 1))
            over = np.maximum(lo - self.t.min(1), self.t.max(1) - hi)[:, 0]          # Überstand zur Seite
            gap = np.maximum(lo - self.t.max(1), self.t.min(1) - hi)[:, 1]           # Abstand nach oben/unten
            self.text |= self.level & (over < .02 * max(h, w)) & (gap < .08 * max(h, w))
        # Kantenstärke quer zur Seite: Mittel innen gegen Mittel außen, `edge` dicht an der Kante (5 px breit, 9 px
        # entlang), `step` 4 bis 12 px daneben (eine dunkle Rille im Holz ist eine Kante, aber keine Stufe). `any` und
        # `rim` sind Kanten von 0 bis 1 mit 5 px Toleranz für krumme Ränder, `rim` nur mit Papierfarbe innen und
        # Fremdem außen.
        self.dist = g[..., 3]
        self.edge, self.step, self.any, self.rim = [], [], [], [None] * 4
        flat = cv2.blur(g, (9, 9))
        for ax in (0, 1):
            m = cv2.blur(g, (9, 5) if ax == 0 else (5, 9))
            q = np.roll(m, -4, ax) - np.roll(m, 4, ax)
            z = _strength(q)
            e, wide = np.clip(z - .5, 0, 1), np.ones((5, 1) if ax == 0 else (1, 5), np.uint8)
            self.edge.append(np.minimum(z, 40))
            self.step.append(_strength(np.roll(flat, -8, ax) - np.roll(flat, 8, ax)))
            self.any.append(cv2.dilate(e, wide))
            for i in (ax, ax + 2):
                paper = (OUT[i] * q[..., 3] > -.5) & (np.roll(m[..., 3], OUT[i] * 4, ax) < 4)
                self.rim[i] = cv2.dilate(e * paper, wide)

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
        return self.corners(L)[list(ENDS[i]), i % 2]

    def support(self, L, i):
        """Anteil der sichtbaren Seite, der auf einer Kante liegt; None, wenn sie (fast) ganz außerhalb des Fotos liegt."""
        s = np.linspace(*self.span(L, i), 80)[4:-4]
        p = L[i][0] + L[i][1] * s
        v = self.at(self.valid, i, s, p) > 0
        return float(self.at(self.any[i % 2], i, s, p)[v].mean()) if v.mean() > .25 else None

    def area(self, L):
        return cv2.fillPoly(np.zeros_like(self.mask), [np.round(self.corners(L)).astype(np.int32)], 1) & self.valid

    def cover(self, L, mask):
        """Papieranteil im sichtbaren Viereck."""
        z = self.area(L)
        return float(mask[z > 0].mean()) if z.any() else 0.

    def firm(self, i, s, p):
        """Wo liegt bei (s, p) eine klare Kante entlang Seite i, deutlich stärker als die Maserung weiter außen?"""
        ok = True
        for a, factor in ((self.edge[i % 2], 2), (self.step[i % 2], 1.5)):
            here = np.max([self.at(a, i, s, p + d) for d in range(-3, 4)], 0)
            grain = np.median([self.at(a, i, s, p + d) for d in range(14, 32, 2)], 0)
            ok = ok & (here > np.maximum(1.5, factor * grain))
        return ok

    def clear(self, L, i):
        """Liegt die ganze Seite auf einer klaren Kante?"""
        s = np.linspace(*self.span(L, i), 80)[4:-4]
        p = L[i][0] + L[i][1] * s
        v = self.at(self.valid, i, s, p) > 0
        return v.mean() > .6 and self.firm(i, s, p)[v].mean() > .85

    def alike(self, m, out):
        """Wie viel von out rund um die Fläche m hat deren Farbe?"""
        rim = (cv2.dilate(m.astype(np.uint8), np.ones((21, 21), np.uint8)) > 0) & out
        rim = rim if rim.sum() > 20 else out
        return (np.abs(self.g[rim] - np.median(self.g[m > 0], 0))[:, :3] < [.35, .08, .08]).all(1).mean() if rim.any() and m.any() else 0.

    def extend(self, L, i):
        """Farbige Kopf- oder Fußzeile, Zahlschein, Seitenleiste: Laufen beide Nachbarseiten über Seite i hinaus als
        klare Kanten weiter, reicht der Beleg bis zu der Kante quer dazu, an der sie enden, oder bis zum Bildrand.
        Sonst None."""
        corners, k = self.corners(L), np.arange(1, max(self.mask.shape))      # k = Abstand von Seite i nach außen
        most = (.7 if i % 2 == 0 else .35) * np.ptp(corners[:, 1 - i % 2])
        on, ends, rim = (k >= 6) & (k < most), [], []
        for j, c in zip((LEFT, RIGHT) if i % 2 == 0 else (TOP, BOTTOM), ENDS[i]):
            s = corners[c][1 - i % 2] + OUT[i] * k
            p = L[j][0] + L[j][1] * s
            v = self.at(self.valid, j, s, p) > 0
            n, firm = np.cumsum(v), self.firm(j, s, p) & v
            good = (n > .6 * k) & (np.cumsum(firm) > .85 * n)
            last = int(np.flatnonzero(v).max(initial=-1))             # letzter Punkt vor dem Bildrand
            on &= np.where(k > last + 1, last < 12 or good[last], good)
            ends.append(p * OUT[j])
            rim.append(last + 1 if last < 12 or good[last] and firm[last - 11:last + 1].mean() > .7 else np.inf)
        if max(rim) == 0:
            return None
        if 12 < max(rim) < most:                         # angeschnitten: parallel zu Seite i durch den äußersten Punkt
            a, b = L[i]
            far = self.area([(a + max(rim), b) if j == i else line for j, line in enumerate(L)])
            if self.alike(far & (1 - self.area(L)), (far == 0) & (self.valid > 0)) < .1:   # sonst ist es Maserung
                p = np.stack(np.nonzero(far))[::-1]
                return float((OUT[i] * p[1 - i % 2] - b * p[i % 2]).max()), b
        t, turn = np.linspace(.04, .96, 60), np.linspace(-.06, .06, 13)[:, None]
        for n in np.flatnonzero(on)[::-1]:
            s = ends[0][n] * (1 - t) + ends[1][n] * t
            old = L[i][0] + L[i][1] * s
            p = old + k[n] + turn * (s - s.mean())
            v = self.at(self.valid, i, s, p) > 0
            if np.where(v.mean(1) > .4, (self.firm(i, s, p) & v).sum(1) / np.maximum(1, v.sum(1)), 0).max() > .8:
                # Die Kante spricht schon daneben an, und außen am Papier liegt oft noch ein Schatten: stärkste Stelle
                near = np.arange(-14, 4)
                e = np.array([self.at(self.edge[i % 2], i, s, p + d).mean(1) for d in near])
                d, b = np.unravel_index(e.argmax(), e.shape)
                a, b = p[b].mean() + near[d] + 1, L[i][1] + turn[b, 0]
                return (float(a - b * s.mean()), float(b)) if a > old.mean() + 4 else None
        return None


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
        e = np.minimum(S.at(S.edge[i % 2], i, s, a[:, None, None] + b[None, :, None] * d), 8).mean(2)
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
    """Das Viereck um die ganze Schrift. Liegt eine Zeile außerhalb, muss sie auch hinein, oder sie steht nachweislich
    auf dem Tisch. Sonst gibt es keinen Zuschnitt."""
    q, missed = _quad(S)
    if missed is None:
        return q
    first, text = S.tight, S.text
    S.text = text | missed
    q, missed = _quad(S)
    if missed is None and q is not None:
        return q
    L, q, S.parts, out = first
    S.text = text
    return q if _on_table(S, L, out) else None


def _on_table(S, L, out):
    """Steht die Schrift außerhalb des Vierecks auf dem Untergrund (Schild, Schuh, Verpackung) statt auf einem farbigen Teil des
    Belegs? Dafür muss das Papier ringsum klar enden und auf allen sichtbaren Seiten derselbe Untergrund anschließen."""
    # Viele Zeilen sind kein Aufdruck, sondern eine Seitenleiste oder (in Papierfarbe) ein zweiter kleiner Beleg
    if (S.good & out).any() or (S.apart & out).sum() > 2 or out.sum() > 5 or S.cover(L, S.mask | S.parts) < .93:
        return False
    corners, ground, wide, framed = S.corners(L), [], [], []
    for i in range(4):
        sup = S.support(L, i)
        if sup is None and i % 2 == 0:               # der Bon läuft oben oder unten aus dem Foto
            continue
        if sup is None or sup < .85:
            return False
        s = np.linspace(*S.span(L, i), 60)[3:-3]
        p, k = L[i][0] + L[i][1] * s, np.arange(1, max(S.mask.shape))[:, None]
        seen = (S.at(S.valid, i, s, p + k) > 0).mean(1)
        wide.append((seen > .5).sum() / S.mask.shape[1 - i % 2])
        near = p + np.arange(10, 26, 3)[:, None]     # der Streifen gleich neben dem Papier
        v = S.at(S.valid, i, s, near) > 0
        if v.mean() < .5 or np.median(S.at(S.dist, i, s, near)[v]) < 4:      # nicht zu sehen oder dem Papier zu ähnlich
            return False
        ground.append([np.median(S.at(S.g[..., c], i, s, near)[v]) for c in range(3)])
        # Läuft weiter außen eine zweite Kante parallel mit? An allen vier Seiten ist das ein farbiger Rahmen.
        firm = (S.firm(i, s, p + k) & (S.at(S.valid, i, s, p + k) > 0)).mean(1)
        framed.append((firm[12:] > .8).any())
    if (np.ptp(ground, axis=0) > [1., .1, .1]).any() or min(wide) < .05 or max(wide) < .2:
        return False
    if len(framed) == 4 and all(framed):
        return False
    b = S.t[out]
    for i in range(4):                               # setzt sich eine Papierkante dort fort, wo die Schrift steht?
        if (b[..., 1 - i % 2] * OUT[i] > L[i][0] + L[i][1] * b[..., i % 2]).all(1).any():
            k = np.arange(6, 46)
            for j, c in zip((LEFT, RIGHT) if i % 2 == 0 else (TOP, BOTTOM), ENDS[i]):
                s = corners[c][1 - i % 2] + OUT[i] * k
                p = L[j][0] + L[j][1] * s
                v = S.at(S.valid, j, s, p) > 0
                if v.mean() > .5 and S.firm(j, s, p)[v].mean() > .7:
                    return False
    return True


def _quad(S):
    """Je Seite die Gerade der Maske, solange eine Kante sie belegt, sonst die innerste Kante: (Ecken, None), oder None
    und die Zeilen, die außerhalb lägen (auch None, wenn schon eine Seite unbelegt bleibt)."""
    text = S.t[S.text]

    def grow(L):                                     # die Schrift muss hinein
        out = []
        for i, (a, b) in enumerate(L):
            s, p = text[..., i % 2].ravel(), text[..., 1 - i % 2].ravel() * OUT[i]
            out.append((a + max(0., float((p - a - b * s).max()) + 1), b))
        return out

    def leaky(E, i):
        """Weiter innen liegt eine Kante und dazwischen ist nicht durchgehend Papier: Maske ist hier ausgelaufen."""
        s = np.linspace(*S.span([e or m for e, m in zip(E, M)], i), 50)[3:-3]
        p0, p1 = E[i][0] + E[i][1] * s, M[i][0] + M[i][1] * s
        band = [S.at(S.mask, i, s, p0 + (p1 - p0) * f).mean() for f in np.linspace(.1, .9, 9)]
        return (p1 - p0).mean() > .03 * max(S.mask.shape) and np.mean(band) < .8

    M, tries = _from_mask(S), []
    edges = [_from_edges(S, text)]
    if (S.good & S.line).any():                      # ohne die Schrift auf farbigem Grund: Dort endet das weiße Papier
        edges.insert(0, _from_edges(S, S.t[S.good & S.line]))
    if M:
        sup = [S.support(M, i) for i in range(4)]
        for E in edges:
            weak = [E[i] and (x is None or x < .7 or x < .95 and leaky(E, i)) for i, x in enumerate(sup)]
            tries.append([E[i] if weak[i] else M[i] for i in range(4)])
        tries += [[e or m for e, m in zip(E, M)] for E in edges]
    else:
        tries = [E for E in edges if all(E)]
    size = np.prod(_sizes(S.t), 0)
    large = size > .3 * np.median(size[S.line]) if S.line.any() else np.ones(len(size), bool)
    # Einzelne Wörter (kurze Boxen) zählen nur über oder unter der übrigen Schrift, sonst sind es oft Fehlboxen
    beside = (S.t[..., 0].max(1) < text[..., 0].min()) | (S.t[..., 0].min(1) > text[..., 0].max())
    must = S.apart | S.good & S.line | large & (S.line | S.level & ~beside)
    missed = None
    for L in tries:
        L, parts = list(L), np.zeros_like(S.mask)
        for i in (TOP, BOTTOM, LEFT, RIGHT):
            # Leisten an der Seite sind selten, eine Maserung längs der Zeilen nicht: nur, wenn dort Schrift steht
            s, p = text[..., i % 2], text[..., 1 - i % 2] * OUT[i]
            if i % 2 and (p <= L[i][0] + L[i][1] * s).all():
                continue
            if new := S.extend(L, i):
                old, L[i] = S.area(L), new
                parts |= S.area(L) & (1 - old)
        L = grow(L)
        bad = sum(x is not None and x < .6 for x in (S.support(L, i) for i in range(4)))
        # Eine Seite darf verdeckt sein (Stift, Finger). Liegen alle vier klar auf einer Kante, darf innen viel Farbe sein.
        least = .93 if bad else .5 if all(S.clear(L, i) for i in range(4)) else .82
        if bad > 1 or S.cover(L, S.mask | parts) < least:
            continue
        q = S.corners(_level(S, L))
        out = must & [cv2.pointPolygonTest(np.float32(q), tuple(map(float, b.mean(0))), False) < 0 for b in S.t]
        if not out.any():
            S.parts = parts
            return q, None
        if missed is None:
            missed, S.tight = out, (L, q, parts, out)
    return None, missed


def _own(S, q):
    """Flächen im Viereck in fremder Farbe, die sich außerhalb nicht fortsetzen oder dort an einer klaren Kante enden:
    Logo, Stempel oder Leiste am Rand, kein Tisch."""
    page = cv2.fillPoly(np.zeros_like(S.mask), [np.round(q).astype(np.int32)], 1)
    edge = np.zeros_like(S.mask)                     # Rand des Vierecks: 1 ohne, 2 mit klarer Kante
    for i, c in enumerate(ENDS):
        z = np.rint(np.linspace(q[c[0]], q[c[1]], 2 * max(edge.shape))).astype(int)
        z = z[((z >= 0) & (z < edge.shape[::-1])).all(1)]
        edge[z[:, 1], z[:, 0]] = 1 + S.firm(i, z[:, i % 2], OUT[i] * z[:, 1 - i % 2])
    out, own = (page == 0) & (S.valid > 0), np.zeros_like(S.mask)
    n, cc, st, _ = cv2.connectedComponentsWithStats(page & S.valid & (1 - (S.mask | S.parts)), connectivity=4)
    for j in range(1, n):
        if min(st[j, 2:]) < 6:                       # schmale Splitter sind immer Tisch oder Schatten
            continue
        m = cc == j
        ends = edge[(cv2.dilate(m.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & (edge > 0) & (S.valid > 0)]
        if S.alike(m, out) < .03 or 20 < len(ends) < m.sum() / 10 and (ends == 2).mean() > .7:
            own[m] = 1
    return own


def find_page(rgb: np.ndarray, texts: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """(Ecken, Papiermaske) oder None, wenn das Papier nicht sicher erkennbar ist.

    Ecken: oben links, oben rechts, unten rechts, unten links in Leserichtung. Läuft das Papier schräg aus dem Foto,
    liegen Ecken außerhalb des Bildes: Nur so bleibt die Schrift gerade. Die Maske ist auf SIZE verkleinert: 0 Tisch,
    1 Papier, 2 farbiger Teil des Belegs."""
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
            back = cv2.invertAffineTransform(S.R)
            mask = np.maximum(mask, 2 * cv2.warpAffine(S.parts | _own(S, q), back, size, flags=_NEAREST))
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
