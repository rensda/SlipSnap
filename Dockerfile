# SlipSnap – ein Container, keine externen Dienste
FROM python:3.14-slim

ARG VERSION=dev
ARG BUILT=
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SLIPSNAP_VERSION=${VERSION} \
    SLIPSNAP_BUILT=${BUILT} \
    SLIPSNAP_DATA_DIR=/data \
    SLIPSNAP_MASTER_KEY_FILE=/keys/master.key \
    SLIPSNAP_TLS_CERT=/certs/fullchain.pem \
    SLIPSNAP_TLS_KEY=/certs/privkey.pem \
    SLIPSNAP_PORT=8443 \
    TZ=Europe/Vienna

# Texterkennung (Tesseract, Deutsch + Englisch), PDF-Werkzeuge, HEIC-Dekoder (libheif ohne x265)
# und Pango/Schriften für WeasyPrint (Rechnung im Mailtext → PDF)
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-deu tesseract-ocr-eng poppler-utils libheif-examples libheif-plugin-libde265 tzdata \
    libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
# pip und setuptools werden zur Laufzeit nicht gebraucht (weniger Angriffsfläche, keine veralteten Pakete im Image)
# CVE-2026-137940: ImageMath in Pillow 13.0.0 kann abstürzen, SlipSnap nutzt es nicht → entfernen (entfällt mit Pillow 13.1.0)
RUN pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y pip setuptools wheel \
 && rm -rf /usr/local/lib/python3.14/ensurepip/_bundled \
 && rm /usr/local/lib/python3.14/site-packages/PIL/ImageMath.py /usr/local/lib/python3.14/site-packages/PIL/_imagingmath.*.so
COPY app ./app

LABEL org.opencontainers.image.title="SlipSnap" \
      org.opencontainers.image.description="Archive receipts and documents encrypted" \
      org.opencontainers.image.version="${VERSION}"

VOLUME ["/data", "/keys"]
EXPOSE 8443
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import os,ssl,urllib.request as u; tls=os.environ.get('SLIPSNAP_TLS','on')!='off'; c=ssl._create_unverified_context(); u.urlopen(('https' if tls else 'http')+'://127.0.0.1:'+os.environ['SLIPSNAP_PORT']+'/healthz', context=c if tls else None, timeout=4)"

CMD ["python", "-m", "app.server"]
