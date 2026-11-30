# Flex Lyrics Aligner als HA-App. Home Assistant baut das Image selbst auf dem Gerät (kein GHCR, keine Signatur).
# Ohne Stimmfreistellung (kein PyTorch): passt auf aarch64 (HA Yellow) und amd64.
# Basis per Multi-Arch-Digest gepinnt (wie im Repo flex-lyrics-aligner); BUILD_FROM wird bewusst nicht genutzt,
# weil die HA-Basisimages auf Alpine/musl beruhen und onnxruntime dafür keine Pakete hat.
FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg libsndfile1 libsamplerate0 build-essential \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /app
COPY aligner /app/aligner
COPY run.py /app/run.py

# Textmodell fest ins Image: zur Laufzeit kein Internet nötig. /data bleibt für Ergebnisse und Optionen.
ENV ALIGNER_MODEL_DIR=/models ALIGNER_DATA=/data PYTHONUNBUFFERED=1
RUN python -c "from aligner.engines import MmsAligner; MmsAligner(); print('Textmodell geladen')"

EXPOSE 8770
CMD ["python", "/app/run.py"]
