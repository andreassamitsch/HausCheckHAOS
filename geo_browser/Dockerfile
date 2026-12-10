FROM python:3.12-slim-bookworm
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends chromium chromium-sandbox xvfb xauth fonts-liberation ca-certificates && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 --no-create-home geo
COPY app.py maps_browser.py .
ENV HOME=/tmp
EXPOSE 8097
CMD ["python", "-u", "/app/app.py"]
