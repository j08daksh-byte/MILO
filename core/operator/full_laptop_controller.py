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
import os
import platform
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained, is_production_root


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
        for root in candidates:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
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
