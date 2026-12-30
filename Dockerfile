FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY templates templates
RUN useradd -r app && mkdir /data && chown app /data
USER app
EXPOSE 8000
CMD ["gunicorn","-w","1","--threads","4","-b","0.0.0.0:8000","app:app"]
