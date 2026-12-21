FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY ai_center/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && useradd --uid 10001 --create-home ai-center \
    && mkdir -p /var/lib/ai-center/generic \
    && chown -R ai-center:ai-center /var/lib/ai-center
COPY --chown=ai-center:ai-center ai_center /app/ai_center
USER ai-center
EXPOSE 8000
CMD ["uvicorn", "ai_center.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
