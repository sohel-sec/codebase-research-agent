FROM python:3.11-slim

# System dependencies (git needed for GitPython, grep for code search)
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    grep \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Create repo cache directory
RUN mkdir -p /tmp/repo_cache

EXPOSE 8000

CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
