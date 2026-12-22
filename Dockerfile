FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY ceca_center/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && useradd --uid 10001 --create-home ceca-center \
    && mkdir -p /var/lib/ai-center/generic \
    && chown -R ceca-center:ceca-center /var/lib/ai-center
RUN pip install --timeout 90 --retries 6 --no-cache-dir textual==3.7.1 \
    && printf '%s\n' '#!/bin/sh' 'exec python -m ceca_center.cli "$@"' > /usr/local/bin/ceca \
    && chmod 755 /usr/local/bin/ceca
COPY --chown=ceca-center:ceca-center ceca_center /app/ceca_center
COPY custom_addons /app/custom_addons
COPY pyproject.toml /app/
USER ceca-center
EXPOSE 8000
CMD ["uvicorn", "ceca_center.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
