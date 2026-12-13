# Dockerfile para DrumPlay 🥁 (Imagen Ligera Optimizada para CPU / 958MB GCP VM)
# Usa Python 3.11 + HPSS Multi-Banda + DTW Viterbi + yt-dlp + Mutagen + PyGuitarPro + Chromaprint
FROM python:3.11-slim

# Dependencias del sistema: ffmpeg (audio/yt-dlp), libsndfile1 (librosa), libchromaprint-tools (fpcalc)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    libchromaprint-tools \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Instalar dependencias Python de producción (sin PyTorch/Demucs innecesarios en servidor CPU)
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r /app/backend/requirements.txt

# Copiar código del proyecto
COPY . /app

# Crear directorios de trabajo
RUN mkdir -p /app/uploads /app/output /app/demo /app/scores

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/backend
ENV MAX_UPLOAD_CACHE_MB=250
ENV MAX_YOUTUBE_DURATION_SEC=720
ENV MAX_TOURNAMENT_CANDIDATES=6
ENV OMP_NUM_THREADS=1
ENV OPENBLAS_NUM_THREADS=1
ENV MKL_NUM_THREADS=1
ENV NUMEXPR_NUM_THREADS=1
ENV MALLOC_ARENA_MAX=2

EXPOSE 5000

WORKDIR /app/backend

# Gunicorn con 1 worker y 4 threads para baja huella de RAM en VM GCP
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", "--timeout", "300", "server:app"]
