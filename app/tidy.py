"""Bonfotos automatisch begradigen und zuschneiden (lokal, nur Pillow + NumPy).

Vorsichtig: es wird nur eingegriffen, wenn der Beleg sich klar vom Hintergrund abhebt
(heller Beleg auf dunklerem Tisch) bzw. die Schräglage eindeutig erkennbar ist.
Sonst bleibt das Foto unverändert.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

WORK = 800            # Analysegröße (längste Seite)
MAX_ANGLE = 10.0      # Grad
STEP = 0.25
MIN_ANGLE = 0.5
MARGIN = 0.02
MIN_SIDE = 400       # kleinere Bilder (Grafiken, Vorschauen) bleiben unverändert


def _otsu(a: np.ndarray) -> int:
    hist = np.bincount(a.ravel(), minlength=256).astype(float)
    total = a.size
    sum_all = float(np.dot(np.arange(256), hist))
    w0 = s0 = 0.0
    best, thr = -1.0, 127
    for t in range(256):
        w0 += hist[t]
        if w0 == 0 or w0 == total:
            continue
        s0 += t * hist[t]
        m0, m1 = s0 / w0, (sum_all - s0) / (total - w0)
        between = w0 * (total - w0) * (m0 - m1) ** 2
        if between > best:
            best, thr = between, t
    return thr


def _largest_component(mask: np.ndarray) -> np.ndarray | None:
    """Größte zusammenhängende Fläche (4er-Nachbarschaft) einer kleinen Maske."""
    from collections import deque

    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    best: list | None = None
    for y0 in range(h):
        for x0 in range(w):
            if not mask[y0, x0] or seen[y0, x0]:
                continue
            comp, q = [], deque([(y0, x0)])
            seen[y0, x0] = True
            while q:
                y, x = q.popleft()
                comp.append((y, x))
                for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
            if best is None or len(comp) > len(best):
                best = comp
    if not best:
        return None
    out = np.zeros_like(mask, dtype=bool)
    ys, xs = zip(*best)
    out[list(ys), list(xs)] = True
    return out


def _bbox(gray: np.ndarray) -> tuple[int, int, int, int] | None:
    """Rechteck des hellen Belegs vor dunklerem Hintergrund, oder None wenn unklar."""
    thr = _otsu(gray)
    f = max(1, int(np.ceil(max(gray.shape) / 160)))
    h, w = gray.shape[0] // f * f, gray.shape[1] // f * f
    coarse = gray[:h, :w].reshape(h // f, f, w // f, f).mean(axis=(1, 3))
    comp = _largest_component(coarse > thr)
    if comp is None:
        return None
    ys, xs = np.nonzero(comp)
    y0, y1, x0, x1 = ys.min() * f, (ys.max() + 1) * f, xs.min() * f, (xs.max() + 1) * f
    area = (y1 - y0) * (x1 - x0) / (gray.shape[0] * gray.shape[1])
    if not 0.08 <= area <= 0.9:
        return None
    bright = gray > thr
    inside = np.zeros_like(bright)
    inside[y0:y1, x0:x1] = True
    contrast = gray[inside].mean() - gray[~inside].mean()
    if contrast < 50 or bright[inside].mean() < 0.6:
        return None
    return int(x0), int(y0), int(x1), int(y1)


def _angle(gray: np.ndarray) -> float:
    """Schräglage der Textzeilen (Projektionsprofil); 0 wenn nicht eindeutig."""
    ink = Image.fromarray(((gray < _otsu(gray)) * 255).astype(np.uint8))
    if np.asarray(ink).mean() < 1:
        return 0.0
    scores = {}
    for a in np.arange(-MAX_ANGLE, MAX_ANGLE + STEP / 2, STEP):
        rows = np.asarray(ink.rotate(float(a), resample=Image.NEAREST, fillcolor=0)).sum(axis=1, dtype=np.float64)
        scores[float(a)] = float(np.var(rows))
    best = max(scores, key=scores.get)
    if abs(best) < MIN_ANGLE or scores[best] < scores[0.0] * 1.15:
        return 0.0
    return best


def tidy(img: Image.Image, detect=None) -> Image.Image:
    """Begradigt und schneidet zu, wenn sicher erkennbar; sonst unverändert.

    detect(img) liefert optional die Rechtecke erkannter Textstellen. Der Zuschnitt wird so
    erweitert, dass jeder Text drin bleibt: Liegt ein Teil des Belegs im Schatten, ist er
    dunkler als die Otsu-Schwelle und fiele sonst samt Preisspalte weg."""
    if min(img.size) < MIN_SIDE:
        return img
    small = img.convert("L")
    small.thumbnail((WORK, WORK))
    scale = img.width / small.width
    gray = np.asarray(small)

    box = _bbox(gray)
    # Ohne erkannten Beleg nur bei überwiegend hellem Bild (Blatt füllt das Foto) begradigen
    region = gray[box[1]:box[3], box[0]:box[2]] if box else (gray if gray.mean() > 150 else None)
    angle = _angle(region) if region is not None and region.size > 10000 else 0.0
    if angle:
        bg = tuple(int(v) for v in np.median(np.asarray(img.convert("RGB")).reshape(-1, 3)[::97], axis=0))
        img = img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=bg if img.mode == "RGB" else bg[0])
        small = img.convert("L")
        small.thumbnail((WORK, WORK))
        scale = img.width / small.width
        box = _bbox(np.asarray(small))
    if box:
        x0, y0, x1, y1 = box
        mx, my = (x1 - x0) * MARGIN, (y1 - y0) * MARGIN
        crop = (max(0, int((x0 - mx) * scale)), max(0, int((y0 - my) * scale)),
                min(img.width, int((x1 + mx) * scale)), min(img.height, int((y1 + my) * scale)))
        crop = _keep_text(img, crop, detect)
        img = img.crop(crop)
    return img


def _keep_text(img: Image.Image, crop: tuple[int, int, int, int], detect) -> tuple[int, int, int, int]:
    if detect is None:
        return crop
    try:
        boxes = detect(img)
    except Exception:  # noqa: BLE001 – ohne Detektor lieber gar nicht zuschneiden als Text verlieren
        return (0, 0, img.width, img.height)
    if not boxes:
        return crop
    pad = max(8, int(0.01 * max(img.size)))
    x0, y0, x1, y1 = crop
    for bx0, by0, bx1, by1 in boxes:
        if by1 - by0 > 0.12 * img.height or (bx1 - bx0) * (by1 - by0) > 0.05 * img.width * img.height:
            continue  # keine Textzeile (Kanten, Muster des Untergrunds)
        x0, y0 = min(x0, bx0 - pad), min(y0, by0 - pad)
        x1, y1 = max(x1, bx1 + pad), max(y1, by1 + pad)
    return max(0, x0), max(0, y0), min(img.width, x1), min(img.height, y1)
