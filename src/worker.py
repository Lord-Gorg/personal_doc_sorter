import os
import re
import json
import shutil
import sys
import base64
import glob
import subprocess
import tempfile
from datetime import datetime
import cv2
import numpy as np
import pytesseract
from pypdf import PdfReader
from docx import Document
from PIL import Image, ExifTags
import openai

TOOL_SPEC = {
    "name": "personal_doc_sorter",
    "description": "Сортирует документы по владельцам, датам и типам с использованием OCR и VLM.",
    "parameters": {
        "type": "object",
        "properties": {
            "base_dir": {
                "type": "string",
                "description": "Путь к основной рабочей директории."
            },
            "inbox_folder_name": {
                "type": "string",
                "description": "Имя папки с неразобранными файлами (по умолчанию 'Documents_to_sort').",
                "default": "Documents_to_sort"
            },
            "dry_run": {
                "type": "boolean",
                "description": "Если True, только возвращает план переноса без перемещения файлов.",
                "default": True
            }
        },
        "required": ["base_dir"]
    }
}

IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.tiff', '.tif', '.bmp', '.webp'}
GENERIC_UNKNOWN_TYPES = {
    "", "unknown", "none", "null", "неизвестно", "неизвестный",
    "нераспознанный", "нераспознано", "n/a", "нет"
}

def preprocess_image(image_path):
    img = cv2.imread(image_path)
    if img is None:
        return None
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    contrast = clahe.apply(gray)
    _, thresh = cv2.threshold(contrast, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return thresh

def encode_image(image_path, max_size=1024, jpeg_quality=85):
    img = cv2.imread(image_path)
    if img is None:
        with open(image_path, "rb") as image_file:
            return base64.b64encode(image_file.read()).decode('utf-8')
    h, w = img.shape[:2]
    max_dim = max(h, w)
    if max_dim > max_size:
        scale = float(max_size) / max_dim
        new_w = max(1, int(w * scale))
        new_h = max(1, int(h * scale))
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)
    success, encoded_img = cv2.imencode('.jpg', img, [int(cv2.IMWRITE_JPEG_QUALITY), jpeg_quality])
    if success:
        return base64.b64encode(encoded_img.tobytes()).decode('utf-8')
    with open(image_path, "rb") as image_file:
        return base64.b64encode(image_file.read()).decode('utf-8')

def render_pdf_pages_vconcat(pdf_path, tmp_dir, max_width=1024):
    reader = PdfReader(pdf_path)
    total_pages = len(reader.pages)
    if total_pages == 0:
        raise RuntimeError(f"Empty PDF: {pdf_path}")
        
    pages_to_render = [1]
    if total_pages > 1:
        pages_to_render.append(total_pages)
        
    rendered_images = []
    for p_num in pages_to_render:
        output_prefix = os.path.join(tmp_dir, f"page_{p_num}")
        cmd = ["pdftoppm", "-png", "-f", str(p_num), "-l", str(p_num), "-r", "150", pdf_path, output_prefix]
        subprocess.run(cmd, capture_output=True, text=True, check=True)
        matches = sorted(glob.glob(f"{output_prefix}*.png"))
        if matches:
            img = cv2.imread(matches[0])
            if img is not None:
                rendered_images.append(img)
                
    if not rendered_images:
        raise RuntimeError(f"Failed to render pages for PDF {pdf_path}")
        
    processed_imgs = []
    for img in rendered_images:
        h, w = img.shape[:2]
        if w != max_width:
            new_h = int(h * (max_width / float(w)))
            img = cv2.resize(img, (max_width, new_h), interpolation=cv2.INTER_AREA)
        processed_imgs.append(img)
        
    if len(processed_imgs) == 1:
        combined = processed_imgs[0]
    else:
        combined = cv2.vconcat(processed_imgs)
        
    combined_path = os.path.join(tmp_dir, "combined.jpg")
    cv2.imwrite(combined_path, combined, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    with open(combined_path, "rb") as f:
        return base64.b64encode(f.read()).decode('utf-8')

def extract_document_data(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    text = ""
    image_b64 = None
    is_scan = False
    extract_error = None

    if ext in IMAGE_EXTS:
        is_scan = True
        try:
            processed_img = preprocess_image(file_path)
            if processed_img is not None:
                text = pytesseract.image_to_string(processed_img, lang='rus+eng')
        except Exception as e:
            extract_error = f"OCR error: {e}"
        try:
            image_b64 = encode_image(file_path)
        except Exception as e:
            extract_error = f"{extract_error}; Encode error: {e}" if extract_error else f"Encode error: {e}"

    elif ext == '.pdf':
        try:
            reader = PdfReader(file_path)
            for page in reader.pages[:2]:
                text += (page.extract_text() or "") + "\n"
                if len(text) >= 3000:
                    break
        except Exception as e:
            extract_error = f"PDF text extract error: {e}"

        text_stripped = text.strip()
        if len(text_stripped) < 30:
            is_scan = True

        try:
            with tempfile.TemporaryDirectory() as tmp_dir:
                image_b64 = render_pdf_pages_vconcat(file_path, tmp_dir)
                if len(text_stripped) < 30:
                    try:
                        png_first = sorted(glob.glob(os.path.join(tmp_dir, "page_1*.png")))
                        if png_first:
                            processed_img = preprocess_image(png_first[0])
                            if processed_img is not None:
                                ocr_text = pytesseract.image_to_string(processed_img, lang='rus+eng').strip()
                                if len(ocr_text) > len(text_stripped):
                                    text = ocr_text
                    except Exception as ocr_e:
                        extract_error = f"{extract_error}; Scan OCR error: {ocr_e}" if extract_error else f"Scan OCR error: {ocr_e}"
        except Exception as e:
            extract_error = f"{extract_error}; PDF render error: {e}" if extract_error else f"PDF render error: {e}"

    elif ext == '.docx':
        try:
            doc = Document(file_path)
            for para in doc.paragraphs:
                text += para.text + "\n"
                if len(text) >= 3000:
                    break
        except Exception as e:
            extract_error = f"Error reading DOCX: {e}"

    return text.strip()[:3000], image_b64, is_scan, extract_error

def get_file_timestamp(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    if ext in IMAGE_EXTS:
        try:
            with Image.open(file_path) as img:
                exif_data = img._getexif()
                if exif_data:
                    for tag_id, val in exif_data.items():
                        tag = ExifTags.TAGS.get(tag_id, tag_id)
                        if tag in ['DateTimeOriginal', 'DateTime']:
                            dt = datetime.strptime(str(val), '%Y:%m:%d %H:%M:%S')
                            return dt.timestamp(), dt.strftime('%d.%m.%Y')
        except Exception:
            pass
    mtime = os.path.getmtime(file_path)
    return mtime, datetime.fromtimestamp(mtime).strftime('%d.%m.%Y')

def format_time_diff(prev_mtime, curr_mtime):
    diff_sec = max(0, int(round(curr_mtime - prev_mtime)))
    if diff_sec < 60:
        return f"{diff_sec} сек"
    minutes, seconds = divmod(diff_sec, 60)
    if minutes < 60:
        return f"{minutes} мин {seconds} сек" if seconds else f"{minutes} мин"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} ч {minutes} мин" if minutes else f"{hours} ч"
    days, hours = divmod(hours, 24)
    return f"{days} дн. {hours} ч" if hours else f"{days} дн."

def clean_filename(filename):
    cleaned = re.sub(r'[\\/:*?"<>|]', '_', str(filename)).strip()
    return cleaned.strip('.') or "Документ"

def normalize_doc_type(doc_type, is_scan=False):
    value = str(doc_type or "").strip()
    if value.lower() in GENERIC_UNKNOWN_TYPES:
        return "Scan document" if is_scan else "Document"
    return value

def match_owner(model_owner, owners_list):
    if not model_owner:
        return "Unknown"
    mo_clean = str(model_owner).strip()
    if mo_clean in owners_list:
        return mo_clean
    
    for owner in owners_list:
        if owner.lower() == mo_clean.lower():
            return owner
            
    mo_words = set(re.findall(r'\w+', mo_clean.lower()))
    best_match = "Unknown"
    max_overlap = 0
    for owner in owners_list:
        owner_words = set(re.findall(r'\w+', owner.lower()))
        if owner_words.issubset(mo_words):
            return owner
        overlap = len(owner_words.intersection(mo_words))
        if overlap > max_overlap:
            max_overlap = overlap
            best_match = owner
            
    if max_overlap >= 2:
        return best_match
    return "Unknown"

def call_vlm(files_data, owners_list):
    vlm_base_url = os.environ.get("VLM_BASE_URL", "http://host.docker.internal:11434/v1")
    vlm_api_key = os.environ.get("VLM_API_KEY", "ollama")
    vlm_model = os.environ.get("VLM_MODEL", "qwen2.5vl:7b")
    doc_lang = os.environ.get("DOC_LANG", "auto").strip().lower()

    if doc_lang == "ru":
        lang_instruction = "Always write `type` (document type) strictly in Russian (e.g., 'Выписной эпикриз', 'Договор купли-продажи'), even if the document or prompt is in English."
    elif doc_lang == "en":
        lang_instruction = "Always write `type` (document type) strictly in English (e.g., 'Discharge summary', 'Purchase agreement'), even if the document is in Russian."
    else:
        lang_instruction = "Write `type` (document type) in the exact same language as the document text itself."

    client = openai.OpenAI(base_url=vlm_base_url, api_key=vlm_api_key)

    results = []
    prev_context = None

    for f in files_data:
        context_block = ""
        if prev_context is not None:
            time_diff = format_time_diff(prev_context["mtime"], f["mtime"])
            context_block = f"""
PREVIOUS FILE CONTEXT (shot/modified earlier by {time_diff}):
- File: "{prev_context['file_id']}"
- Owner: "{prev_context['owner']}"
- Date: "{prev_context['date']}"
- Document Type: "{prev_context['type']}"

MULTI-PAGE DOCUMENT MERGING RULE:
If the current image/document is a continuation of the previous document (e.g., page 2 or later without header, without full name or date, continuation of text/tables/recommendations/signatures), return EXACTLY THE SAME "owner", "date", and "type" as the previous file so they go into the same folder!
If it is a separate independent document, determine its own "owner", "date", and "type".
"""

        scan_hint = "Note: this image contains the 1st and last pages of the document (vertically concatenated).\n" if f.get("is_scan") else ""

        prompt = f"""You are given a list of document owners: {', '.join(owners_list)}.
{scan_hint}For the provided document (text and/or image), determine these fields in JSON format:
1. "owner": Who owns this document from the list. RETURN STRICTLY ONE OF THE STRINGS FROM THE OWNERS LIST ({', '.join(owners_list)}), without patronymic or word permutation! If the owner is clearly undetermined and this is not a continuation, return "Unknown".
2. "birth_date": Patient/owner birth date if present on the sheet (e.g. "14.08.2008"). Otherwise null or empty string.
3. "document_date": Issue, drafting, examination, or signing date of the document in DD.MM.YYYY format.
   - CRITICAL: STRICTLY PROHIBITED to use the patient's birth date as the document date! "document_date" MUST NOT match "birth_date".
   - Look for the document date at the top below title, near document number, or at the bottom near stamp/signature.
   - If no document date is present and this is not a continuation, return null or empty string.
4. "type": Specific title or exact document type (2-4 words).
   - FORBIDDEN to return "Unknown", empty string, or generic words like "Document", "Medical document", "Certificate", "Paper".
   - Good examples: "Therapist conclusion", "Blood test", "Discharge summary", "Doctor recommendations", "Sales contract", "Utility bill", "Passport", "SNILS", "Ultrasound scan".
   - If exact title is unclear, give a concise specific description of the essence (at least "Scan document").
   - LANGUAGE RULE: {lang_instruction}
{context_block}
Return response STRICTLY in JSON object format (no markdown, no explanations):
{{"file_id": "{f['file_id']}", "owner": "...", "birth_date": "...", "document_date": "...", "type": "Specific document type"}}
"""

        clean_file_data = {
            "file_id": f["file_id"],
            "text_preview": (f.get("text_preview") or "")[:3000],
            "file_date": f["file_date"],
            "is_scan": bool(f.get("is_scan"))
        }

        user_content = [
            {"type": "text", "text": prompt + "\n\nDocument data:\n" + json.dumps(clean_file_data, ensure_ascii=False, indent=2)}
        ]

        if f.get("image_b64"):
            user_content.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{f['image_b64']}"
                }
            })

        create_kwargs = {
            "model": vlm_model,
            "messages": [
                {"role": "system", "content": "You are a professional document classifier. Respond only with valid JSON."},
                {"role": "user", "content": user_content}
            ]
        }

        if "11434" in vlm_base_url.lower() or "ollama" in vlm_base_url.lower():
            create_kwargs["extra_body"] = {"keep_alive": 0, "options": {"num_ctx": 6144}}

        try:
            response = client.chat.completions.create(**create_kwargs)
            content = response.choices[0].message.content
            json_obj_match = re.search(r'\{.*\}', content, re.DOTALL)
            json_arr_match = re.search(r'\[.*\]', content, re.DOTALL)
            parsed = None
            if json_arr_match and (not json_obj_match or json_arr_match.start() < json_obj_match.start()):
                arr = json.loads(json_arr_match.group())
                if isinstance(arr, list) and arr:
                    parsed = arr[0]
            elif json_obj_match:
                parsed = json.loads(json_obj_match.group())
            else:
                parsed = json.loads(content)

            if isinstance(parsed, dict):
                parsed["file_id"] = f["file_id"]
                parsed["type"] = normalize_doc_type(parsed.get("type"), is_scan=bool(f.get("is_scan")))
                
                birth_date = str(parsed.get("birth_date", "")).strip()
                doc_date = str(parsed.get("document_date", "")).strip()
                
                if not doc_date or doc_date.lower() in GENERIC_UNKNOWN_TYPES or doc_date == birth_date:
                    doc_date = f["file_date"]
                parsed["date"] = doc_date

                if not parsed.get("owner"):
                    parsed["owner"] = "Unknown"
                if f.get("extract_error"):
                    parsed["warning"] = f["extract_error"]
                results.append(parsed)
                prev_context = {
                    "file_id": f["file_id"],
                    "owner": parsed["owner"],
                    "date": parsed["date"],
                    "type": parsed["type"],
                    "mtime": f["mtime"]
                }
            else:
                results.append({
                    "file_id": f["file_id"],
                    "owner": "Unknown",
                    "date": f["file_date"],
                    "type": normalize_doc_type("", is_scan=bool(f.get("is_scan"))),
                    "error": f"Unexpected VLM response format: {content}"
                })
        except Exception as e:
            err_msg = str(e)
            if hasattr(e, 'response') and e.response is not None:
                try:
                    err_msg += f" - Response: {e.response.text}"
                except Exception:
                    pass
            results.append({
                "file_id": f["file_id"],
                "owner": "Unknown",
                "date": f["file_date"],
                "type": normalize_doc_type("", is_scan=bool(f.get("is_scan"))),
                "error": err_msg
            })

    return results

def execute(base_dir, inbox_folder_name="Documents_to_sort", dry_run=True):
    if not os.path.exists(base_dir):
        return {"error": f"Base directory {base_dir} not found inside container"}

    inbox_path = os.path.join(base_dir, inbox_folder_name)
    if not os.path.exists(inbox_path):
        alt_inbox = "Документы_для_сортировки"
        alt_inbox_path = os.path.join(base_dir, alt_inbox)
        if os.path.exists(alt_inbox_path):
            inbox_folder_name = alt_inbox
            inbox_path = alt_inbox_path
        else:
            return {"error": f"Inbox folder {inbox_folder_name} (or fallback 'Документы_для_сортировки') not found in {base_dir}"}

    owners = {}
    for item in os.listdir(base_dir):
        item_path = os.path.join(base_dir, item)
        if os.path.isdir(item_path):
            if (item.startswith("Documents_") or item.startswith("Документы_")) and item != inbox_folder_name and item != "Unrecognized" and item != "Нераспознанные":
                if item.startswith("Documents_"):
                    name = item.replace("Documents_", "").replace("_", " ").strip()
                else:
                    name = item.replace("Документы_", "").replace("_", " ").strip()
                owners[name] = item_path

    owners_list = list(owners.keys())

    unrecognized_folder = "Unrecognized"
    unrecognized_path = os.path.join(base_dir, unrecognized_folder)
    if not os.path.exists(unrecognized_path):
        if os.path.exists(os.path.join(base_dir, "Нераспознанные")):
            unrecognized_folder = "Нераспознанные"
            unrecognized_path = os.path.join(base_dir, "Нераспознанные")

    filenames = [
        fn for fn in os.listdir(inbox_path)
        if os.path.isfile(os.path.join(inbox_path, fn))
    ]

    file_metas = []
    for fn in filenames:
        f_path = os.path.join(inbox_path, fn)
        ts, f_date = get_file_timestamp(f_path)
        file_metas.append((ts, fn, f_path, f_date))

    file_metas.sort(key=lambda x: (x[0], x[1].lower()))

    files_to_process = []
    files_data_for_vlm = []

    for ts, filename, file_path, file_date in file_metas:
        text, image_b64, is_scan, extract_error = extract_document_data(file_path)

        files_to_process.append({
            "path": file_path,
            "filename": filename,
            "default_date": file_date,
            "is_scan": is_scan,
            "mtime": ts
        })

        files_data_for_vlm.append({
            "file_id": filename,
            "text_preview": text[:3000],
            "file_date": file_date,
            "mtime": ts,
            "image_b64": image_b64,
            "is_scan": is_scan,
            "extract_error": extract_error
        })

    if not files_to_process:
        return {"message": "No files found in inbox", "owners_detected": owners_list}

    classifications = call_vlm(files_data_for_vlm, owners_list)
    class_map = {c.get('file_id'): c for c in classifications if isinstance(c, dict)}

    # Session Grouping Post-Processing (consecutive image files of same owner inherit batch header date & doc_type)
    batch_owner = None
    batch_date = None
    batch_type = None

    for file_info in files_to_process:
        fname = file_info['filename']
        cls = class_map.get(fname, {})
        raw_owner = cls.get('owner', 'Unknown')
        owner_name = match_owner(raw_owner, owners_list)
        doc_date = cls.get('date', file_info['default_date'])
        doc_type = normalize_doc_type(cls.get('type', ''), is_scan=file_info['is_scan'])
        ext = os.path.splitext(fname)[1].lower()
        is_image_file = ext in {'.jpg', '.jpeg', '.png'}

        if owner_name != "Unknown" and owner_name in owners:
            if batch_owner == owner_name and is_image_file:
                cls['date'] = batch_date
                cls['type'] = batch_type
            else:
                batch_owner = owner_name
                batch_date = doc_date
                batch_type = doc_type
        else:
            batch_owner = None
            batch_date = None
            batch_type = None

    plan = []
    results = []

    for file_info in files_to_process:
        fname = file_info['filename']
        cls = class_map.get(fname, {})

        raw_owner = cls.get('owner', 'Unknown')
        owner_name = match_owner(raw_owner, owners_list)
        doc_date = cls.get('date', file_info['default_date'])
        doc_type = normalize_doc_type(cls.get('type', ''), is_scan=file_info['is_scan'])
        err = cls.get('error')
        warning = cls.get('warning')

        safe_type = clean_filename(doc_type)
        safe_date = clean_filename(doc_date)
        display_owner = owner_name if owner_name in owners else unrecognized_folder
        safe_owner = clean_filename(display_owner)

        folder_name = f"{safe_date}_{safe_owner}_{safe_type}"

        if owner_name in owners:
            target_base = owners[owner_name]
        else:
            target_base = unrecognized_path

        target_dir = os.path.join(target_base, folder_name)

        ext = os.path.splitext(fname)[1]
        base_filename = f"{safe_date}_{safe_owner}_{safe_type}"
        target_filename = f"{base_filename}{ext}"
        target_path = os.path.join(target_dir, target_filename)

        counter = 2
        while os.path.exists(target_path) or any(p.get("target_filename") == target_filename for p in plan if p.get("target_dir") == target_dir):
            target_filename = f"{base_filename}_{counter}{ext}"
            target_path = os.path.join(target_dir, target_filename)
            counter += 1

        plan_item = {
            "file": fname,
            "detected_owner": owner_name,
            "detected_date": doc_date,
            "detected_type": doc_type,
            "target_path": os.path.relpath(target_path, base_dir),
            "target_dir": target_dir,
            "target_filename": target_filename
        }
        if file_info["is_scan"]:
            plan_item["is_scan"] = True
        if err:
            plan_item["error"] = err
        if warning:
            plan_item["warning"] = warning
        plan.append(plan_item)

        if not dry_run:
            try:
                os.makedirs(target_dir, exist_ok=True)
                shutil.move(file_info['path'], target_path)
                results.append(f"Successfully moved {fname}")
            except Exception as e:
                results.append(f"Failed to move {fname}: {e}")

    return {
        "dry_run": dry_run,
        "owners_detected": owners_list,
        "plan": plan,
        "results": results if not dry_run else "Dry run mode: no files were moved"
    }

if __name__ == "__main__":
    if len(sys.argv) > 1:
        try:
            args = json.loads(sys.argv[1])
            if isinstance(args.get('dry_run'), str):
                args['dry_run'] = args['dry_run'].lower() == 'true'

            output = execute(**args)
            print(json.dumps(output, indent=2, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"error": str(e)}, indent=2, ensure_ascii=False))
    else:
        base_dir = os.environ.get("BASE_DIR", "/data")
        inbox_folder_name = os.environ.get("INBOX_FOLDER_NAME", "Documents_to_sort")
        dry_run_env = os.environ.get("DRY_RUN", "true").lower() == 'true'
        output = execute(base_dir=base_dir, inbox_folder_name=inbox_folder_name, dry_run=dry_run_env)
        print(json.dumps(output, indent=2, ensure_ascii=False))
