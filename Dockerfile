FROM mcr.microsoft.com/playwright/python:v1.54.0-noble

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN chmod +x deploy/entrypoint.sh deploy/backup.sh deploy/restore.sh
ENTRYPOINT ["/app/deploy/entrypoint.sh"]
CMD ["gunicorn", "panvault.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "90"]
