FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN groupadd --gid 10001 plant \
    && useradd --uid 10001 --gid plant --create-home --shell /usr/sbin/nologin plant

COPY pyproject.toml README.md ./
COPY plant_monitor ./plant_monitor

RUN pip install --no-cache-dir . \
    && mkdir -p /app/data \
    && chown -R plant:plant /app

USER plant

VOLUME ["/app/data"]

CMD ["plant", "monitor"]
