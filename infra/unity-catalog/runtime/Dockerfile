# DataLab UC runtime / tools image (ANALYTICS-005). Linux, so DuckDB's own extensions load natively.
# Extensions are installed at build time; the running container never downloads code.
FROM python:3.13-slim
RUN pip install --no-cache-dir duckdb==2.0.1 deltalake==1.7.0 pyarrow==22.0.0 httpx==0.28.1 pydantic==2.12.5 \
        cryptography==46.0.3 \
 && useradd --uid 10001 --create-home runtime \
 && mkdir -p /run/token && chown 10001 /run/token \
 && su runtime -c "python -c \"import duckdb; c=duckdb.connect(); [c.execute(f'INSTALL {e}') for e in ('httpfs','delta','unity_catalog')]\""
USER 10001
WORKDIR /home/runtime
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
