FROM python:3.10-slim-bookworm AS wheels
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.10-slim-bookworm
WORKDIR /app
COPY --from=wheels /install /usr/local
COPY . .
EXPOSE 8080
CMD ["python3", "api_server.py"]
