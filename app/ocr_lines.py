"""Boxen einer Detektor+Erkenner-OCR (RapidOCR) zu Textzeilen
in Lesereihenfolge zusammensetzen. Wichtig für Kassenbons: linker Text und rechtsbündiger
Preis landen in derselben Zeile.

Vorgehen: Schräglage aus den Oberkanten breiter Boxen schätzen (Median), Box-Mittelpunkte
um diesen Winkel zurückdrehen, dann Boxen nach y sortieren und einer Zeile zuordnen, wenn
sich ihr y-Bereich mit dem der Zeile um mind. 50 % der kleineren Höhe überlappt. Innerhalb
der Zeile nach x sortieren, Teile mit Leerzeichen verbinden."""
from __future__ import annotations
import math
from statistics import median


def _geom(box):
    xs = [p[0] for p in box]; ys = [p[1] for p in box]
    (x0, y0), (x1, y1) = box[0], box[1]  # Oberkante links -> rechts
    ang = math.atan2(y1 - y0, x1 - x0) if x1 - x0 > 1 else 0.0
    h = (math.dist(box[0], box[3]) + math.dist(box[1], box[2])) / 2
    w = (math.dist(box[0], box[1]) + math.dist(box[3], box[2])) / 2
    return sum(xs) / 4, sum(ys) / 4, w, h, ang


def group_lines(boxes, texts, overlap=0.5) -> list[str]:
    items = [(_geom(b), t) for b, t in zip(boxes, texts) if t and t.strip()]
    if not items:
        return []
    wide = [g[4] for g, _ in items if g[2] > 2 * g[3]]
    skew = median(wide) if wide else 0.0
    c, s = math.cos(-skew), math.sin(-skew)
    rows = []
    for (cx, cy, w, h, _), t in items:
        x = cx * c - cy * s; y = cx * s + cy * c
        rows.append((y - h / 2, y + h / 2, x - w / 2, t))
    rows.sort()
    lines: list[list] = []  # [top, bottom, [(x, text)]]
    for top, bot, x, t in rows:
        best, best_ov = None, 0.0
        for ln in lines[-4:]:  # nur die letzten Zeilen prüfen
            ov = min(bot, ln[1]) - max(top, ln[0])
            frac = ov / max(1e-6, min(bot - top, ln[1] - ln[0]))
            if frac > best_ov:
                best, best_ov = ln, frac
        if best is not None and best_ov >= overlap:
            best[2].append((x, t))
            # Zeilenbereich glätten statt aufblähen: Mittelwert der Grenzen
            n = len(best[2])
            best[0] = (best[0] * (n - 1) + top) / n; best[1] = (best[1] * (n - 1) + bot) / n
        else:
            lines.append([top, bot, [(x, t)]])
    lines.sort(key=lambda l: (l[0] + l[1]) / 2)
    return [" ".join(t for _, t in sorted(parts)) for _, _, parts in lines]
