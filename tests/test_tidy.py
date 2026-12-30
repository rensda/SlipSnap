"""Bonfotos begradigen und zuschneiden: vom Tisch bleibt nichts übrig, vom Beleg fehlt nichts."""
import io
import math

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import ocr, ocr_worker, storage, tidy
from app import paper as paper_module
from app.storage import normalize_upload, straighten_page
from conftest import jpeg_bytes
from test_orientation import needs_rapid, receipt

PAPER = (500, 900)
LINES = [(30, y, 30 + (y * 7) % 330 + 110, y + 12) for y in range(40, 860, 30)]


def write(d: ImageDraw.ImageDraw, lines, color=(30, 30, 30)):
    """Striche wie Buchstaben."""
    for x0, y0, x1, y1 in lines:
        for x in range(x0, x1 - 4, 9):
            d.rectangle([x, y0, x + 4, y1], fill=color)


def paper(color=(245, 245, 240)) -> Image.Image:
    img = Image.new("RGB", PAPER, color)
    write(ImageDraw.Draw(img), LINES)
    return img


def plain_table(size=(1200, 1600), color=(70, 60, 50)) -> np.ndarray:
    return np.full((size[1], size[0], 3), color, np.uint8)


def wooden_table(size=(1200, 1600)) -> np.ndarray:
    """Holztisch wie auf echten Fotos: links oben im Licht fast so hell wie Papier, sonst dunkel, schräge Maserung."""
    w, h = size
    y, x = np.mgrid[:h, :w].astype(np.float32)
    grain = np.sin((x * 0.17 + y) / 9) + 0.6 * np.sin((x * 0.17 + y) / 3.7 + 1)
    light = np.clip(1.25 - (x / w + y / h), 0, 1)
    rng = np.random.default_rng(1)
    base = 60 + 125 * light + grain * 14 + rng.normal(0, 5, (h, w))
    return np.clip(base[..., None] * np.array([1.0, 0.84, 0.66]), 0, 255).astype(np.uint8)


def photo(table: np.ndarray, sheet: Image.Image | None = None, angle=0.0, tilt=0.0, at=(0.5, 0.5), scale=1.0, lines=LINES):
    """Beleg perspektivisch auf den Tisch gelegt: (Foto, Textzeilen als Vierecke, Ecken des Papiers)."""
    sheet = sheet or paper()
    h, w = table.shape[:2]
    pw, ph = sheet.size
    a = math.radians(angle)
    corners = np.float32([[0, 0], [pw, 0], [pw, ph], [0, ph]])
    p = (corners - [pw / 2, ph / 2]) * scale
    p[:, 0] *= 1 + tilt * p[:, 1] / ph  # vom Handy weiter weg = schmäler
    p = p @ np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]]) + [w * at[0], h * at[1]]
    m = cv2.getPerspectiveTransform(corners, np.float32(p))
    mask = cv2.warpPerspective(np.full((ph, pw), 255, np.uint8), m, (w, h))
    out = np.where(mask[..., None] > 127, cv2.warpPerspective(np.asarray(sheet), m, (w, h)), table)
    lines = np.float32([[[x0, y0], [x1, y0], [x1, y1], [x0, y1]] for x0, y0, x1, y1 in lines])
    texts = cv2.perspectiveTransform(lines.reshape(-1, 1, 2), m).reshape(-1, 4, 2)
    return Image.fromarray(out), texts, p


def table_share(img: Image.Image) -> float:
    """Anteil der Fläche, der weder Papier noch Schrift ist (Holz ist bräunlich, der Beleg grau)."""
    a = np.asarray(img.convert("RGB")).astype(int)
    return float(((a[..., 0] - a[..., 2]) > 14).mean())


def skew(img: Image.Image) -> float:
    """Schräglage der gezeichneten Zeilen in Grad: Ober- und Unterkante der langen Balken."""
    dark = (np.asarray(img.convert("L")) < 110).astype(np.uint8)
    dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, np.ones((1, img.width // 40), np.uint8))
    angles = []
    for c in cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if w > 6 * h and w > 0.2 * img.width:
            vx, vy, _, _ = cv2.fitLine(c, cv2.DIST_L2, 0, 0.01, 0.01).ravel()
            angles.append(math.degrees(math.atan2(vy, vx)))
    assert len(angles) >= 5, "zu wenige Zeilen gefunden"
    return float(np.median(angles))


def lines_left(img: Image.Image) -> int:
    """Zahl der Zeilen im Ergebnis."""
    dark = np.asarray(img.convert("L")) < 110
    rows = dark[:, : img.width // 3].sum(axis=1) > img.width * 0.05
    return int(np.count_nonzero(np.diff(rows.astype(int)) == 1))


def assert_clean(out: Image.Image, sheet=PAPER, table=0.01):
    assert table_share(out) <= table, f"Tisch im Bild: {table_share(out):.1%}"
    assert abs(skew(out)) < 0.8
    assert lines_left(out) == len(LINES)
    assert abs(out.height / out.width / (sheet[1] / sheet[0]) - 1) < 0.08


@pytest.mark.parametrize("angle, tilt", [(0, 0), (4, 0), (-7, 0.1), (20, -0.15), (-35, 0.1)])
@pytest.mark.parametrize("table", [plain_table, wooden_table])
def test_only_the_receipt_is_left_and_straight(table, angle, tilt):
    img, texts, _ = photo(table(), angle=angle, tilt=tilt, at=(0.45, 0.5))
    assert_clean(tidy.tidy(img, detect=lambda im: texts))


def test_wooden_table_does_not_turn_the_photo():
    """Fund vom 23.12.2026: helles Holz galt als Papier. Das Foto wurde nach der Maserung um 10° gedreht, in ein
    größeres Bild mit einfarbigen Ecken gesetzt und gar nicht zugeschnitten."""
    img, texts, _ = photo(wooden_table(), angle=1.5, at=(0.4, 0.45))
    out = tidy.tidy(img, detect=lambda im: texts)
    assert out.width < 0.6 * img.width and out.height < 0.7 * img.height
    assert_clean(out)


def test_receipt_cut_off_by_the_photo():
    """Der Bon läuft unten aus dem Foto: seitlich zuschneiden, vorhandenen Text behalten."""
    img, texts, _ = photo(wooden_table(), angle=-3, at=(0.5, 0.85), scale=1.2)
    seen = np.array([t for t in texts if t[:, 1].max() < img.height])
    out = tidy.tidy(img, detect=lambda im: seen)
    assert table_share(out) < 0.02 and abs(skew(out)) < 0.8
    assert lines_left(out) >= len(seen)


def test_table_in_a_dent_of_the_paper_is_filled():
    """In einer Delle im oberen Rand ist der Tisch zu sehen, dort heller als ringsum: trotzdem kein Teil des Belegs."""
    sheet = paper()
    table = plain_table(color=(170, 125, 80))
    top = table.shape[0] // 2 - PAPER[1] // 2
    table[:top - 10] = (60, 44, 30)
    img, texts, _ = photo(table)
    ImageDraw.Draw(img).polygon([(500, top - 1), (740, top - 1), (700, top + 26), (540, top + 26)], fill=(170, 125, 80))
    out = tidy.tidy(img, detect=lambda im: texts)
    assert abs(out.height / sheet.height - 1) < 0.03
    assert table_share(out) < 0.001


def boxes_on(img: Image.Image, lines=LINES, size=PAPER) -> np.ndarray:
    """Textzeilen eines Bildes, das genau den Beleg zeigt."""
    lines = np.float32([[[x0, y0], [x1, y0], [x1, y1], [x0, y1]] for x0, y0, x1, y1 in lines])
    return lines * [img.width / size[0], img.height / size[1]]


@pytest.mark.parametrize("stored", [False, True])
def test_tidying_twice_changes_nothing(stored):
    img, texts, _ = photo(wooden_table(), angle=6)
    once = tidy.tidy(img, detect=lambda im: texts)
    assert once is not img
    assert tidy.tidy(once, detect=lambda im: boxes_on(im), stored=stored) is once


def test_stored_receipt_keeps_a_dark_footer():
    """„Text neu“ bei einem längst zugeschnittenen Beleg: ein Balken im Beleg ist kein Tisch."""
    sheet = paper()
    lines = LINES[:20]
    d = ImageDraw.Draw(sheet)
    d.rectangle([0, 660, *PAPER], fill=(245, 245, 240))
    d.rectangle([0, 780, *PAPER], fill=(90, 60, 40))
    img = sheet.resize((1000, 1800))
    assert tidy.tidy(img, detect=lambda im: boxes_on(im, lines), stored=True) is img


def test_stored_photo_with_table_is_repaired():
    img, texts, _ = photo(wooden_table(), angle=-10, at=(0.45, 0.5))
    assert_clean(tidy.tidy(img, detect=lambda im: texts, stored=True))


def invoice(*parts: str) -> tuple[Image.Image, list, list]:
    """Erfundene Rechnung mit farbigen Teilen: (Blatt, Textzeilen, Rechtecke, die erhalten bleiben müssen)."""
    img = Image.new("RGB", (900, 1272), (246, 246, 242))
    d = ImageDraw.Draw(img)
    x1 = 640 if "side" in parts else 820
    body = [(70, y, 90 + (y * 7) % (x1 - 220) + 130, y + 14) for y in range(240, 1000, 34)]
    write(d, body)
    keep, light = [], []
    if "head" in parts:
        keep.append((0, 0, 900, 150))
        light += [(70, 40, 480, 66), (70, 90, 330, 106)]
    if "foot" in parts:
        keep.append((0, 1130, 900, 1272))
        light += [(70, 1170, 600, 1184), (70, 1210, 420, 1224)]
    if "side" in parts:
        keep.append((690, 0, 900, 1272))
        light += [(720, y, 860, y + 14) for y in range(260, 700, 40)]
    for box in keep:
        d.rectangle(box, fill=(20, 60, 120))
    write(d, light, (250, 250, 250))
    if "seal" in parts:  # Siegel ohne Text im Fußbalken
        d.ellipse([780, 1160, 860, 1240], fill=(240, 200, 40))
    if "logo" in parts:  # Kopfbalken, in dem nur ein Bild steht
        d.rectangle([0, 0, 900, 120], fill=(0, 110, 60))
        d.ellipse([30, 15, 120, 105], fill=(250, 210, 0))
        keep.append((0, 0, 900, 120))
    if "fade" in parts:  # Farbverlauf
        for x in range(900):
            d.line([x, 0, x, 150], fill=(5 + x // 10, 50 + x // 7, 140 + x // 10))
        light = [(70, 40, 480, 66), (70, 90, 330, 106)]
        write(d, light, (250, 250, 250))
        keep.append((0, 0, 900, 150))
    if "slip" in parts:  # Zahlschein mit weißen Feldern
        d.rectangle([0, 860, 900, 1272], fill=(252, 236, 170))
        body = [b for b in body if b[3] < 850]
        for y in range(900, 1240, 50):
            d.rectangle([40, y, 600, y + 30], fill=(255, 253, 250))
            light.append((50, y + 8, 60 + (y * 7) % 300 + 200, y + 22))
        write(d, light)
        keep.append((0, 860, 900, 1272))
    if "frame" in parts:
        d.rectangle([40, 210, 860, 1030], outline=(30, 30, 30), width=3)
        d.rectangle([70, 1080, 230, 1240], fill=(20, 20, 20))  # QR-Code außerhalb des Rahmens
        keep.append((70, 1080, 230, 1240))
    return img, body + light, keep


@pytest.mark.parametrize("stored", [False, True])
@pytest.mark.parametrize("parts", [["head"], ["head", "foot"], ["foot", "seal"], ["logo"], ["fade"], ["slip"], ["side"],
                                   ["frame"]], ids="-".join)
def test_coloured_parts_and_frames_belong_to_the_receipt(parts, stored):
    """Kopfzeile, Fußzeile, Seitenleiste und alles außerhalb eines gedruckten Rahmens bleiben erhalten."""
    sheet, lines, keep = invoice(*parts)
    img, texts, _ = photo(plain_table((1400, 1800), (120, 95, 70)), sheet, angle=4, lines=lines)
    out = tidy.tidy(img, detect=lambda im: texts, stored=stored)
    assert abs(out.width / 900 - 1) < 0.03 and abs(out.height / 1272 - 1) < 0.03
    # weichgezeichnet vergleichen: Ein, zwei Punkte Versatz an den feinen Strichen sind kein Verlust
    got, want = (cv2.GaussianBlur(np.asarray(i, np.float32), (0, 0), 4) for i in (out.resize(sheet.size), sheet))
    for x0, y0, x1, y1 in keep:
        assert (np.abs(got - want)[y0 + 12:y1 - 12, x0 + 12:x1 - 12].max(2) < 50).mean() > 0.95
    full = sheet.resize((1350, 1908))  # dasselbe Blatt formatfüllend
    assert tidy.tidy(full, detect=lambda im: boxes_on(im, lines, sheet.size), stored=stored) is full


@pytest.mark.parametrize("table", [(120, 95, 70), (30, 30, 32), (200, 201, 203)])
@pytest.mark.parametrize("parts", [["head", "foot"], ["logo"]], ids="-".join)
def test_coloured_header_on_any_table(table, parts):
    """Auch auf hellgrauem Tisch, der dem Papier ähnlicher ist als der Kopfbalken."""
    sheet, lines, _ = invoice(*parts)
    img, texts, _ = photo(plain_table((1400, 1800), table), sheet, angle=-5, tilt=0.05, lines=lines)
    out = tidy.tidy(img, detect=lambda im: texts)
    assert abs(out.width / 920 - 1) < 0.04 and abs(out.height / 1272 - 1) < 0.03


@pytest.mark.parametrize("angle", [0, -5, 8])
@pytest.mark.parametrize("parts", [["head"], ["logo"], ["fade"]])
def test_header_cut_off_by_the_photo_stays(parts, angle):
    """Der farbige Kopf ist am Bildrand angeschnitten, seine Oberkante also nicht zu sehen."""
    sheet, lines, _ = invoice(*parts)
    img, texts, corners = photo(plain_table((1400, 1800), (200, 170, 130)), sheet, angle=angle, lines=lines)
    cut = round(corners[:2, 1].mean() + 60)
    img = img.crop((0, cut, *img.size))
    texts = np.array([t - [0, cut] for t in texts if t[:, 1].min() > cut])
    out = np.asarray(tidy.tidy(img, detect=lambda im: texts).convert("RGB")).astype(int)
    colored = np.ptp(out, axis=2) > 60
    assert abs(out.shape[1] / 920 - 1) < 0.04
    assert colored[: len(out) // 40].mean() > 0.4 and colored[len(out) // 5 :].mean() < 0.01


def test_sidebar_in_the_color_of_the_table_stays():
    """Blaue Leiste auf blauem Tisch: Dazwischen liegt eine Kante, also ist die Leiste kein Tischrest."""
    sheet, lines, _ = invoice("side")
    rng = np.random.default_rng(1)
    table = np.clip(plain_table((1400, 1800), (38, 76, 134)) + rng.normal(0, 4, (1800, 1400, 1)), 0, 255).astype(np.uint8)
    img, texts, corners = photo(table, sheet, angle=-4, lines=lines)
    cut = round(corners[:2, 1].mean() + 30)
    img = img.crop((0, cut, *img.size))
    out = np.asarray(tidy.tidy(img, detect=lambda im: texts - [0, cut]).convert("RGB")).astype(int)
    assert abs(out.shape[1] / 920 - 1) < 0.04
    assert (np.ptp(out[:, int(out.shape[1] * 0.8) : -20], axis=2) > 60).mean() > 0.8


def test_black_bar_across_the_receipt():
    """Unter dem schwarzen Balken steht nur noch eine Zeile: Der Bon geht dort trotzdem weiter."""
    sheet = paper()
    d = ImageDraw.Draw(sheet)
    d.rectangle([0, 600, *PAPER], fill=(245, 245, 240))
    d.rectangle([0, 620, 500, 690], fill=(20, 20, 20))
    lines = [line for line in LINES if line[3] < 600] + [(120, 645, 380, 665), (60, 820, 430, 832)]
    write(d, lines[-2:-1], (250, 250, 250))
    write(d, lines[-1:])
    for angle in (0, 4, -10):
        img, texts, _ = photo(wooden_table(), sheet, angle=angle, tilt=0.05, lines=lines)
        out = tidy.tidy(img, detect=lambda im: texts)
        assert abs(out.width / 512 - 1) < 0.04 and abs(out.height / 900 - 1) < 0.03
        assert table_share(out) < 0.01


def test_code_at_the_margin_of_a_long_receipt_stays():
    """Ein QR-Code knapp neben dem Papierrand ist kein Tischrest."""
    sheet = Image.new("RGB", (400, 2800), (245, 245, 240))
    lines = [(30, y, 30 + (y * 7) % 200 + 130, y + 12) for y in range(40, 2100, 30)]
    d = ImageDraw.Draw(sheet)
    write(d, lines)
    cells = np.random.default_rng(1).integers(0, 2, (20, 20)).astype(np.uint8)
    cells[:, 0] = 0
    sheet.paste(Image.fromarray(cells * 225 + 20).resize((240, 240), Image.NEAREST), (14, 2200))
    img, texts, _ = photo(plain_table((900, 3000), (120, 95, 70)), sheet, angle=2, lines=lines)
    out = np.asarray(tidy.tidy(img, detect=lambda im: texts).resize(sheet.size).convert("L"))
    assert out[2210:2430, 18:24].mean() < 60  # die schwarze Spalte links außen


def test_many_text_boxes():
    """Über 255 Textstellen: Die Zählung der Nachbarn darf nicht überlaufen."""
    page = np.zeros((480, 340, 3), np.float32)
    boxes = [[[x, y], [x + 12, y], [x + 12, y + 6], [x, y + 6]] for y in range(5, 465, 14) for x in range(5, 320, 40)]
    good, _ = paper_module._paper_boxes(page, np.array(boxes[:256], float))
    assert len(good) == 256 and good.all()


def test_photo_with_a_hairline_of_table():
    """Nur ein, zwei Punkte Tisch an einer Seite: zu wenig für die Trennung in halber Größe, aber kein Fehler."""
    sheet = paper().resize((1000, 1800))
    img = np.asarray(sheet).copy()
    img[:, -6:] = (60, 40, 30)
    out = tidy.tidy(Image.fromarray(img), detect=lambda im: boxes_on(im))
    assert out.width >= 990 and out.height == 1800


def test_result_stays_within_the_memory_limit(monkeypatch):
    monkeypatch.setattr(tidy, "MAX_AREA", 1_000_000)
    img, texts, _ = photo(plain_table(), angle=8, scale=1.6)
    out = tidy.tidy(img, detect=lambda im: texts)
    assert out is not img and out.width * out.height < 1_010_000


def test_repaired_photo_is_not_stored_larger_than_new_ones(monkeypatch):
    monkeypatch.setattr(storage, "_straighten", lambda img, stored=False: img.resize((1000, 4000)))
    buf = io.BytesIO()
    paper().save(buf, "JPEG")
    content, _ = storage.straighten_page(buf.getvalue())
    assert max(Image.open(io.BytesIO(content)).size) == storage.STORE_MAX_SIDE


def test_leaves_unclear_photos_alone():
    page = Image.new("RGB", (1200, 1600), (250, 250, 250))
    ImageDraw.Draw(page).rectangle([100, 100, 300, 120], fill=0)
    noise = Image.effect_noise((900, 900), 80).convert("RGB")
    dark = Image.new("RGB", (800, 600), (20, 20, 20))
    for img in (page, noise, dark, Image.fromarray(wooden_table())):
        for texts in (None, [], np.zeros((0, 4, 2))):
            assert tidy.tidy(img, detect=lambda im: texts) is img
        assert tidy.tidy(img) is img


def test_page_that_fills_the_photo_is_only_straightened():
    sheet = paper().resize((1000, 1800))
    img, _, corners = photo(plain_table((1000, 1800)), sheet, scale=1.1, angle=3)
    m = cv2.getPerspectiveTransform(np.float32([[0, 0], [1000, 0], [1000, 1800], [0, 1800]]), np.float32(corners))
    texts = cv2.perspectiveTransform(boxes_on(sheet).astype(np.float32).reshape(-1, 1, 2), m).reshape(-1, 4, 2)
    texts = np.clip(texts, 0, [999, 1799])  # am Bildrand abgeschnittene Zeilen erkennt der Detektor auch
    out = tidy.tidy(img, detect=lambda im: texts)
    assert abs(skew(out)) < 0.8
    assert out.width >= img.width and out.height >= img.height  # nichts abgeschnitten


def test_small_images_unchanged():
    img = Image.new("RGB", (64, 48), "black")
    img.paste((255, 255, 255), (10, 5, 40, 45))
    assert tidy.tidy(img) is img


def test_text_in_the_shadow_is_kept():
    """Ein Schatten quer über dem Bon (dunkler als der helle Tisch) darf die Preisspalte nicht kosten."""
    img, texts, _ = photo(plain_table(color=(120, 100, 80)), angle=2)
    a = np.asarray(img).astype(np.float32)
    y, x = np.mgrid[:a.shape[0], :a.shape[1]]
    a[(x * 0.8 + y * 0.3) > 850] *= 0.42
    out = tidy.tidy(Image.fromarray(a.astype(np.uint8)), detect=lambda im: texts)
    lit = np.asarray(out.convert("L")).astype(np.float32)
    assert out.height > 860 and out.width > 470
    assert (lit[:, -out.width // 5:].mean() > 40)


def test_detector_error_keeps_the_photo(monkeypatch):
    def broken(im):
        raise RuntimeError("kaputt")
    monkeypatch.setattr(ocr, "text_boxes", broken)
    monkeypatch.setattr(ocr, "orientation", lambda im: 0)
    img, _, _ = photo(plain_table(), angle=4)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    assert Image.open(io.BytesIO(normalize_upload(buf.getvalue(), "image/jpeg")[0])).size == img.size


def receipt_on_wood() -> bytes:
    """Lesbarer Bon, schief auf dem Holztisch."""
    buf = io.BytesIO()
    photo(wooden_table((1500, 2000)), receipt(), angle=8, tilt=0.06, at=(0.45, 0.5))[0].save(buf, "JPEG", quality=92)
    return buf.getvalue()


def assert_only_receipt(img: Image.Image):
    assert abs(img.height / img.width / (1200 / 800) - 1) < 0.08
    assert table_share(img) < 0.01
    text = "".join(ocr.rapid_text(img).split())
    for line in ("Filiale1010", "3,02", "DebitMastercard"):
        assert line in text
    assert abs(paper_module.text_tilt(ocr.text_boxes(img))) < 1


def upload_untidied(admin, app, monkeypatch, content: bytes, visibility="private") -> str:
    """Beleg, den eine ältere Version schief und mit Tisch gespeichert hat: Adresse."""
    with monkeypatch.context() as m:
        m.setattr(tidy, "tidy", lambda img, **_: img)
        r = admin.client.post("/api/docs", data={"visibility": visibility},
                              files=[("files", ("bon.jpg", content, "image/jpeg"))])
        assert r.status_code == 200, r.text
        app.state.ctx.ocr.wait(120)
    return f"/api/docs/{r.json()['id']}"


@needs_rapid
def test_upload_keeps_only_the_receipt():
    content, mime, thumb = normalize_upload(receipt_on_wood(), "image/jpeg")
    assert mime == "image/jpeg"
    assert_only_receipt(Image.open(io.BytesIO(content)))
    assert table_share(Image.open(io.BytesIO(thumb))) < 0.02


@needs_rapid
def test_rerun_ocr_repairs_a_stored_photo(admin, app, monkeypatch):
    """„Text neu“ schneidet auch Fotos zu, die eine ältere Version schief und mit Tisch gespeichert hat."""
    url = upload_untidied(admin, app, monkeypatch, receipt_on_wood())
    page = lambda **p: Image.open(io.BytesIO(admin.client.get(f"{url}/pages/1", params=p).content))  # noqa: E731
    assert page().size == (1500, 2000)

    assert admin.client.post(f"{url}/ocr").status_code == 200
    app.state.ctx.ocr.wait(120)
    assert_only_receipt(page())
    assert table_share(page(thumb=1)) < 0.02
    before = admin.client.get(f"{url}/pages/1").content
    assert admin.client.post(f"{url}/ocr").status_code == 200  # noch einmal: es gibt nichts mehr zu tun
    app.state.ctx.ocr.wait(120)
    assert admin.client.get(f"{url}/pages/1").content == before
    d = admin.client.get(url).json()
    assert d["ocr_status"] == "done" and "3,02" in d["text"]


@needs_rapid
def test_crop_button_repairs_the_photo_and_leaves_the_text_alone(admin, app, monkeypatch):
    url = upload_untidied(admin, app, monkeypatch, receipt_on_wood())
    assert admin.client.patch(url, json={"title": "Mein Titel"}).status_code == 200
    page = lambda **p: Image.open(io.BytesIO(admin.client.get(f"{url}/pages/1", params=p).content))  # noqa: E731
    before = admin.client.get(url).json()
    assert page().size == (1500, 2000)

    monkeypatch.setattr(ocr, "recognize", lambda *_, **__: pytest.fail("Text darf nicht neu gelesen werden"))
    old = admin.client.get(f"{url}/pages/1").content
    r = admin.client.post(f"{url}/pages/1/crop")
    assert r.status_code == 200 and r.json() == {"changed": True}
    assert_only_receipt(page())
    assert table_share(page(thumb=1)) < 0.02
    after = admin.client.get(url).json()
    assert after["ocr_status"] == "done"
    assert (after["text"], after["meta"]) == (before["text"], before["meta"])
    assert after["pages"][0]["size"] != before["pages"][0]["size"]  # sonst zeigt die App weiter das alte Bild

    data = admin.client.get(f"{url}/pages/1").content
    assert admin.client.post(f"{url}/pages/1/crop").json() == {"changed": False}
    assert admin.client.get(f"{url}/pages/1").content == data

    assert admin.client.post(f"{url}/pages/1/uncrop").status_code == 200  # Rückgängig
    assert admin.client.get(f"{url}/pages/1").content == old
    assert table_share(page(thumb=1)) > 0.3
    assert admin.client.get(url).json()["pages"][0]["size"] == before["pages"][0]["size"]
    assert admin.client.post(f"{url}/pages/1/uncrop").status_code == 404  # geht nur einmal


def test_crop_button_is_bolder_than_reading_the_text_again(monkeypatch):
    """Ein Streifen Tisch an nur einer Seite: „Text neu“ lässt gespeicherte Fotos dann in Ruhe, der Knopf nicht."""
    img, texts, corners = photo(wooden_table())
    x0, y0, x1, y1 = *corners[0], *corners[2]
    box = [round(v) for v in (x0, y0, x1 + 90, y1)]
    img, texts = img.crop(box), texts - [box[0], box[1]]
    monkeypatch.setattr(ocr, "text_boxes", lambda im: texts)
    monkeypatch.setattr(ocr, "orientation", lambda im: 0)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=95)
    assert straighten_page(buf.getvalue()) is None
    content, _ = straighten_page(buf.getvalue(), stored=False)
    assert abs(Image.open(io.BytesIO(content)).width - PAPER[0]) < 15


def crop_by_half(monkeypatch):
    """Statt der echten Erkennung: jedes Foto verliert die rechte Hälfte."""
    monkeypatch.setattr(ocr, "orientation", lambda im: 0)
    monkeypatch.setattr(tidy, "tidy", lambda im, **_: im.crop((0, 0, im.width // 2, im.height)))


def test_crop_button_only_for_own_and_finished_receipts(family, app, monkeypatch):
    admin, anna = family
    url = upload_untidied(admin, app, monkeypatch, jpeg_bytes(unique=True))
    crop = f"{url}/pages/1/crop"
    crop_by_half(monkeypatch)
    assert anna.client.post(crop).status_code == anna.client.post(f"{url}/pages/1/uncrop").status_code == 404
    with app.state.ctx.db.transaction() as conn:
        conn.execute("UPDATE documents SET ocr_status='pending'")
    assert admin.client.post(crop).status_code == 409
    with app.state.ctx.db.transaction() as conn:
        conn.execute("UPDATE documents SET ocr_status='done'")
    assert admin.client.post(f"{url}/pages/2/crop").json() == {"changed": False}
    assert admin.client.post(crop).json() == {"changed": True}
    assert admin.client.delete(url).status_code == 200
    assert admin.client.post(crop).status_code == admin.client.post(f"{url}/pages/1/uncrop").status_code == 404


def test_crop_of_a_shared_receipt_is_logged(family, app, monkeypatch):
    admin, anna = family
    url = upload_untidied(admin, app, monkeypatch, jpeg_bytes(unique=True), visibility="shared")
    crop_by_half(monkeypatch)
    assert anna.client.post(f"{url}/pages/1/crop").json() == {"changed": True}
    entry = admin.client.get("/api/audit").json()["entries"][0]
    assert (entry["action"], entry["user"], entry["detail"]) == ("update", "Anna", {"fields": ["Foto"]})


def test_crop_while_the_receipt_gets_a_new_key(admin, app, monkeypatch):
    """Während des Zuschneidens auf „nur für mich“ gestellt: keine falsche Meldung, das Foto bleibt heil."""
    url = upload_untidied(admin, app, monkeypatch, jpeg_bytes(unique=True), visibility="shared")
    old = admin.client.get(f"{url}/pages/1").content
    crop_by_half(monkeypatch)
    cut = tidy.tidy

    def meanwhile(im, **k):
        assert admin.client.patch(url, json={"visibility": "private"}).status_code == 200
        return cut(im, **k)
    monkeypatch.setattr(tidy, "tidy", meanwhile)
    assert admin.client.post(f"{url}/pages/1/crop").status_code == 409
    assert admin.client.get(f"{url}/pages/1").content == old
    assert admin.client.post(f"{url}/pages/1/uncrop").status_code == 404


def test_old_photos_do_not_fill_the_memory(admin, app, monkeypatch):
    urls = [upload_untidied(admin, app, monkeypatch, jpeg_bytes(unique=True)) for _ in range(3)]
    crop_by_half(monkeypatch)
    monkeypatch.setattr(ocr_worker, "KEEP_BYTES", 1)
    for url in urls:
        assert admin.client.post(f"{url}/pages/1/crop").json() == {"changed": True}
    assert [admin.client.post(f"{url}/pages/1/uncrop").status_code for url in urls] == [404, 404, 200]


def test_only_who_cropped_gets_the_old_photo_back(family, app, monkeypatch):
    """Erst zugeschnitten, dann für alle freigegeben: Was weggeschnitten ist, sehen die anderen nicht."""
    admin, anna = family
    url = upload_untidied(admin, app, monkeypatch, jpeg_bytes(unique=True))
    crop_by_half(monkeypatch)
    assert admin.client.post(f"{url}/pages/1/crop").json() == {"changed": True}
    assert admin.client.patch(url, json={"visibility": "shared"}).status_code == 200
    cut = anna.client.get(f"{url}/pages/1").content
    assert anna.client.post(f"{url}/pages/1/uncrop").status_code == 404
    assert anna.client.get(f"{url}/pages/1").content == cut
    assert admin.client.post(f"{url}/pages/1/uncrop").status_code == 200  # der Besitzer kann es weiterhin


def rubber_mat(size=(1500, 1500)) -> np.ndarray:
    """Dunkle Gummimatte in der Sonne: Wabenmuster, senkrechte Rippen und ein harter Schatten quer darüber."""
    w, h = size
    y, x = np.mgrid[:h, :w].astype(np.float32)
    a = 62 + 16 * np.sin(x / 3.2) * np.sin(y / 3.7) + np.random.default_rng(1).normal(0, 4, (h, w))
    a[((x + y * 0.04) % 230) < 34] *= 0.4
    a[(x * 0.7 - y * 0.5 > 250) & (x * 0.7 - y * 0.5 < 620)] *= 0.45
    return np.clip(a[..., None] * np.array([1.0, 0.99, 0.95]), 0, 255).astype(np.uint8)


DARK_LABEL, WHITE_LABEL = ((32, 32, 36), (205, 205, 205)), ((236, 236, 231), (60, 60, 60))


def with_label(img: Image.Image, texts, at, angle=0, size=(180, 40), color=DARK_LABEL):
    """Schild mit Aufdruck neben dem Bon, den die Texterkennung als Zeile meldet."""
    w, h = size
    label = Image.new("RGB", (w + 60, h + 60), color[0])
    write(ImageDraw.Draw(label), [(30, 30, 30 + w, 30 + h)], color[1])
    hole = Image.new("L", label.size, 255).rotate(-angle, expand=True)
    img.paste(label.rotate(-angle, expand=True), (round(at[0] - hole.width / 2), round(at[1] - hole.height / 2)), hole)
    a = math.radians(angle)
    box = np.array([[-w, -h], [w, -h], [w, h], [-w, h]]) / 2 @ np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])
    return img, np.concatenate([texts, [box + at]])


@pytest.mark.parametrize("color", [DARK_LABEL, WHITE_LABEL], ids=["dark", "white"])
@pytest.mark.parametrize("angle", [0, 5, 30])
@pytest.mark.parametrize("at", [(1310, 1300), (200, 700)])
@pytest.mark.parametrize("scale", [1.0, 1.8])
def test_print_on_the_table_does_not_stop_the_crop(scale, at, angle, color):
    """Fund vom 30.12.2026: Neben dem Bon lag ein Schloss mit hellem, schrägem Schild. Es galt als Teil des Belegs,
    deshalb wurde gar nicht zugeschnitten. Mit 1.8 läuft der Bon oben und unten aus dem Foto."""
    sheet = paper().resize((400, 900))
    lines = [(x0 * 0.8, y0, x1 * 0.8, y1) for x0, y0, x1, y1 in LINES]
    img, texts, _ = photo(rubber_mat(), sheet, angle=1, at=(0.5, 0.5), scale=scale, lines=lines)
    texts = texts[(texts[..., 1].min(1) > 0) & (texts[..., 1].max(1) < img.height)]
    img, texts = with_label(img, texts, at, angle, color=color)
    out = tidy.tidy(img, detect=lambda im: texts)
    assert abs(out.width / (400 * scale) - 1) < 0.05
    assert abs(out.height / min(900 * scale, 1500) - 1) < 0.05
    assert (np.asarray(out.convert("L").resize((400, 900)))[:, :8] > 150).mean() > 0.97


def test_small_second_receipt_is_kept():
    """Neben dem Bon liegt ein kleiner Zettel mit vier Zeilen in derselben Papierfarbe: Er darf nicht wegfallen."""
    img, texts, _ = photo(rubber_mat(), paper().resize((400, 900)), angle=1, scale=1.3,
                          lines=[(x0 * 0.8, y0, x1 * 0.8, y1) for x0, y0, x1, y1 in LINES])
    d = ImageDraw.Draw(img)
    d.rectangle([1130, 1100, 1400, 1300], fill=(245, 245, 240))
    slip = [(1150, y, 1350, y + 14) for y in range(1120, 1280, 40)]
    write(d, slip)
    texts = np.concatenate([texts, [[[a, b], [c, b], [c, e], [a, e]] for a, b, c, e in slip]])
    out = tidy.tidy(img, detect=lambda im: texts)
    assert out is img or out.width > 880


@pytest.mark.parametrize("fill", [False, True])
@pytest.mark.parametrize("color", [(20, 60, 120), (45, 45, 48)])
@pytest.mark.parametrize("light", [[(200, 1160, 700, 1184)], [(12, 600, 118, 614)], [(782, 300, 888, 314), (200, 60, 600, 84)]])
def test_text_in_a_coloured_frame_is_kept(light, color, fill):
    """Farbiger Rahmen rund um das weiße Feld, im Rahmen steht Schrift: Das ist der Beleg, kein Tisch."""
    sheet = Image.new("RGB", (900, 1272), color)
    d = ImageDraw.Draw(sheet)
    d.rectangle([130, 130, 770, 1100], fill=(246, 246, 242))
    lines = [(170, y, 300 + (y * 7) % 400, y + 14) for y in range(170, 1060, 34)]
    write(d, lines)
    write(d, light, (250, 250, 250))
    img, texts = sheet.resize((1350, 1908)), boxes_on(sheet.resize((1350, 1908)), lines + light, sheet.size)
    if not fill:
        img, texts, _ = photo(plain_table((1400, 1800), (150, 125, 95)), sheet, angle=3, lines=lines + light)
    found = paper_module.find_page(np.asarray(img), texts)
    assert found is None or all(cv2.pointPolygonTest(np.float32(found[0]), tuple(map(float, t.mean(0))), False) > 0 for t in texts)
