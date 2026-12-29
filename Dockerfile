FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt requirements-extra.txt ./
RUN pip install --no-cache-dir -r requirements-extra.txt && useradd -m learner && mkdir /app/data && chown learner /app/data
COPY app.py engine.py index.html ./
COPY aiops ./aiops
COPY knowledge ./knowledge
USER learner
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD ["python","-c","import urllib.request as u; u.urlopen('http://127.0.0.1:8000/readyz',timeout=2)"]
CMD ["python","-m","uvicorn","app:app","--host","0.0.0.0","--port","8000"]
