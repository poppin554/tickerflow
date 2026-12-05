FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt

COPY pyproject.toml .
COPY src/ src/
RUN pip install -e .

COPY scripts/ scripts/

CMD ["python", "scripts/run_pipeline.py"]