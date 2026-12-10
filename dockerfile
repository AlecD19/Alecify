FROM python:3.11-slim AS builder

# Instalar dependencias de compilación solo para wheels
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libmariadb-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# -------------------------------------------------
FROM python:3.11-slim AS runtime

# Usuario no-root
RUN groupadd -r appuser && useradd -r -g appuser appuser

# Dependencias runtime mínimas
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmariadb3 tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=builder /install /usr/local
COPY --chown=appuser:appuser . .

# Volumen persistente para .cache y SQLite
RUN mkdir -p /app/data && chown -R appuser:appuser /app/data
VOLUME ["/app/data"]

USER appuser
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=America/Mexico_City

EXPOSE 8090
CMD ["python", "-m", "alecify.main"]