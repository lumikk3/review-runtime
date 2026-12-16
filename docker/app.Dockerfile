FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY pyproject.toml README.md LICENSE ./
COPY review_runtime ./review_runtime
RUN python -m pip install --no-cache-dir .

EXPOSE 8765 8000

CMD ["python", "-m", "review_runtime.dashboard", "serve", \
     "--root", "/workspace", "--port", "8765", "--host", "0.0.0.0", "--no-open"]