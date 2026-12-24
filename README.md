# Personal Document Sorter

![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)
![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)
![Docker Ready](https://img.shields.io/badge/Docker-Ready-2496ED.svg)
![OpenCV](https://img.shields.io/badge/OpenCV-Headless-green.svg)
![VLM Providers](https://img.shields.io/badge/VLM-Ollama%20%7C%20Gemini%20%7C%20OpenAI-purple.svg)

An autonomous microservice for intelligent sorting and renaming of personal documents (scans, PDFs, photos, DOCX) by owner, issue date, and document type. Powered by **OpenCV**, **Tesseract OCR**, and **Vision-Language Models (VLM)** via any OpenAI-compatible API (local Ollama, Google Gemini, OpenRouter, OpenAI, etc.).

---

## ✨ Key Features

1. **Zero-Hardcode Dynamic Owner Discovery:** Automatically scans the target directory for folders matching `Documents_<FirstName>_<LastName>` (or `Документы_<Имя>_<Фамилия>`) and extracts the list of owners dynamically.
2. **Multimodal Analysis (OpenCV + OCR + VLM):** Preprocesses images with OpenCV (grayscale, Otsu thresholding, smart resizing), extracts text via Tesseract OCR / `pypdf` / `python-docx`, and uses a VLM for semantic classification and name declension matching.
3. **Scanned PDF Support:** Automatically detects image-only PDFs, renders the first and last pages via `pdftoppm`, stitches them vertically (`cv2.vconcat`), and inspects them visually.
4. **Date of Birth vs. Issue Date Protection:** Uses Chain-of-Thought extraction (`birth_date` vs. `document_date`) to prevent personal birth dates in document headers from being mistaken for the document's issue date.
5. **Multi-Page Document Grouping:** Automatically detects multi-page batches belonging to the same owner/session and groups them into a single folder with sequential numbering (`_2`, `_3`, etc.).
6. **Multi-Language Output (`DOC_LANG`):** Supports automatic language matching (`auto`) or forced Russian (`ru`) / English (`en`) folder and file naming.

---

## 📁 Directory Structure Convention Example

Prepare your working directory with an inbox folder (`Documents_to_sort`) and empty folders for each person before running the container:

```text
Your_Documents_Folder/                  <-- Mount this folder to /data in Docker
├── Documents_to_sort/                  <-- Inbox: drop  unsorted scans, photos, and PDFs here
├── Documents_William_Afton/            <-- Automatically detected owner folder #1
├── Documents_Rosemary_Walten/          <-- Automatically detected owner folder #2
└── Unrecognized/                       <-- Created automatically for unmatched files
```

*(Note: Cyrillic folder prefixes `Документы_для_сортировки` and `Документы_Имя_Фамилия` are also supported automatically).*

**Output example after sorting:**
```text
Your_Documents_Folder/
└── Documents_William_Afton/
    └── 26.11.2026_William_Afton_Medical 
        Discharge Summary/
        ├── 26.11.2026_William_Afton_Pizzeria_Lease_Agreement 
        |   Discharge Summary.pdf
        |
        ├── 26.11.2026_William_Afton_Pizzeria_Lease_Agreement
        |   Discharge Summary_2.jpg
        |
        └── 26.11.2026_William_Afton_Pizzeria_Lease_Agreement
            Discharge Summary_3.jpg
```

---

## 🚀 Usage Option 1: Docker Desktop GUI (No Terminal Required After Build)

You can build the image once and run it on any folder directly from the **Docker Desktop** interface by selecting folders via File Explorer:

### 1. Build the Image (One-Time Setup)
```bash
docker build -t personal-doc-sorter:latest .
```

### 2. Run on Any Folder via Docker Desktop
1. Open **Docker Desktop** and go to the **Images** tab.
2. Find `personal-doc-sorter:latest` and click **Run** (`▷`).
3. Expand **Optional settings**:
   * **Volumes:**
     * **Host path:** Click `...` and select your working directory (e.g., `D:\MyDocs`).
     * **Container path:** Enter `/data`.
   * **Environment variables** (click `+` to add each variable):
     * `DRY_RUN` = `false` *(Set to `true` to preview the sorting plan without moving files; defaults to `true` if omitted)*.
     * `DOC_LANG` = `auto` *(Language for generated folder/file titles: `auto`, `ru`, or `en`)*.
     * *(Optional — only if overriding default local Ollama)*:
       * `VLM_BASE_URL` = your API endpoint
       * `VLM_API_KEY` = your API key
       * `VLM_MODEL` = your model name
4. Click **Run**. Watch the real-time progress and JSON summary in the **Logs** tab.
5. **Re-running later:** To run again on the same folder with new files, simply go to the **Containers** tab and click **Play (`▷`)** on the existing container.

---

## 💻 Usage Option 2: Docker Compose (CLI)

1. Copy the environment template:
   ```bash
   cp .env.example .env
   ```
2. Edit `.env` to set `HOST_DOCS_DIR`, `DOC_LANG`, and your preferred VLM provider.
3. Run a dry-run preview first (`DRY_RUN=true` by default):
   ```bash
   docker compose up --build
   ```
4. Set `DRY_RUN=false` in `.env` and run `docker compose up` again to physically move and rename the files.

---

## 🧠 Supported VLM Providers

The service uses the standard OpenAI SDK and works seamlessly with both local GPUs and cloud APIs. Configure via `.env` or Docker Desktop environment variables:

### 1. Local Ollama (Default — Optimized for 6–8 GB VRAM)
> **Windows Host Note:** Set the system environment variable `OLLAMA_HOST=0.0.0.0` and restart Ollama so the Docker container can reach it via `host.docker.internal`. When an Ollama URL is detected, the worker automatically passes `keep_alive: 0` to free VRAM immediately after processing.

```env
VLM_BASE_URL="http://host.docker.internal:11434/v1"
VLM_API_KEY="ollama"
VLM_MODEL="qwen2.5vl:7b"
```

### 2. Google Gemini API
```env
VLM_BASE_URL="https://generativelanguage.googleapis.com/v1beta/openai/"
VLM_API_KEY="your_gemini_api_key_here"
VLM_MODEL="gemini-2.5-flash"
```

### 3. OpenRouter (Claude, Qwen-VL, Llama Vision, etc.)
```env
VLM_BASE_URL="https://openrouter.ai/api/v1"
VLM_API_KEY="your_openrouter_api_key_here"
VLM_MODEL="qwen/qwen2.5-vl-72b-instruct"
```

### 4. OpenAI API
```env
VLM_BASE_URL="https://api.openai.com/v1"
VLM_API_KEY="your_openai_api_key_here"
VLM_MODEL="gpt-4o-mini"
```
