"""Belegfotos begradigen und zuschneiden (lokal, OpenCV): übrig bleibt nur der Beleg, gerade und ohne Tisch.

Vorsichtig: Zugeschnitten wird nur, wenn der Papierrand rund um die Schrift sicher erkennbar ist (paper.find_page).
Sonst wird das Foto höchstens nach den Textzeilen gerade gedreht, ohne etwas wegzuschneiden.
"""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from . import paper

MIN_SIDE = 400        # kleinere Bilder (Grafiken, Vorschauen) bleiben unverändert
MAX_SIDE = 32_000     # größere Bilder kann OpenCV nicht entzerren
MAX_AREA = 80_000_000 # Bildpunkte im Ergebnis; ein schmales Bild schräg gedreht bräuchte sonst mehrere GB
MIN_ANGLE = 1.0       # Grad; darunter lohnt das Drehen nicht
MIN_STORED = 2.0      # dasselbe für schon gespeicherte Bilder: etwas schief gedruckt ist kein Grund, sie neu zu speichern
MAX_ANGLE = 20.0      # nur nach den Zeilen, ohne erkanntes Papier
WHOLE, WHOLE_ANGLE = 0.015, 1.5  # Ecken so nah (Anteil der Seite) an den Bildecken und so gerade: nichts zu tun
INSIDE = 0.7          # so viel vom Viereck muss im Foto liegen, der Rest wäre erfunden
CUT, CUT_ONE = 0.04, 0.2  # Anteil des Fotos, ab dem an zwei Seiten bzw. an einer wirklich Tisch zu sehen ist
NO_CUT = 0.01         # darunter liegt das Papier an dieser Seite am Bildrand
FILL = 1000           # Rechengröße für das Auffüllen der Ränder
FILL_DEPTH = 0.15     # Tischreste reichen höchstens so weit ins Bild (Anteil der kurzen Seite)
RIM = 8               # Punkte (bei FILL) am Rand, in denen auch schmale dunkle Splitter Tisch sind


def tidy(img: Image.Image, detect=None, stored: bool = False) -> Image.Image:
    """Nur der Beleg, gerade gerichtet. Ist nichts zu tun oder nichts sicher erkennbar, kommt dasselbe Bild zurück.

    detect(img) liefert die Vierecke der erkannten Textstellen (ocr.text_boxes): Sie sagen, wo Papier liegt und wie es
    gedreht ist, und kein erkannter Text darf wegfallen.
    stored: Das Bild war schon gespeichert und ist meist längst zugeschnitten. Dann ist eine Kante an nur einer Seite
    eher ein Falz oder ein Balken im Beleg als der Tisch, und das Bild behält seine Ränder."""
    if detect is None or min(img.size) < MIN_SIDE or max(img.size) > MAX_SIDE:
        return img
    texts = detect(img)
    if texts is None or not len(texts):
        return img
    texts = np.asarray(texts, float).reshape(-1, 4, 2)
    found = paper.find_page(np.asarray(img.convert("RGB")), texts)
    if found is not None:
        if _whole(found[0], img.size):
            return img
        if _plausible(found[0], img.size, stored):
            return _flatten(img, *found, texts)
    corners = _level(img, texts, MIN_STORED if stored else MIN_ANGLE)
    return img if corners is None else _flatten(img, corners, None, texts)


def _whole(corners: np.ndarray, size: tuple[int, int]) -> bool:
    """Zeigt das Foto schon nur den Beleg, und steht er gerade?"""
    w, h = size
    off = np.abs(corners - [[0, 0], [w, 0], [w, h], [0, h]])
    slope = max(abs(corners[1, 1] - corners[0, 1]), abs(corners[2, 1] - corners[3, 1])) / w
    return (off / [w, h]).max() < WHOLE and slope < np.tan(np.radians(WHOLE_ANGLE))


def _plausible(corners: np.ndarray, size: tuple[int, int], stored: bool) -> bool:
    """Ist das, was wegfällt, wirklich der Tisch?"""
    q = np.float32(corners / size)                   # Foto = Einheitsquadrat
    photo = np.float32([[0, 0], [1, 0], [1, 1], [0, 1]])
    if cv2.intersectConvexConvex(q, photo)[0] < INSIDE * cv2.contourArea(q):
        return False
    x, y = (np.mgrid[:200, :200] + 0.5) / 200
    side = np.roll(q, -1, 0) - q                     # außen liegt im Uhrzeigersinn links
    top, right, bottom, left = (((x - a) * d - (y - b) * c > 0).mean() for (a, b), (c, d) in zip(q, side))
    if max(left, right) < NO_CUT:                    # nur oben/unten: Falz, Linie oder farbiger Balken quer über den Beleg
        return max(top, bottom) < NO_CUT
    return not stored or max(left, right) >= CUT_ONE or min(left, right) >= CUT or (
        max(left, right) >= CUT and max(top, bottom) >= CUT)


def _level(img: Image.Image, texts: np.ndarray, least: float) -> np.ndarray | None:
    """Ecken, die das ganze Foto nach den Textzeilen gerade drehen."""
    tilt = paper.text_tilt(texts)
    if tilt is None or not least <= abs(tilt) <= MAX_ANGLE:
        return None
    w, h = img.size
    turn = cv2.getRotationMatrix2D((w / 2, h / 2), tilt, 1)
    photo = cv2.transform(np.array([[[0., 0], [w, 0], [w, h], [0, h]]]), turn)[0]
    (x0, y0), (x1, y1) = photo.min(0), photo.max(0)
    box = np.array([[[x0, y0], [x1, y0], [x1, y1], [x0, y1]]])
    return cv2.transform(box, cv2.invertAffineTransform(turn))[0]


def _flatten(img: Image.Image, corners: np.ndarray, mask: np.ndarray | None, texts: np.ndarray) -> Image.Image:
    """Das Viereck perspektivisch zu einem Rechteck entzerren und Tischreste am Rand auffüllen (mask: Papierfläche des
    Fotos in beliebiger Größe; ohne sie wird nur aufgefüllt, was außerhalb des Fotos liegt)."""
    tl, tr, br, bl = corners
    w = max(np.hypot(*(tr - tl)), np.hypot(*(br - bl)))
    h = max(np.hypot(*(bl - tl)), np.hypot(*(br - tr)))
    fit = min(1.0, (MAX_AREA / max(1.0, w * h)) ** 0.5)
    w, h = max(1, round(w * fit)), max(1, round(h * fit))
    if max(w, h) > MAX_SIDE:
        return img
    m = cv2.getPerspectiveTransform(np.float32(corners), np.float32([[0, 0], [w, 0], [w, h], [0, h]]))
    out = cv2.warpPerspective(np.asarray(img), m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    z = min(1.0, FILL / max(w, h))
    size = (max(1, round(w * z)), max(1, round(h * z)))
    small = np.diag([size[0] / w, size[1] / h, 1.0]) @ m
    grid = np.dstack(np.meshgrid(np.arange(size[0]) + 0.5, np.arange(size[1]) + 0.5)).astype(np.float32)
    at = cv2.perspectiveTransform(grid, np.linalg.inv(small)) / np.float32(img.size)   # Lage im Foto, 0 bis 1
    in_photo = ((at >= 0) & (at <= 1)).all(2)
    paper_at = np.ones(in_photo.shape, np.float32) if mask is None else cv2.remap(
        mask.astype(np.float32), (at * np.float32(mask.shape[::-1]) - 0.5).astype(np.float32), None, cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE)
    boxes = cv2.perspectiveTransform(texts.reshape(-1, 1, 2), small).reshape(-1, 4, 2)
    _fill_edges(out, paper_at, in_photo, boxes, rim=RIM if mask is not None else 0)
    return Image.fromarray(out)


def _fill_edges(out: np.ndarray, paper_at: np.ndarray, in_photo: np.ndarray, boxes: np.ndarray, rim: int) -> None:
    """Geknicktes oder eingerissenes Papier füllt kein Rechteck. Was am Rand vom Tisch übrig ist (oder außerhalb des
    Fotos liegt), bekommt die Farbe des Papiers daneben."""
    h, w = paper_at.shape
    on_paper = paper_at > 0.5
    text = (paper_at > 1.5).astype(np.uint8)         # farbige Teile des Belegs bleiben wie die Schrift unberührt
    for b in boxes:
        line = min(np.hypot(*(b[1] - b[0])), np.hypot(*(b[3] - b[0])))
        cv2.fillConvexPoly(text, np.round(b).astype(np.int32), 1)
        cv2.polylines(text, [np.round(b).astype(np.int32)], True, 1, 2 * max(1, round(line * 0.15)))
    free = (text == 0) & in_photo
    y, x = np.mgrid[:h, :w]
    depth = np.minimum(np.minimum(x, w - 1 - x), np.minimum(y, h - 1 - y))
    small = cv2.resize(out, (w, h), interpolation=cv2.INTER_AREA)
    k = max(3, h // 60, w // 60) | 1
    plain = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))  # Papier ohne Schrift
    table = ~in_photo
    _, parts = cv2.connectedComponents((free & ~on_paper).astype(np.uint8), connectivity=4)
    for i in np.unique(parts[depth == 0]):
        if i and depth[parts == i].max() <= FILL_DEPTH * min(w, h):
            table |= parts == i
    # Die Maske ist grob: dunkle Splitter direkt an der Kante gehören auch zum Tisch (ein QR-Code knapp daneben nicht)
    dark = cv2.absdiff(plain, small)
    dark = free & (depth < rim) & ((dark if dark.ndim == 2 else dark.max(2)) > 25)
    _, parts = cv2.connectedComponents(dark.astype(np.uint8), connectivity=4)
    table |= np.isin(parts, parts[(depth == 0) & (parts > 0)])
    # knapp ins Papier hinein, damit kein Saum stehen bleibt
    table = cv2.dilate(table.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) & (free | ~in_photo)
    source = cv2.erode((~table).astype(np.uint8), np.ones((5, 5), np.uint8))
    if not table.any() or not source.any():
        return
    _, label = cv2.distanceTransformWithLabels(1 - source, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    nearest = np.zeros((label.max() + 1, *plain.shape[2:]), np.uint8)
    nearest[label[source > 0]] = plain[source > 0]
    tone = cv2.GaussianBlur(nearest[label], (0, 0), 3)
    size = (out.shape[1], out.shape[0])
    cover = cv2.resize(table.astype(np.uint8) * 255, size, interpolation=cv2.INTER_LINEAR) > 127
    cv2.copyTo(cv2.resize(tone, size, interpolation=cv2.INTER_LINEAR), cover.astype(np.uint8), out)
