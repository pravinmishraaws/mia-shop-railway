FROM python:3.12-slim
WORKDIR /shop
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY day-14 day-14
COPY data seed
ENV PYTHONUNBUFFERED=1
CMD cp -rn seed/. data/; exec uvicorn --app-dir day-14 \
    api:app --host 0.0.0.0 --port ${PORT:-8000}
