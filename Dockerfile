# Dockerfile para DrumPlay 🥁 (Optimizado para CPU)
FROM python:3.10-slim

# Instalar dependencias del sistema necesarias para audio, compilación y portaudio
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    git \
    build-essential \
    curl \
    portaudio19-dev \
    python3-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copiar requerimientos e instalar dependencias de Python
# Nota: Instalar PyTorch CPU primero ahorra >5.5 GB de descargas inútiles de CUDA GPU en servidores sin GPU
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu && \
    pip install --no-cache-dir -r /app/backend/requirements.txt && \
    pip install --no-cache-dir gunicorn

# Copiar todo el proyecto al contenedor
COPY . /app

# Crear directorios de trabajo para uploads y output
RUN mkdir -p /app/uploads /app/output /app/demo

# Variables de entorno para Python
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/backend

# Exponer el puerto del servidor Flask / Gunicorn
EXPOSE 5000

# Directorio de trabajo en el backend para ejecutar server.py
WORKDIR /app/backend

# Comando para arrancar el servidor en producción con Gunicorn
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", "--timeout", "300", "server:app"]
