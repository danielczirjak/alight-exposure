FROM python:3.12-slim

# Standard library only: nothing is installed or fetched at run time.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EXPOSURE_DATA=/var/lib/exposure/state.db \
    PORT=8080

WORKDIR /app
COPY exposure /app/exposure
RUN mkdir -p /var/lib/exposure && python -m compileall -q /app/exposure

EXPOSE 8080
CMD ["python", "-m", "exposure"]
