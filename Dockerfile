# Program analizy: PyTorch + CUDA, cellpose z modelem cpsam, panel i kalibracja kamery.
# cu128: wymagane przez karty RTX 50xx (sm_120), starsze też działają.
# Ciężkie warstwy są przed kodem, więc aktualizacja kodu trwa chwilę.
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 ANALIZA_DANE=/dane
WORKDIR /app
RUN useradd --create-home --uid 1000 analiza && mkdir /dane && chown analiza /dane
RUN pip install --no-cache-dir torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu128
COPY program/requirements.txt program/requirements-gpu.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-gpu.txt
USER analiza
# Model pobiera się teraz, żeby serwer później nie potrzebował internetu.
RUN python -c "from cellpose import models; models.CellposeModel(gpu=False)" && test -s /home/analiza/.cellpose/models/cpsam
COPY program/kalibracja /kalibracja
COPY program/baza ./baza
COPY program/analiza ./analiza
VOLUME /dane
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --retries=5 CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=4)"
CMD ["python", "-m", "uvicorn", "analiza.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
