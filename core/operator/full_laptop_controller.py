"""
MILO Stage 7 — Full Laptop Controller (Open-Source Powered).

Reuses installed zero-cost libraries (`pillow`, `pypdf`, `reportlab`, stdlib)
to give MILO real laptop-wide capabilities:
- Live screen capture (`take_screenshot`)
- System telemetry (`get_laptop_telemetry`: disk, RAM, OS, CPU cores)
- Cross-folder file discovery (`find_files` across workspace/Desktop/Documents/Downloads)
- PDF text extraction (`extract_pdf_text`)
- Branded PDF deliverable generation (`create_pdf_report`)
"""

from __future__ import annotations

import ctypes
import ipaddress
import os
import platform
import shutil
import socket
import subprocess
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from ..paths import assert_dev_path_contained, is_production_root

PROTECTED_PROCESS_NAMES = frozenset({
    "system", "idle", "csrss", "lsass", "wininit", "services", "smss", "svchost", "dwm", "explorer", "winlogon"
})


class FullLaptopController:
    """Executes practical laptop-wide file, screen, PDF, and telemetry tasks."""

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        if is_production_root(self.ws):
            raise PermissionError(f"Refusing FullLaptopController inside READ-ONLY production '{self.ws}'.")
        self.screens_dir = assert_dev_path_contained(self.ws / "data" / "deliverables" / "screenshots", self.ws)
        self.reports_dir = assert_dev_path_contained(self.ws / "data" / "deliverables" / "reports", self.ws)
        self.screens_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    def take_screenshot(self, filename: Optional[str] = None) -> Dict[str, Any]:
        from PIL import ImageGrab

        name = filename or f"screen_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.png"
        if not name.lower().endswith(".png"):
            name = f"{name}.png"
        out_path = assert_dev_path_contained(self.screens_dir / Path(name).name, self.ws)
        img = ImageGrab.grab()
        img.save(out_path, format="PNG")
        return {
            "status": "CAPTURED",
            "path": str(out_path),
            "width": img.width,
            "height": img.height,
        }

    def get_laptop_telemetry(self) -> Dict[str, Any]:
        du = shutil.disk_usage(str(self.ws))
        free_gb = round(du.free / (1024 ** 3), 2)
        total_gb = round(du.total / (1024 ** 3), 2)

        ram_total_gb = None
        ram_free_gb = None
        if os.name == "nt":
            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                ram_total_gb = round(stat.ullTotalPhys / (1024 ** 3), 2)
                ram_free_gb = round(stat.ullAvailPhys / (1024 ** 3), 2)

        return {
            "os": f"{platform.system()} {platform.release()}",
            "cpu_count": os.cpu_count() or 1,
            "ram_total_gb": ram_total_gb,
            "ram_free_gb": ram_free_gb,
            "disk_free_gb": free_gb,
            "disk_total_gb": total_gb,
        }

    def find_files(
        self,
        query: str,
        *,
        search_roots: Optional[List[Path]] = None,
        max_results: int = 15,
    ) -> Dict[str, Any]:
        needle = str(query or "").strip().lower()
        if not needle:
            raise ValueError("Search query cannot be empty.")

        if search_roots is None:
            home = Path.home()
            candidates = [self.ws, home / "Desktop", home / "Documents", home / "Downloads"]
        else:
            candidates = [Path(r) for r in search_roots]

        matches: List[str] = []
        skip_dirs = {".git", "__pycache__", "node_modules", ".pytest_cache", ".venv", "venv"}
        started = time.monotonic()
        dirs_scanned = 0
        for root in candidates:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirs_scanned += 1
                if dirs_scanned > 1500 or (time.monotonic() - started) > 4.0:
                    return {"query": query, "count": len(matches), "matches": matches, "truncated": True}
                dirnames[:] = [d for d in dirnames if d not in skip_dirs]
                for fn in filenames:
                    if needle in fn.lower():
                        matches.append(str(Path(dirpath) / fn))
                        if len(matches) >= max_results:
                            return {"query": query, "count": len(matches), "matches": matches}
        return {"query": query, "count": len(matches), "matches": matches}

    def extract_pdf_text(self, pdf_path: Path, *, max_pages: int = 10) -> Dict[str, Any]:
        from pypdf import PdfReader

        p = Path(pdf_path).resolve()
        if not p.exists():
            raise FileNotFoundError(f"PDF not found: {p}")
        reader = PdfReader(str(p))
        pages = []
        for idx, page in enumerate(reader.pages[:max_pages], start=1):
            pages.append(f"[Page {idx}]\n{(page.extract_text() or '').strip()}")
        return {
            "path": str(p),
            "total_pages": len(reader.pages),
            "extracted_pages": len(pages),
            "text": "\n\n".join(pages),
        }

    def create_pdf_report(
        self,
        *,
        title: str,
        body: str,
        filename: Optional[str] = None,
    ) -> Dict[str, Any]:
        from reportlab.lib.pagesizes import LETTER
        from reportlab.pdfgen import canvas

        fname = filename or f"report_{uuid.uuid4().hex[:8]}.pdf"
        if not fname.lower().endswith(".pdf"):
            fname = f"{fname}.pdf"
        out_path = assert_dev_path_contained(self.reports_dir / Path(fname).name, self.ws)

        c = canvas.Canvas(str(out_path), pagesize=LETTER)
        width, height = LETTER
        y = height - 60
        c.setFont("Helvetica-Bold", 15)
        c.drawString(54, y, str(title or "MILO Report")[:90])
        y -= 28
        c.setFont("Helvetica", 10.5)
        for raw_line in str(body or "").splitlines():
            line = raw_line.strip()
            if not line:
                y -= 10
                continue
            while line:
                chunk, line = line[:92], line[92:]
                if y < 54:
                    c.showPage()
                    y = height - 54
                    c.setFont("Helvetica", 10.5)
                c.drawString(54, y, chunk)
                y -= 15
        c.save()
        return {"status": "CREATED", "path": str(out_path), "title": title}

    def read_any_document(self, file_path: Path, *, max_chars: int = 8000) -> Dict[str, Any]:
        p = Path(file_path).resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Document not found: {p}")
        ext = p.suffix.lower()
        if ext == ".pdf":
            res = self.extract_pdf_text(p)
            return {"path": str(p), "format": "pdf", "text": res["text"][:max_chars]}
        if ext == ".docx":
            with zipfile.ZipFile(p, "r") as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            paras = ["".join(t.text or "" for t in el.iter() if t.tag.endswith("}t")) for el in root.iter() if el.tag.endswith("}p")]
            text = "\n".join(line for line in paras if line.strip())
            return {"path": str(p), "format": "docx", "text": text[:max_chars]}
        text = p.read_text(encoding="utf-8", errors="ignore")
        return {"path": str(p), "format": ext.lstrip(".") or "text", "text": text[:max_chars]}

    def analyze_csv_and_chart(self, csv_path: Path, *, chart_title: Optional[str] = None) -> Dict[str, Any]:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import pandas as pd

        p = Path(csv_path).resolve()
        if not p.is_file():
            raise FileNotFoundError(f"CSV file not found: {p}")
        df = pd.read_csv(p)
        num_cols = list(df.select_dtypes(include="number").columns)
        charts_dir = assert_dev_path_contained(self.ws / "data" / "deliverables" / "charts", self.ws)
        charts_dir.mkdir(parents=True, exist_ok=True)
        chart_path = assert_dev_path_contained(charts_dir / f"chart_{uuid.uuid4().hex[:8]}.png", self.ws)

        fig, ax = plt.subplots(figsize=(8, 4.5), dpi=130)
        if num_cols:
            df[num_cols[:3]].head(25).plot(ax=ax)
        else:
            df.iloc[:, 0].astype(str).value_counts().head(10).plot(kind="bar", ax=ax)
        ax.set_title(chart_title or p.stem)
        ax.grid(True, alpha=0.25)
        fig.tight_layout()
        fig.savefig(chart_path)
        plt.close(fig)

        return {
            "path": str(p),
            "rows": int(len(df)),
            "columns": list(df.columns),
            "numeric_columns": num_cols,
            "chart_path": str(chart_path),
        }

    def zip_path(self, source_path: Path, *, archive_name: Optional[str] = None) -> Dict[str, Any]:
        src = Path(source_path).resolve()
        if not src.exists():
            raise FileNotFoundError(f"Source not found: {src}")
        archives_dir = assert_dev_path_contained(self.ws / "data" / "deliverables" / "archives", self.ws)
        archives_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(archive_name or src.stem).stem
        out_base = assert_dev_path_contained(archives_dir / stem, self.ws)
        if src.is_dir():
            zip_file = shutil.make_archive(str(out_base), "zip", root_dir=str(src))
        else:
            zip_file = str(out_base) + ".zip"
            with zipfile.ZipFile(zip_file, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(src, arcname=src.name)
        return {"status": "ZIPPED", "archive_path": zip_file}

    def unzip_archive(self, archive_path: Path, *, dest_dir: Optional[Path] = None) -> Dict[str, Any]:
        zp = Path(archive_path).resolve()
        if not zp.is_file():
            raise FileNotFoundError(f"Archive not found: {zp}")
        target = assert_dev_path_contained(dest_dir or (self.ws / "data" / "deliverables" / "extracted" / zp.stem), self.ws)
        target.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zp, "r") as zf:
            for member in zf.namelist():
                resolved_member = (target / member).resolve()
                if not resolved_member.is_relative_to(target):
                    raise PermissionError(f"Blocked unsafe zip path traversal entry: {member}")
            zf.extractall(target)
        return {"status": "EXTRACTED", "dest_dir": str(target)}

    @staticmethod
    def _validate_public_url(url: str) -> str:
        parsed = urlparse(str(url or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("URL must start with http:// or https://")
        host = parsed.hostname.lower()
        if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0", "metadata.google.internal", "169.254.169.254"):
            raise PermissionError("Blocked internal loopback URL fetch.")
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                raw_ip = str(info[4][0]).split("%")[0]
                ip = ipaddress.ip_address(raw_ip)
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    raise PermissionError(f"Blocked private/metadata IP target: {host}")
        except OSError:
            pass
        return str(url).strip()

    def search_web(
        self,
        query: str,
        *,
        max_results: int = 8,
        fetcher: Optional[Callable[[str], str]] = None,
    ) -> Dict[str, Any]:
        """Search the public web ($0.00 DuckDuckGo HTML with Bing fallback) returning title/url/snippet records."""
        import base64
        import sys
        clean_q = " ".join(str(query or "").split()).strip()
        if not clean_q:
            raise ValueError("Search query cannot be empty.")
        limit = max(1, min(int(max_results), 20))
        search_url = f"https://html.duckduckgo.com/html/?q={quote_plus(clean_q)}"
        html = ""
        err_msg = ""
        used_engine = "duckduckgo"
        if fetcher is not None:
            html = fetcher(search_url)
        else:
            try:
                import requests
                self._validate_public_url(search_url)
                resp = requests.get(
                    search_url,
                    timeout=8.0,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MILO-Companion/1.0"},
                )
                if resp.status_code == 200:
                    self._validate_public_url(resp.url)
                    html = resp.text
                else:
                    err_msg = f"DDG HTTP {resp.status_code}"
            except Exception as exc:
                err_msg = str(exc)[:180]

        for base in (self.ws, Path(__file__).resolve().parent.parent.parent):
            deps = base / "data" / "py_deps"
            if deps.is_dir() and str(deps) not in sys.path:
                sys.path.insert(0, str(deps))
        from bs4 import BeautifulSoup

        results: List[Dict[str, str]] = []
        seen_urls: set[str] = set()
        if html:
            soup = BeautifulSoup(html, "html.parser")
            blocks = soup.select(".result, .web-result, article") or soup.select("a.result__a")
            for blk in blocks:
                a_tag = blk if blk.name == "a" else (blk.select_one("a.result__a") or blk.select_one("a[href]"))
                if not a_tag:
                    continue
                href = str(a_tag.get("href") or "").strip()
                if "uddg=" in href:
                    qs = parse_qs(urlparse(href).query)
                    if qs.get("uddg"):
                        href = unquote(qs["uddg"][0])
                if not href.startswith(("http://", "https://")) or href in seen_urls:
                    continue
                seen_urls.add(href)
                title = " ".join(a_tag.get_text(" ", strip=True).split())[:140]
                snip_el = blk.select_one(".result__snippet") if hasattr(blk, "select_one") else None
                snippet = " ".join(snip_el.get_text(" ", strip=True).split())[:260] if snip_el else ""
                results.append({"title": title, "url": href, "snippet": snippet})
                if len(results) >= limit:
                    break

        # Automatic Bing web fallback when DuckDuckGo returns HTTP 202 anti-bot or zero results
        if not results and fetcher is None:
            try:
                import requests
                bing_url = f"https://www.bing.com/search?q={quote_plus(clean_q)}&count={min(25, limit * 2)}"
                self._validate_public_url(bing_url)
                b_resp = requests.get(
                    bing_url,
                    timeout=8.0,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                        "Accept-Language": "en-US,en;q=0.9",
                    },
                )
                if b_resp.status_code == 200:
                    used_engine = "bing"
                    err_msg = ""
                    b_soup = BeautifulSoup(b_resp.text, "html.parser")
                    for li in b_soup.select("li.b_algo"):
                        a_tag = li.select_one("h2 a")
                        if not a_tag:
                            continue
                        href = str(a_tag.get("href") or "").strip()
                        if "bing.com/ck/a" in href:
                            qs = parse_qs(urlparse(href).query)
                            val = (qs.get("u") or [""])[0]
                            if val.startswith("a1"):
                                b64 = val[2:] + "=" * ((-len(val[2:])) % 4)
                                try:
                                    dec = base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8", errors="ignore")
                                    if dec.startswith(("http://", "https://")):
                                        href = dec
                                except Exception:
                                    pass
                        if not href.startswith(("http://", "https://")) or href in seen_urls:
                            continue
                        seen_urls.add(href)
                        title = " ".join(a_tag.get_text(" ", strip=True).split())[:140]
                        snip_el = li.select_one(".b_caption p") or li.select_one("p")
                        snippet = " ".join(snip_el.get_text(" ", strip=True).split())[:260] if snip_el else ""
                        results.append({"title": title, "url": href, "snippet": snippet})
                        if len(results) >= limit:
                            break
            except Exception as b_exc:
                err_msg = err_msg or str(b_exc)[:180]

        return {"query": clean_q, "engine": used_engine, "count": len(results), "results": results, "error": err_msg}

    def summarize_webpage(
        self,
        url: str,
        *,
        fetcher: Optional[Callable[[str], str]] = None,
        max_chars: int = 1200,
    ) -> Dict[str, Any]:
        import sys
        clean_url = self._validate_public_url(url)
        if fetcher is not None:
            html = fetcher(clean_url)
        else:
            import requests
            r = requests.get(clean_url, timeout=8.0, headers={"User-Agent": "MILO-Companion/1.0"}, allow_redirects=True)
            r.raise_for_status()
            clean_url = self._validate_public_url(r.url)
            html = r.text

        for base in (self.ws, Path(__file__).resolve().parent.parent.parent):
            deps = base / "data" / "py_deps"
            if deps.is_dir() and str(deps) not in sys.path:
                sys.path.insert(0, str(deps))
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        title = (soup.title.string or "").strip() if soup.title and soup.title.string else clean_url
        text = " ".join(soup.get_text(" ", strip=True).split())
        return {"url": clean_url, "title": title[:160], "excerpt": text[:max_chars], "length": len(text)}

    def list_running_apps(self, *, limit: int = 12) -> Dict[str, Any]:
        if os.name != "nt":
            return {"count": 0, "apps": []}
        ps = (
            f"Get-Process | Sort-Object WorkingSet64 -Descending | Select-Object -First {int(limit)} "
            "ProcessName, Id, @{Name='RamMB';Expression={[math]::Round($_.WorkingSet64/1MB,1)}}, MainWindowTitle | ConvertTo-Json -Compress"
        )
        cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=cflags,
        )
        import json
        items = json.loads(proc.stdout or "[]")
        if isinstance(items, dict):
            items = [items]
        return {"count": len(items), "apps": items}

    def close_app(self, process_name: str, *, founder_approved: bool = False) -> Dict[str, Any]:
        clean = Path(str(process_name or "").strip()).stem.lower()
        if not clean:
            raise ValueError("Process name required.")
        if clean in PROTECTED_PROCESS_NAMES:
            raise PermissionError(f"Blocked closing critical OS process '{clean}'.")
        if not founder_approved:
            raise PermissionError(f"Explicit founder confirmation required to close '{clean}'.")
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/IM", f"{clean}.exe"], capture_output=True, check=False)
        return {"status": "TERMINATED", "process": clean}

    @staticmethod
    def set_system_volume(action: str = "mute") -> Dict[str, Any]:
        act = str(action or "mute").strip().lower()
        vk_map = {"mute": 0xAD, "unmute": 0xAD, "down": 0xAE, "up": 0xAF}
        if act not in vk_map:
            raise ValueError("Supported volume actions: mute, unmute, up, down.")
        if os.name == "nt":
            vk = vk_map[act]
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        return {"status": "APPLIED", "volume_action": act}
