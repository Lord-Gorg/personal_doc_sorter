FROM python:3.11-slim

# Install system packages
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    tesseract-ocr \
    tesseract-ocr-rus \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# Install Python packages
RUN pip install --no-cache-dir \
    opencv-python-headless \
    pytesseract \
    pypdf \
    python-docx \
    numpy \
    pillow \
    requests \
    openai

# Set working directory
WORKDIR /app

# Copy worker script
COPY src/worker.py /app/worker.py

# Default command
ENTRYPOINT ["python", "worker.py"]
