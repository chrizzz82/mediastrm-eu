FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    ca-certificates \
    curl \
    unzip \
    && curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir -U \
    fastapi \
    uvicorn \
    requests \
    "yt-dlp[default]" \
    python-multipart

WORKDIR /app
COPY server.py /app/server.py

EXPOSE 8082
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8082"]
