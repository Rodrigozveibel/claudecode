FROM python:3.12-slim
WORKDIR /app
# Fontes dos PDFs (visual law do escritório): Verdana, baixada do pacote oficial "core fonts" da Microsoft e
# conferida pelo hash, e DejaVu Sans como reserva. Se o download falhar, o build segue e os PDFs saem em DejaVu.
RUN apt-get update && apt-get install -y --no-install-recommends cabextract fonts-dejavu-core \
 && ( python -c "import urllib.request as u; u.urlretrieve('https://downloads.sourceforge.net/corefonts/verdan32.exe', '/tmp/verdana.exe')" \
      && echo "c1cb61255e363166794e47664e2f21af8e3a26cb6346eb8d2ae2fa85dd5aad96  /tmp/verdana.exe" | sha256sum -c - \
      && mkdir -p /usr/share/fonts/truetype/msttcorefonts \
      && cabextract -q -L -F '*.ttf' -d /usr/share/fonts/truetype/msttcorefonts /tmp/verdana.exe \
      || echo "AVISO: Verdana indisponivel; PDFs em DejaVu Sans" ) \
 && rm -rf /tmp/verdana.exe /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY knowledge ./knowledge
COPY templates ./templates
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
