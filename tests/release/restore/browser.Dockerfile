FROM python:3.12.9-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 libnss3-tools \
 && pip install --no-cache-dir playwright==1.65.3 \
 && playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --create-home browser
COPY tests/release/restore/browser.py /opt/finora-browser.py
USER browser
CMD ["python", "/opt/finora-browser.py"]
