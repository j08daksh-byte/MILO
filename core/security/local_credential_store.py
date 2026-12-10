"""
MILO Local Credential Presence Inventory & Encrypted Local Onboarding Store.

Security guarantees:
- Never writes plaintext keys to disk, git-tracked files, logs, or responses.
- Encrypts stored keys using Windows DPAPI (CurrentUser scope) inside
  `<workspace>/data/control_room/credentials.dpapi.json`.
- Presence inventory returns ONLY boolean presence, source classification,
  eligibility status, and official signup URLs — never values, prefixes, or hashes.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import glob
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple


_WINDOWSAPPS_CODEX_GLOB = r"C:\Program Files\WindowsApps\OpenAI.Codex_*\app\resources\codex.exe"


def resolve_codex_cli_path(explicit_path: Optional[str] = None) -> Optional[str]:
    """Locate official OpenAI Codex CLI binary without triggering heavy downloads or modifying PATH."""
    candidates: List[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    which_codex = shutil.which("codex") or shutil.which("codex.exe")
    if which_codex:
        candidates.append(Path(which_codex))
    e_local = Path(r"E:\MILO\tools\codex\node_modules\.bin\codex.cmd")
    if e_local.exists():
        candidates.append(e_local)
    for hit in sorted(glob.glob(_WINDOWSAPPS_CODEX_GLOB), reverse=True):
        candidates.append(Path(hit))
    plugin_codex = Path.home() / ".codex" / "plugins" / ".plugin-appserver" / "codex.exe"
    candidates.append(plugin_codex)
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def probe_codex_subscription_status() -> Dict[str, Any]:
    """
    Inspect Codex CLI binary and non-secret ChatGPT subscription auth state.
    Never returns tokens, keys, or PII. Fail closed if API key billing is active or session expired.
    """
    cli_path = resolve_codex_cli_path()
    auth_path = Path.home() / ".codex" / "auth.json"
    cfg_path = Path.home() / ".codex" / "config.toml"
    auth_mode = ""
    plan_type = ""
    api_key_present = False
    session_valid = False
    configured_model = "gpt-6-luna"

    def _decode_jwt(tok: str) -> Dict[str, Any]:
        if not tok or tok.count(".") != 2:
            return {}
        try:
            seg = tok.split(".")[1]
            seg += "=" * (-len(seg) % 4)
            parsed = json.loads(base64.urlsafe_b64decode(seg))
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    if auth_path.exists():
        try:
            raw = json.loads(auth_path.read_text(encoding="utf-8"))
            auth_mode = str(raw.get("auth_mode") or "").strip().lower()
            api_key_present = bool(raw.get("OPENAI_API_KEY"))
            tokens = raw.get("tokens") if isinstance(raw.get("tokens"), dict) else {}
            id_claims = _decode_jwt(str(tokens.get("id_token") or ""))
            acc_claims = _decode_jwt(str(tokens.get("access_token") or ""))
            auth_claim = (
                acc_claims.get("https://api.openai.com/auth")
                or id_claims.get("https://api.openai.com/auth")
                or {}
            )
            plan_type = str(auth_claim.get("chatgpt_plan_type") or "")
            acc_exp = acc_claims.get("exp")
            now_ts = datetime.now(timezone.utc).timestamp()
            has_refresh = bool(tokens.get("refresh_token"))
            access_valid = bool(tokens.get("access_token")) and (acc_exp is None or float(acc_exp) > now_ts)
            session_valid = access_valid or has_refresh
        except Exception:
            session_valid = False

    if cfg_path.exists():
        try:
            for ln in cfg_path.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r'^\s*model\s*=\s*"([^"]+)"', ln)
                if m:
                    configured_model = m.group(1).strip()
                    break
        except Exception:
            pass

    zero_marginal_cost = (auth_mode == "chatgpt") and (not api_key_present)
    eligible = bool(cli_path) and session_valid and zero_marginal_cost
    block_reason = ""
    if not cli_path:
        block_reason = "Official Codex CLI binary not found."
    elif api_key_present or auth_mode != "chatgpt":
        block_reason = "Codex auth is not confirmed subscription-only ($0.00 marginal spend requires ChatGPT subscription mode without API key)."
    elif not session_valid:
        block_reason = "Codex ChatGPT subscription session missing or expired."

    return {
        "cli_installed": bool(cli_path),
        "cli_path": cli_path,
        "auth_mode": auth_mode or "none",
        "plan_type": plan_type or "unknown",
        "api_key_present": api_key_present,
        "session_valid": session_valid,
        "configured_model": configured_model,
        "eligible": eligible,
        "block_reason": block_reason,
    }


@dataclass(frozen=True)
class ProviderDescriptor:
    provider_id: str
    display_name: str
    env_var: Optional[str]
    fallback_env_vars: Tuple[str, ...]
    signup_url: str
    recommended_first: bool
    may_train_on_free_tier: bool
    privacy_note: str
    supports_workspace_tools: bool
    supports_structured_intent: bool
    default_model: str
    models: Tuple[str, ...]


PROVIDER_CATALOG: Dict[str, ProviderDescriptor] = {
    "antigravity": ProviderDescriptor(
        provider_id="antigravity",
        display_name="Antigravity CLI (Local Authenticated Session)",
        env_var=None,
        fallback_env_vars=(),
        signup_url="https://antigravity.google/",
        recommended_first=False,
        may_train_on_free_tier=False,
        privacy_note="Authorized workspace-confined CLI session; supports workspace coding tools and Effort routing.",
        supports_workspace_tools=True,
        supports_structured_intent=True,
        default_model="gemini-4-hydrogen-medium",
        models=(
            "gemini-4-hydrogen-low",
            "gemini-4-hydrogen-medium",
            "gemini-4-hydrogen-high",
            "gemini-4-hydrogen-xhigh",
        ),
    ),
    "gemini_api": ProviderDescriptor(
        provider_id="gemini_api",
        display_name="Google Gemini API (Free Tier)",
        env_var="GEMINI_API_KEY",
        fallback_env_vars=("GOOGLE_API_KEY",),
        signup_url="https://aistudio.google.com/apikey",
        recommended_first=True,
        may_train_on_free_tier=True,
        privacy_note=(
            "Google free-tier API prompts/outputs may be used for product improvement; "
            "block private source code, credentials, and personal vault data."
        ),
        supports_workspace_tools=False,
        supports_structured_intent=True,
        default_model="gemini-2.5-flash",
        models=("gemini-2.5-flash-lite", "gemini-2.5-flash"),
    ),
    "openrouter": ProviderDescriptor(
        provider_id="openrouter",
        display_name="OpenRouter (:free Models Only)",
        env_var="OPENROUTER_API_KEY",
        fallback_env_vars=(),
        signup_url="https://openrouter.ai/settings/keys",
        recommended_first=True,
        may_train_on_free_tier=True,
        privacy_note=(
            "Only ':free' suffixed models permitted ($0.00 guard); "
            "free upstream endpoints may log/train unless ZDR is explicitly confirmed."
        ),
        supports_workspace_tools=False,
        supports_structured_intent=True,
        default_model="meta-llama/llama-3.3-70b-instruct:free",
        models=("meta-llama/llama-3.3-70b-instruct:free",),
    ),
    "cerebras": ProviderDescriptor(
        provider_id="cerebras",
        display_name="Cerebras Inference (Free Tier — Terms Check Required)",
        env_var="CEREBRAS_API_KEY",
        fallback_env_vars=(),
        signup_url="https://cloud.cerebras.ai/",
        recommended_first=False,
        may_train_on_free_tier=True,
        privacy_note=(
            "Require explicit plan/terms and zero-cost verification before enabling; "
            "do not send confidential data without verified ZDR."
        ),
        supports_workspace_tools=False,
        supports_structured_intent=True,
        default_model="llama-3.3-70b",
        models=("llama-3.3-70b",),
    ),
    "groq": ProviderDescriptor(
        provider_id="groq",
        display_name="Groq API (Held Reservation / Billing Unverified)",
        env_var="GROQ_API_KEY",
        fallback_env_vars=(),
        signup_url="https://console.groq.com/keys",
        recommended_first=False,
        may_train_on_free_tier=False,
        privacy_note=(
            "ZDR configured in policy, but free-plan billing absence / active reservation "
            "must remain held fail-closed (no retries or quota reset)."
        ),
        supports_workspace_tools=False,
        supports_structured_intent=True,
        default_model="openai/gpt-oss-120b",
        models=("openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"),
    ),
    "ollama": ProviderDescriptor(
        provider_id="ollama",
        display_name="Ollama Local Runtime",
        env_var=None,
        fallback_env_vars=(),
        signup_url="https://ollama.com/download",
        recommended_first=False,
        may_train_on_free_tier=False,
        privacy_note=(
            "100% local private inference when running; host has ~16GB RAM and Intel UHD "
            "(no discrete GPU), so only lightweight quantized models fit."
        ),
        supports_workspace_tools=False,
        supports_structured_intent=True,
        default_model="llama3.2:3b",
        models=("llama3.2:3b", "qwen2.5:3b"),
    ),
    "codex": ProviderDescriptor(
        provider_id="codex",
        display_name="OpenAI Codex CLI (ChatGPT Included Quota)",
        env_var=None,
        fallback_env_vars=(),
        signup_url="https://chatgpt.com/",
        recommended_first=False,
        may_train_on_free_tier=False,
        privacy_note=(
            "Uses logged-in ChatGPT subscription session without OPENAI_API_KEY ($0.00 marginal spend); "
            "scoped via --sandbox and isolated workspace root."
        ),
        supports_workspace_tools=True,
        supports_structured_intent=True,
        default_model="gpt-6-luna",
        models=("gpt-6-luna", "gpt-5.6-luna", "codex-auto-review"),
    ),
}

_ONBOARDABLE_PROVIDERS = ("gemini_api", "openrouter", "cerebras")

_CHAT_SECRET_DETECT_RE = re.compile(
    r"(?:"
    r"\bAIza[0-9A-Za-z_\-]{25,}\b|"
    r"\bgsk_[0-9A-Za-z_\-]{20,}\b|"
    r"\bsk-or-[0-9A-Za-z_\-]{16,}\b|"
    r"\bsk-ant-[0-9A-Za-z_\-]{16,}\b|"
    r"\bcsk-[0-9A-Za-z_\-]{16,}\b|"
    r"\bsk-[0-9A-Za-z_\-]{20,}\b|"
    r"\bgh[pousr]_[0-9A-Za-z]{20,}\b|"
    r"\bgithub_pat_[0-9A-Za-z_]{20,}\b|"
    r"(?:GEMINI_API_KEY|OPENROUTER_API_KEY|CEREBRAS_API_KEY|GROQ_API_KEY|API_KEY)\s*=\s*\S{8,}"
    r")",
    re.IGNORECASE,
)


def detect_secret_in_text(text: str) -> bool:
    """Return True if raw user text appears to contain an API key or secret token."""
    return bool(_CHAT_SECRET_DETECT_RE.search(text or ""))


def _get_data_blob_cls():
    import ctypes
    import ctypes.wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_char)),
        ]

    return ctypes, _DATA_BLOB


def _dpapi_protect(plaintext: bytes) -> bytes:
    if sys.platform != "win32":
        raise PermissionError("Local DPAPI credential vault requires Windows DPAPI on win32.")
    ctypes, blob_cls = _get_data_blob_cls()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_in = blob_cls(len(plaintext), ctypes.create_string_buffer(plaintext, len(plaintext)))
    blob_out = blob_cls()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    if not crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "MILO-Local-Credential",
        None,
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    ):
        raise OSError("Windows DPAPI CryptProtectData failed.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if sys.platform != "win32":
        raise PermissionError("Local DPAPI credential vault requires Windows DPAPI on win32.")
    ctypes, blob_cls = _get_data_blob_cls()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_in = blob_cls(len(ciphertext), ctypes.create_string_buffer(ciphertext, len(ciphertext)))
    blob_out = blob_cls()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    ):
        raise OSError("Windows DPAPI CryptUnprotectData failed.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _check_credman_target_exists(target_prefix: str) -> bool:
    """Check Windows Credential Manager entry presence without extracting secret blobs."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import ctypes.wintypes

        advapi32 = ctypes.windll.advapi32
        count = ctypes.wintypes.DWORD(0)
        creds_ptr = ctypes.c_void_p()
        if not advapi32.CredEnumerateW(f"{target_prefix}*", 0, ctypes.byref(count), ctypes.byref(creds_ptr)):
            return False
        try:
            return int(count.value) > 0
        finally:
            advapi32.CredFree(creds_ptr)
    except Exception:
        return False


def _probe_host_resources(workspace_root: Path) -> Dict[str, Any]:
    """Read real live RAM and disk capacity without heavy subprocesses."""
    total_ram_gb = None
    avail_ram_gb = None
    if sys.platform == "win32":
        try:
            import ctypes
            import ctypes.wintypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.wintypes.DWORD),
                    ("dwMemoryLoad", ctypes.wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                total_ram_gb = round(stat.ullTotalPhys / (1024**3), 2)
                avail_ram_gb = round(stat.ullAvailPhys / (1024**3), 2)
        except Exception:
            pass

    c_free_gb = None
    ws_free_gb = None
    try:
        if os.name == "nt" and Path("C:\\").exists():
            c_free_gb = round(shutil.disk_usage("C:\\").free / (1024**3), 2)
    except Exception:
        pass
    try:
        ws_free_gb = round(shutil.disk_usage(str(workspace_root)).free / (1024**3), 2)
    except Exception:
        pass

    local_model_suitable = bool(
        (total_ram_gb or 0.0) >= 12.0
        and (avail_ram_gb or 0.0) >= 4.0
        and (ws_free_gb or 0.0) >= 8.0
    )
    return {
        "total_ram_gb": total_ram_gb,
        "available_ram_gb": avail_ram_gb,
        "c_drive_free_gb": c_free_gb,
        "workspace_drive_free_gb": ws_free_gb,
        "discrete_gpu": False,
        "lightweight_local_model_suitable": local_model_suitable,
        "heavy_local_model_blocked": True,
    }


def _probe_ollama_endpoint(timeout_seconds: float = 0.5) -> Dict[str, Any]:
    cli_path = shutil.which("ollama")
    models: List[str] = []
    reachable = False
    try:
        req = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            if int(getattr(resp, "status", 200)) == 200:
                payload = json.loads(resp.read().decode("utf-8"))
                models = [str(m.get("name")) for m in (payload.get("models") or []) if m.get("name")]
                reachable = True
    except (OSError, urllib.error.URLError, ValueError):
        reachable = False
    return {"cli_installed": bool(cli_path), "endpoint_reachable": reachable, "models": models}


class LocalCredentialStore:
    """DPAPI-encrypted local credential vault + presence-only inventory."""

    DEFAULT_AGY_PATH = Path(r"C:\Users\j08da\AppData\Local\agy\bin\agy.exe")

    def __init__(self, workspace_root: str | Path):
        self.ws = Path(workspace_root).resolve()
        self.vault_path = self.ws / "data" / "control_room" / "credentials.dpapi.json"

    def _read_vault(self) -> Dict[str, Dict[str, Any]]:
        if not self.vault_path.exists():
            return {}
        try:
            data = json.loads(self.vault_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                return data["entries"]
        except (OSError, ValueError):
            pass
        return {}

    def _write_vault(self, entries: Dict[str, Dict[str, Any]]) -> None:
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "encryption": "windows_dpapi_current_user",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "entries": entries,
        }
        fd, tmp = tempfile.mkstemp(dir=self.vault_path.parent, prefix=".cred_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.vault_path)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def save_key(self, provider_id: str, secret_value: str) -> Dict[str, Any]:
        pid = str(provider_id or "").strip().lower()
        if pid not in _ONBOARDABLE_PROVIDERS:
            raise ValueError(
                f"Provider '{provider_id}' cannot be stored via local API onboarding. "
                f"Allowed: {_ONBOARDABLE_PROVIDERS}."
            )
        raw = str(secret_value or "").strip()
        if len(raw) < 10 or any(c.isspace() for c in raw):
            raise ValueError("API key appears invalid or contains whitespace.")
        if raw.upper().startswith(("YOUR_", "PLACEHOLDER", "REDACTED", "XXXX")):
            raise ValueError("Refusing placeholder credential value.")

        protected = _dpapi_protect(raw.encode("utf-8"))
        entries = self._read_vault()
        entries[pid] = {
            "dpapi_b64": base64.b64encode(protected).decode("ascii"),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._write_vault(entries)
        return {
            "provider_id": pid,
            "stored": True,
            "present": True,
            "source": "local_dpapi_vault",
        }

    def remove_key(self, provider_id: str) -> Dict[str, Any]:
        pid = str(provider_id or "").strip().lower()
        entries = self._read_vault()
        existed = entries.pop(pid, None) is not None
        if existed:
            self._write_vault(entries)
        return {"provider_id": pid, "removed": existed}

    def save_mail_config(
        self,
        *,
        email_address: str,
        app_password: str,
        smtp_host: str = "smtp.gmail.com",
        smtp_port: int = 587,
        imap_host: str = "imap.gmail.com",
    ) -> Dict[str, Any]:
        """Store Gmail/SMTP+IMAP credentials encrypted locally via Windows DPAPI."""
        addr = str(email_address or "").strip().lower()
        pwd = str(app_password or "").strip().replace(" ", "")
        if "@" not in addr or "." not in addr.split("@", 1)[-1]:
            raise ValueError("Please enter a valid email address.")
        if len(pwd) < 8 or pwd.upper().startswith(("YOUR_", "PLACEHOLDER", "REDACTED")):
            raise ValueError("Please enter a valid app password (at least 8 characters).")
        protected = _dpapi_protect(pwd.encode("utf-8"))
        entries = self._read_vault()
        entries["__mail_config__"] = {
            "email": addr,
            "smtp_host": str(smtp_host or "smtp.gmail.com").strip(),
            "smtp_port": int(smtp_port or 587),
            "imap_host": str(imap_host or "imap.gmail.com").strip(),
            "dpapi_b64": base64.b64encode(protected).decode("ascii"),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._write_vault(entries)
        return {
            "configured": True,
            "email": addr,
            "smtp_host": entries["__mail_config__"]["smtp_host"],
            "imap_host": entries["__mail_config__"]["imap_host"],
        }

    def get_mail_config(
        self,
        *,
        environ: Optional[Mapping[str, str]] = None,
        include_secret: bool = False,
    ) -> Dict[str, Any]:
        """Return configured SMTP/IMAP status; secret only populated for internal mail clients."""
        env = environ if environ is not None else os.environ
        smtp_host = str(env.get("MILO_SMTP_HOST") or "").strip()
        smtp_user = str(env.get("MILO_SMTP_USER") or "").strip()
        smtp_pass = str(env.get("MILO_SMTP_PASS") or "").strip()
        smtp_port = int(env.get("MILO_SMTP_PORT") or 587)
        imap_host = str(env.get("MILO_IMAP_HOST") or smtp_host.replace("smtp.", "imap.") or "").strip()
        imap_user = str(env.get("MILO_IMAP_USER") or smtp_user or "").strip()
        imap_pass = str(env.get("MILO_IMAP_PASS") or smtp_pass or "").strip()
        if smtp_host and smtp_user and smtp_pass:
            out: Dict[str, Any] = {
                "configured": True,
                "email": smtp_user,
                "smtp_host": smtp_host,
                "smtp_port": smtp_port,
                "imap_host": imap_host,
                "source": "environment",
            }
            if include_secret:
                out["smtp_pass"] = smtp_pass
                out["imap_user"] = imap_user
                out["imap_pass"] = imap_pass
            return out
        if environ is None:
            entries = self._read_vault()
            rec = entries.get("__mail_config__")
            if isinstance(rec, dict) and rec.get("email") and rec.get("dpapi_b64"):
                out = {
                    "configured": True,
                    "email": str(rec.get("email") or ""),
                    "smtp_host": str(rec.get("smtp_host") or "smtp.gmail.com"),
                    "smtp_port": int(rec.get("smtp_port") or 587),
                    "imap_host": str(rec.get("imap_host") or "imap.gmail.com"),
                    "source": "local_dpapi_vault",
                }
                if include_secret:
                    try:
                        raw_p = _dpapi_unprotect(base64.b64decode(rec["dpapi_b64"])).decode("utf-8")
                        out["smtp_pass"] = raw_p
                        out["imap_user"] = out["email"]
                        out["imap_pass"] = raw_p
                    except Exception:
                        out["configured"] = False
                return out
        return {
            "configured": False,
            "email": "",
            "smtp_host": "smtp.gmail.com",
            "smtp_port": 587,
            "imap_host": "imap.gmail.com",
            "source": "unconfigured",
        }

    def get_key(
        self,
        provider_id: str,
        *,
        environ: Optional[Mapping[str, str]] = None,
    ) -> Optional[str]:
        """Internal adapter lookup only. Never return this value to UI, chat, or logs."""
        desc = PROVIDER_CATALOG.get(provider_id)
        if desc is None or not desc.env_var:
            return None

        env_vars = (desc.env_var,) + desc.fallback_env_vars
        env_map = environ if environ is not None else os.environ
        for ev in env_vars:
            val = str(env_map.get(ev, "")).strip()
            if val:
                return val

        if environ is None and sys.platform == "win32":
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                    for ev in env_vars:
                        try:
                            val, _ = winreg.QueryValueEx(key, ev)
                            if str(val).strip():
                                return str(val).strip()
                        except OSError:
                            continue
            except OSError:
                pass

        # Fallback to encrypted local DPAPI vault
        if environ is None:
            entries = self._read_vault()
            rec = entries.get(provider_id)
            if isinstance(rec, dict) and rec.get("dpapi_b64"):
                try:
                    raw_blob = base64.b64decode(str(rec["dpapi_b64"]))
                    return _dpapi_unprotect(raw_blob).decode("utf-8").strip()
                except Exception:
                    return None
        return None

    def _key_presence(
        self,
        desc: ProviderDescriptor,
        *,
        environ: Optional[Mapping[str, str]] = None,
    ) -> Tuple[bool, str]:
        if not desc.env_var:
            return False, "none"
        env_vars = (desc.env_var,) + desc.fallback_env_vars
        env_map = environ if environ is not None else os.environ
        for ev in env_vars:
            if str(env_map.get(ev, "")).strip():
                return True, f"env:{ev}"
        if environ is None and sys.platform == "win32":
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                    for ev in env_vars:
                        try:
                            val, _ = winreg.QueryValueEx(key, ev)
                            if str(val).strip():
                                return True, f"hkcu_env:{ev}"
                        except OSError:
                            continue
            except OSError:
                pass
        if environ is None and desc.provider_id in self._read_vault():
            return True, "local_dpapi_vault"
        return False, "missing"

    def _groq_eligibility_status(self) -> Tuple[bool, str]:
        """Fail closed on Groq if billing verification or active reservation hold blocks usage."""
        v10 = self.ws / "config" / "groq_free_tier_policy.json"
        v11 = self.ws / "config" / "groq_free_tier_policy_v1_1_0.json"
        pol_path = v10 if v10.exists() else v11
        if not pol_path.exists():
            return False, "HELD_POLICY_MISSING: Groq zero-cost billing policy not present."
        try:
            pol = json.loads(pol_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False, "HELD_POLICY_INVALID: Unable to parse Groq free-tier policy."

        ctrl = pol.get("privacy_and_billing_controls") or {}
        if float(ctrl.get("configured_budget_limit_usd", -1.0)) != 0.0:
            return False, "HELD_BUDGET_LIMIT: configured_budget_limit_usd must be 0.00."

        from ..council.free_provider_adapters import QuotaAwareIndependentReviewer

        ok_pol, pol_reason = QuotaAwareIndependentReviewer._evaluate_policy_eligibility(pol_path)
        if not ok_pol:
            return False, (
                "HELD_BILLING_RESERVATION: Groq free-plan / payment-method-absent check is unverified "
                f"and existing reservation must remain held ({pol_reason})."
            )

        res_path = self.ws / "data" / "council" / "groq_usage_reservations.json"
        if res_path.exists():
            try:
                res_data = json.loads(res_path.read_text(encoding="utf-8"))
                if not isinstance(res_data, dict):
                    return False, "HELD_CORRUPT_RESERVATIONS"
                for oid, rec in res_data.items():
                    if isinstance(rec, dict) and rec.get("status") in ("RESERVED", "UNCERTAIN_SPEND_HELD"):
                        return False, f"HELD_ACTIVE_RESERVATION: '{oid}' ({rec.get('status')})."
            except (OSError, ValueError, TypeError):
                return False, "HELD_CORRUPT_RESERVATIONS"

        quota_path = self.ws / "data" / "council" / "groq_quota_state.json"
        if quota_path.exists():
            try:
                qdata = json.loads(quota_path.read_text(encoding="utf-8"))
                if not isinstance(qdata, dict):
                    return False, "HELD_QUOTA_STATE_UNREADABLE"
            except (OSError, ValueError, TypeError):
                return False, "HELD_QUOTA_STATE_UNREADABLE"
        return True, "eligible"

    def presence_inventory(
        self,
        *,
        probe_runtime: bool = True,
        environ: Optional[Mapping[str, str]] = None,
        runtime_probes: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Return strictly non-secret provider, credential, CLI, and hardware inventory.
        Never conflates configured keys with verified-active models.
        """
        probes = runtime_probes or {}
        if "host_resources" in probes:
            host_res = dict(probes["host_resources"])
        elif probe_runtime:
            host_res = _probe_host_resources(self.ws)
        else:
            host_res = {"discrete_gpu": False, "lightweight_local_model_suitable": False}

        agy_bin = probes.get(
            "agy_cli_present",
            bool(shutil.which("agy") or shutil.which("agy.exe") or self.DEFAULT_AGY_PATH.exists()),
        )
        agy_session = probes.get(
            "agy_session_present",
            _check_credman_target_exists("gemini:antigravity") if probe_runtime else False,
        )
        ollama_probe = probes.get(
            "ollama",
            _probe_ollama_endpoint() if probe_runtime else {"cli_installed": False, "endpoint_reachable": False, "models": []},
        )
        codex_probe = probes.get(
            "codex",
            probe_codex_subscription_status() if probe_runtime else {"cli_installed": False, "session_valid": False, "eligible": False, "auth_mode": "unknown", "plan_type": "unknown", "block_reason": "Unprobed"},
        )

        providers: Dict[str, Dict[str, Any]] = {}
        for pid, desc in PROVIDER_CATALOG.items():
            if pid == "antigravity":
                cred_present = bool(agy_session)
                cred_source = "windows_credman:gemini:antigravity" if cred_present else "missing"
                cli_ok = bool(agy_bin)
                eligible = cli_ok and cred_present
                active_verified = eligible
                block_reason = "" if eligible else "Antigravity CLI or authenticated session missing."
            elif pid == "codex":
                cred_present = bool(codex_probe.get("session_valid"))
                cred_source = (
                    f"codex_chatgpt_session:{codex_probe.get('plan_type', 'unknown')}"
                    if cred_present
                    else "missing"
                )
                eligible = bool(codex_probe.get("eligible"))
                active_verified = eligible
                block_reason = str(codex_probe.get("block_reason") or "")
            elif pid == "ollama":
                models_installed = list(ollama_probe.get("models") or [])
                cred_present = bool(ollama_probe.get("endpoint_reachable"))
                cred_source = "local_loopback_no_key" if cred_present else "endpoint_down"
                eligible = bool(ollama_probe.get("endpoint_reachable")) and bool(models_installed)
                active_verified = eligible
                block_reason = (
                    ""
                    if eligible
                    else (
                        "Ollama not installed / endpoint offline (host has ~16GB RAM, no dGPU; "
                        "lightweight model only if separately installed and approved)."
                    )
                )
            elif pid == "groq":
                cred_present, cred_source = self._key_presence(desc, environ=environ)
                groq_ok, groq_reason = self._groq_eligibility_status()
                eligible = cred_present and groq_ok
                active_verified = False
                block_reason = groq_reason if not groq_ok else ("Missing GROQ_API_KEY" if not cred_present else "")
            elif pid == "cerebras":
                cred_present, cred_source = self._key_presence(desc, environ=environ)
                eligible = cred_present
                active_verified = False
                block_reason = "" if cred_present else "Missing CEREBRAS_API_KEY."
            else:
                cred_present, cred_source = self._key_presence(desc, environ=environ)
                eligible = cred_present
                active_verified = False  # Key presence != verified live endpoint until observed
                block_reason = "" if cred_present else f"Missing {desc.env_var}."

            entry = {
                **asdict(desc),
                "credential_present": cred_present,
                "credential_source": cred_source,
                "eligible": eligible,
                "active_verified": active_verified,
                "block_reason": block_reason,
                "can_onboard_locally": pid in _ONBOARDABLE_PROVIDERS,
            }
            if pid == "ollama":
                entry["models_installed"] = list(ollama_probe.get("models") or [])
            if pid == "groq" and eligible:
                entry["display_name"] = "Groq API (Free Tier · ZDR)"
                entry["privacy_note"] = "Zero Data Retention enabled under Groq Policy v1.2.0 ($0.00 free tier)."
            providers[pid] = entry

        missing_recommended = [
            providers[pid]
            for pid in ("gemini_api", "openrouter")
            if not providers[pid]["credential_present"]
        ]
        return {
            "inventory_timestamp": datetime.now(timezone.utc).isoformat(),
            "host_resources": host_res,
            "cli_status": {
                "agy_installed": bool(agy_bin),
                "agy_session_present": bool(agy_session),
                "codex_installed": bool(codex_probe.get("cli_installed")),
                "codex_session_valid": bool(codex_probe.get("session_valid")),
                "codex_plan_type": codex_probe.get("plan_type"),
                "ollama_installed": bool(ollama_probe.get("cli_installed")),
                "ollama_reachable": bool(ollama_probe.get("endpoint_reachable")),
                "ollama_models": list(ollama_probe.get("models") or []),
            },
            "providers": providers,
            "missing_recommended_onboarding": [
                {
                    "provider_id": p["provider_id"],
                    "display_name": p["display_name"],
                    "env_var": p["env_var"],
                    "signup_url": p["signup_url"],
                    "privacy_note": p["privacy_note"],
                }
                for p in missing_recommended
            ],
        }

    @staticmethod
    def format_onboarding_action(inventory: Dict[str, Any], *, need_reason: str = "") -> Dict[str, Any]:
        """Produce a clean, single secure onboarding recommendation without requesting keys in chat."""
        missing = inventory.get("missing_recommended_onboarding") or []
        providers = inventory.get("providers") or {}
        agy_ok = bool((providers.get("antigravity") or {}).get("eligible"))
        fallback_note = (
            "Antigravity CLI session is authenticated locally and serves as your current working AI fallback."
            if agy_ok
            else "Deterministic local tools remain available at $0.00."
        )
        return {
            "required": bool(missing) and not agy_ok,
            "optional_expansion": bool(missing),
            "reason": need_reason or "External free-tier API credentials not yet configured.",
            "current_fallback": fallback_note,
            "recommended_providers": missing,
            "secure_local_actions": [
                "Control Room -> System -> Credentials & Model Intelligence -> Save Locally (DPAPI)",
                "Authenticated loopback API: POST /api/credentials/onboard (never paste keys in chat or GitHub)",
            ],
        }
