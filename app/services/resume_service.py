import re
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
import httpx


MAX_RESUME_BYTES = 10 * 1024 * 1024  # 10 MB


def normalize_resume_url(url: str) -> str:
    raw = url.strip()
    if not raw:
        return ""

    parsed = urlparse(raw)
    host = parsed.netloc.lower()

    # Google Drive folder URLs cannot be downloaded directly as a single PDF
    if "drive.google.com" in host and "/drive/folders/" in parsed.path:
        raise ValueError(
            "This is a Google Drive folder link. Please paste the link to the PDF file itself (https://drive.google.com/file/d/<FILE_ID>/view)."
        )

    # Google Drive share URL -> direct download URL
    if "drive.google.com" in host:
        match = re.search(r"/file/d/([a-zA-Z0-9_-]+)", parsed.path)
        if match:
            file_id = match.group(1)
            return f"https://drive.google.com/uc?export=download&id={file_id}"
        qs = parse_qs(parsed.query)
        if "id" in qs and qs["id"]:
            return f"https://drive.google.com/uc?export=download&id={qs['id'][0]}"

    # Dropbox share URL -> direct download (?dl=1)
    if "dropbox.com" in host:
        qs = parse_qs(parsed.query)
        qs["dl"] = ["1"]
        new_query = urlencode(qs, doseq=True)
        return urlunparse(parsed._replace(query=new_query))

    return raw


def _extract_filename(resp: httpx.Response, url: str) -> str:
    cd = resp.headers.get("content-disposition", "")
    match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd, flags=re.IGNORECASE)
    if match:
        name = match.group(1).strip()
        if name:
            return name if name.lower().endswith(".pdf") else f"{name}.pdf"

    path_part = urlparse(url).path.rsplit("/", 1)[-1].strip()
    if path_part and "." in path_part and path_part.lower().endswith(".pdf"):
        return path_part
    return "resume.pdf"


def fetch_resume_from_url(url: str) -> tuple[bytes, str]:
    """
    Download resume PDF from the configured URL.
    Returns (pdf_bytes, filename) or raises ValueError with a descriptive message.
    """
    normalized = normalize_resume_url(url)
    if not normalized.startswith(("http://", "https://")):
        raise ValueError("Resume link must start with http:// or https://")

    try:
        resp = httpx.get(normalized, follow_redirects=True, timeout=20.0)
    except Exception as exc:
        raise ValueError(f"Failed to download resume from link: {exc}") from exc

    if resp.status_code >= 400:
        raise ValueError(f"Resume link returned HTTP {resp.status_code}")

    content = resp.content
    if not content:
        raise ValueError("Resume link returned an empty file")
    if len(content) > MAX_RESUME_BYTES:
        raise ValueError("Downloaded resume exceeds 10 MB limit")

    content_type = resp.headers.get("content-type", "").lower()
    is_pdf = content[:5] == b"%PDF-" or "application/pdf" in content_type
    if not is_pdf:
        raise ValueError(
            "Resume link did not return a PDF file (if using Google Drive, ensure sharing is set to 'Anyone with the link')"
        )

    filename = _extract_filename(resp, str(resp.url))
    return content, filename
