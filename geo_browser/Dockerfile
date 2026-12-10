FROM python:3.12-slim-bookworm
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 --no-create-home geo
COPY app.py .
EXPOSE 8097
CMD ["python", "-u", "/app/app.py"]
