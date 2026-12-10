"""
MILO Core Business Operations — Marketing Campaign & Content Calendar Planner.

Provides automated marketing campaign structuring, multi-channel content calendar
generation, and Value/Effort/Risk prioritization scoring with explicit separation
of verified facts, assumptions, missing information, and recommendations.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import assert_dev_path_contained
from ..self_dev.gate import cross_process_file_lock
from .models import ContentCalendarItem, ContentFormat, MarketingCampaign

logger = logging.getLogger("milo.business.marketing")


def _is_usable_email(raw_em: str) -> bool:
    """Reject image/asset filenames, placeholders, and noreply/system addresses."""
    em_l = str(raw_em or "").strip().lower()
    if not em_l or "@" not in em_l:
        return False
    if em_l.endswith((".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".css", ".js", ".woff", ".woff2")):
        return False
    bad_sub = ("noreply", "no-reply", "donotreply", "sentry.", "wixpress.com", "schema.org", "u003e", "example.org", "your@email", "email@email")
    return not any(b in em_l for b in bad_sub)


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".mkt_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


class MarketingCampaignPlanner:
    """Plans multi-channel content campaigns with Value/Effort/Risk prioritization."""

    def __init__(self, workspace_root: Path):
        self.workspace_root = Path(workspace_root).resolve()
        self.campaigns_file = self.workspace_root / "data" / "business" / "campaigns.json"
        self.calendar_file = self.workspace_root / "data" / "business" / "content_calendar.json"
        self._campaigns: Dict[str, MarketingCampaign] = {}
        self._content_items: Dict[str, ContentCalendarItem] = {}
        self.load()

    def load(self) -> None:
        if self.campaigns_file.exists():
            try:
                data = json.loads(self.campaigns_file.read_text(encoding="utf-8"))
                for k, v in data.items():
                    d = dict(v)
                    c_items = []
                    for itm in d.get("content_items", []):
                        if isinstance(itm, dict):
                            itm_copy = dict(itm)
                            if "format" in itm_copy and isinstance(itm_copy["format"], str):
                                itm_copy["format"] = ContentFormat(itm_copy["format"])
                            c_items.append(ContentCalendarItem(**itm_copy))
                    d["content_items"] = c_items
                    self._campaigns[k] = MarketingCampaign(**d)
            except Exception as e:
                logger.warning(f"Error loading campaigns from {self.campaigns_file}: {e}")

        if self.calendar_file.exists():
            try:
                data = json.loads(self.calendar_file.read_text(encoding="utf-8"))
                for k, v in data.items():
                    d = dict(v)
                    if "format" in d and isinstance(d["format"], str):
                        d["format"] = ContentFormat(d["format"])
                    self._content_items[k] = ContentCalendarItem(**d)
            except Exception as e:
                logger.warning(f"Error loading content calendar from {self.calendar_file}: {e}")

    def save(self) -> None:
        camp_data = {k: v.to_dict() for k, v in self._campaigns.items()}
        _atomic_write_json(self.campaigns_file, camp_data)

        cal_data = {k: v.to_dict() for k, v in self._content_items.items()}
        _atomic_write_json(self.calendar_file, cal_data)

    @staticmethod
    def calculate_priority_score(
        expected_value: float,
        effort_hours: float,
        risk_level: str = "LOW",
    ) -> float:
        """
        Calculates prioritization score:
        PriorityScore = (ExpectedValue * 100) / (EffortHours * RiskFactor)
        Higher score = higher priority.
        """
        risk_multipliers = {
            "LOW": 1.0,
            "MEDIUM": 1.5,
            "HIGH": 2.5,
            "CRITICAL": 4.0,
        }
        factor = risk_multipliers.get(risk_level.upper(), 1.5)
        eff = max(0.5, float(effort_hours))
        val = max(0.0, min(1.0, float(expected_value)))
        score = (val * 100.0) / (eff * factor)
        return round(score, 2)

    def plan_campaign(
        self,
        campaign_id: str,
        title: str,
        objective: str,
        target_persona: str,
        channels: List[str],
        content_blueprints: List[Dict[str, Any]],
        projected_reach: int = 15000,
        expected_roi_multiplier: float = 4.0,
    ) -> MarketingCampaign:
        """
        Creates and schedules a complete marketing campaign with scored content calendar items.
        """
        calendar_items: List[ContentCalendarItem] = []

        for bp in content_blueprints:
            item_id = bp.get("item_id", f"{campaign_id}_ITEM_{len(calendar_items) + 1}")
            fmt_str = bp.get("format", "ARTICLE")
            fmt = ContentFormat(fmt_str) if isinstance(fmt_str, str) else fmt_str
            val = float(bp.get("expected_value_score", 0.75))
            eff = float(bp.get("effort_estimate_hours", 3.0))
            risk = bp.get("risk_level", "LOW")

            item = ContentCalendarItem(
                item_id=item_id,
                title=bp.get("title", f"Content piece for {title}"),
                format=fmt,
                channel=bp.get("channel", channels[0] if channels else "LinkedIn"),
                target_date=bp.get("target_date", datetime.now(timezone.utc).strftime("%Y-%m-%d")),
                summary_or_draft=bp.get("summary_or_draft", f"Draft summary for {title}"),
                expected_value_score=val,
                effort_estimate_hours=eff,
                risk_level=risk,
                status="DRAFT_READY",
                assumptions=bp.get("assumptions", [
                    "Target audience actively engages during business morning hours",
                    "Content uses verified technical claims with zero fabricated benchmarks",
                ]),
            )
            calendar_items.append(item)
            self._content_items[item_id] = item

        campaign = MarketingCampaign(
            campaign_id=campaign_id,
            title=title,
            objective=objective,
            target_persona=target_persona,
            channels=channels,
            content_items=calendar_items,
            projected_reach=projected_reach,
            expected_roi_multiplier=expected_roi_multiplier,
            status="PLANNED",
        )

        self._campaigns[campaign_id] = campaign
        self.save()
        logger.info(f"Planned marketing campaign '{title}' ({campaign_id}) with {len(calendar_items)} content items.")
        return campaign

    def get_ranked_content_calendar(self) -> List[Dict[str, Any]]:
        """
        Returns all content calendar items ranked descending by prioritization score.
        """
        ranked = []
        for item in self._content_items.values():
            score = self.calculate_priority_score(
                expected_value=item.expected_value_score,
                effort_hours=item.effort_estimate_hours,
                risk_level=item.risk_level,
            )
            d = item.to_dict()
            d["priority_score"] = score
            ranked.append(d)

        ranked.sort(key=lambda x: x["priority_score"], reverse=True)
        return ranked

    def get_campaign(self, campaign_id: str) -> Optional[MarketingCampaign]:
        return self._campaigns.get(campaign_id)


class ClientOutreachEngine:
    """
    Stage 3 Client-Finding, Personalized Cold Email / Reply Drafting, & Rate-Limited Sender.
    - Deduplicates leads by normalized email/domain
    - Never fabricates leads or settled revenue
    - Enforces founder approval gate + daily send cap (max_daily_sends=20) before SMTP dispatch
    """

    DEFAULT_DAILY_SEND_CAP = 20

    def __init__(self, workspace_root: Path):
        self.ws = Path(workspace_root).resolve()
        self.biz_dir = self.ws / "data" / "business"
        self.biz_dir.mkdir(parents=True, exist_ok=True)
        self.lock_file = self.biz_dir / ".outreach.lock"
        self._lock = threading.RLock()
        self.leads_file = self.biz_dir / "outreach_leads.json"
        self.queue_file = self.biz_dir / "outreach_queue.json"
        self.ledger_file = self.biz_dir / "outreach_send_ledger.json"
        self.prospects_file = self.biz_dir / "outreach_prospects.json"
        self.shortlist_file = self.biz_dir / "outreach_shortlist.json"

    @staticmethod
    def _stable_id(prefix: str, seed: str) -> str:
        digest = hashlib.sha1(seed.encode("utf-8", errors="ignore")).hexdigest()[:8].upper()
        return f"{prefix}-{digest}"

    def _load_json_dict(self, path: Path) -> Dict[str, Any]:
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def register_leads(self, leads: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Deduplicate, score, and persist real/provided client leads (zero fabricated entries)."""
        with self._lock, cross_process_file_lock(self.lock_file):
            return self._register_leads_unlocked(leads)

    def _register_leads_unlocked(self, leads: List[Dict[str, Any]]) -> Dict[str, Any]:
        import re as _re

        existing = self._load_json_dict(self.leads_file)
        added = 0
        for raw in leads:
            company = str(raw.get("company") or "").strip()
            email = str(raw.get("email") or "").strip().lower()
            niche = str(raw.get("niche") or "general").strip()
            website = str(raw.get("website") or "").strip()
            if not company or not _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                continue
            lead_key = email
            score = 50
            if not website:
                score += 25  # High fit for website/automation pitch
            if niche.lower() in ("saas", "solar", "agency", "real_estate", "clinic", "ecommerce"):
                score += 15
            if raw.get("verified_contact"):
                score += 10
            if lead_key not in existing:
                added += 1
            existing[lead_key] = {
                "lead_id": self._stable_id("LEAD", lead_key),
                "company": company,
                "email": email,
                "niche": niche,
                "website": website,
                "fit_score": min(100, score),
                "source": str(raw.get("source") or "founder_or_local_extract"),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        _atomic_write_json(self.leads_file, existing)
        return {"total_leads": len(existing), "added": added, "leads": list(existing.values())}

    def extract_leads_from_local_html(self, html_path: Path) -> Dict[str, Any]:
        """Extract company/email leads from a local HTML directory file using BeautifulSoup."""
        import re as _re
        import sys as _sys

        for base in (self.ws, Path(__file__).resolve().parent.parent.parent):
            py_deps = base / "data" / "py_deps"
            if py_deps.is_dir() and str(py_deps) not in _sys.path:
                _sys.path.insert(0, str(py_deps))
        from bs4 import BeautifulSoup

        html_text = Path(html_path).read_text(encoding="utf-8", errors="replace")
        soup = BeautifulSoup(html_text, "html.parser")
        extracted: List[Dict[str, Any]] = []
        for idx, tag in enumerate(soup.select("a[href^='mailto:']"), start=1):
            email = tag["href"].replace("mailto:", "").split("?")[0].strip().lower()
            parent_txt = " ".join(tag.parent.get_text(" ", strip=True).split()) if tag.parent else ""
            company = (tag.get("data-company") or parent_txt or f"Prospect {idx}")[:80]
            if _re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
                extracted.append({
                    "company": company,
                    "email": email,
                    "niche": str(tag.get("data-niche") or "general"),
                    "website": str(tag.get("data-website") or ""),
                    "source": f"local_html:{Path(html_path).name}",
                })
        return self.register_leads(extracted)

    def draft_cold_email(
        self,
        *,
        lead_email: str,
        value_proposition: str,
        sender_name: str = "Daksh",
        prototype_preview_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Draft a personalized cold email pending founder approval (never auto-sends without approval)."""
        from ..antigravity import sanitize_text

        leads = self._load_json_dict(self.leads_file)
        clean_email = lead_email.strip().lower()
        lead = leads.get(clean_email) or {"lead_id": "LEAD-CUSTOM", "company": clean_email.split("@")[-1], "email": clean_email}
        company = sanitize_text(str(lead.get("company") or "Team"))
        prop_clean = sanitize_text(value_proposition.strip())
        proto_line = (
            f"\nI even put together a quick local prototype preview ({sanitize_text(prototype_preview_path)}) you can inspect anytime."
            if prototype_preview_path
            else ""
        )
        subject = f"Quick idea for {company}: {prop_clean[:55]}"
        body = (
            f"Hi {company} team,\n\n"
            f"I noticed an opportunity to help {company} with {prop_clean}.{proto_line}\n\n"
            f"If helpful, I can share a concise 2-step plan or walkthrough this week — no obligation.\n\n"
            f"Best regards,\n{sanitize_text(sender_name)}"
        )
        with self._lock, cross_process_file_lock(self.lock_file):
            queue = self._load_json_dict(self.queue_file)
            draft_id = self._stable_id("OUT", f"{clean_email}|{subject}")
            draft = {
                "draft_id": draft_id,
                "kind": "cold_email",
                "lead_id": lead["lead_id"],
                "to_email": clean_email,
                "company": company,
                "subject": subject,
                "body": body,
                "founder_approved": False,
                "status": "PENDING_FOUNDER_APPROVAL",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            queue[draft_id] = draft
            _atomic_write_json(self.queue_file, queue)
        return draft

    def draft_reply(
        self,
        *,
        from_email: str,
        incoming_message: str,
        reply_goal: str,
        sender_name: str = "Daksh",
    ) -> Dict[str, Any]:
        """Draft a contextual reply to an incoming client inquiry pending founder approval."""
        with self._lock, cross_process_file_lock(self.lock_file):
            return self._draft_reply_unlocked(
                from_email=from_email,
                incoming_message=incoming_message,
                reply_goal=reply_goal,
                sender_name=sender_name,
            )

    def _draft_reply_unlocked(
        self,
        *,
        from_email: str,
        incoming_message: str,
        reply_goal: str,
        sender_name: str = "Daksh",
    ) -> Dict[str, Any]:
        from ..antigravity import sanitize_text

        clean_email = from_email.strip().lower()
        clean_msg = sanitize_text(" ".join(incoming_message.split()))[:200]
        clean_goal = sanitize_text(reply_goal.strip())
        subject = "Re: Quick Website & Brand Discussion"
        body = (
            f"Hi,\n\n"
            f"Thanks for reaching out regarding \"{clean_msg[:100]}\".\n"
            f"{clean_goal}\n\n"
            f"Let me know what time works best for a quick 10-minute call.\n\n"
            f"Best regards,\n{sanitize_text(sender_name)}"
        )
        queue = self._load_json_dict(self.queue_file)
        draft_id = self._stable_id("REP", f"{clean_email}|{clean_goal}")
        draft = {
            "draft_id": draft_id,
            "kind": "client_reply",
            "to_email": clean_email,
            "subject": subject,
            "body": body,
            "founder_approved": False,
            "status": "PENDING_FOUNDER_APPROVAL",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        queue[draft_id] = draft
        _atomic_write_json(self.queue_file, queue)
        return draft

    def approve_and_send_draft(
        self,
        draft_id: str,
        *,
        founder_approved: bool,
        max_daily_sends: int = DEFAULT_DAILY_SEND_CAP,
        smtp_sender: Optional[Any] = None,
        environ: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Send an explicitly founder-approved draft within the daily send cap.
        Fails closed if unapproved, daily cap exceeded, or SMTP credentials missing.
        """
        if founder_approved is not True:
            raise PermissionError("External email sending blocked: explicit founder_approved=True required.")

        with self._lock, cross_process_file_lock(self.lock_file):
            queue = self._load_json_dict(self.queue_file)
            if draft_id not in queue:
                raise KeyError(f"Outreach draft '{draft_id}' not found.")
            draft = queue[draft_id]

            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            ledger = self._load_json_dict(self.ledger_file)
            sent_today = int(ledger.get(today, 0))
            if sent_today >= int(max_daily_sends):
                raise RuntimeError(f"Daily cold-email cap reached ({sent_today}/{max_daily_sends}); refusing additional send.")

            draft["founder_approved"] = True
            if smtp_sender is not None:
                smtp_sender(to_email=draft["to_email"], subject=draft["subject"], body=draft["body"])
            else:
                env = environ if environ is not None else os.environ
                host = str(env.get("MILO_SMTP_HOST") or "").strip()
                user = str(env.get("MILO_SMTP_USER") or "").strip()
                pwd = str(env.get("MILO_SMTP_PASS") or "").strip()
                port = int(env.get("MILO_SMTP_PORT") or 587)
                if not (host and user and pwd) and environ is None:
                    try:
                        from ..security.local_credential_store import LocalCredentialStore
                        mc = LocalCredentialStore(self.ws).get_mail_config(include_secret=True)
                        if mc.get("configured") and mc.get("smtp_pass"):
                            host = str(mc.get("smtp_host") or "smtp.gmail.com")
                            user = str(mc.get("email") or "")
                            pwd = str(mc.get("smtp_pass") or "")
                            port = int(mc.get("smtp_port") or 587)
                    except Exception:
                        pass
                if not (host and user and pwd):
                    draft["status"] = "APPROVED_AWAITING_SMTP_CONFIG"
                    queue[draft_id] = draft
                    _atomic_write_json(self.queue_file, queue)
                    return {
                        "status": "APPROVED_AWAITING_SMTP_CONFIG",
                        "draft_id": draft_id,
                        "sent": False,
                        "sent_today": sent_today,
                        "daily_cap": max_daily_sends,
                    }
                import smtplib
                from email.message import EmailMessage

                msg = EmailMessage()
                msg["From"] = user
                msg["To"] = draft["to_email"]
                msg["Subject"] = draft["subject"]
                msg.set_content(draft["body"])
                with smtplib.SMTP(host, port, timeout=15) as server:
                    server.starttls()
                    server.login(user, pwd)
                    server.send_message(msg)

            draft["status"] = "SENT"
            draft["sent_at"] = datetime.now(timezone.utc).isoformat()
            queue[draft_id] = draft
            _atomic_write_json(self.queue_file, queue)

            ledger[today] = sent_today + 1
            _atomic_write_json(self.ledger_file, ledger)
            return {
                "status": "SENT",
                "draft_id": draft_id,
                "sent": True,
                "sent_today": sent_today + 1,
                "daily_cap": max_daily_sends,
            }

    def get_status(self) -> Dict[str, Any]:
        leads = self._load_json_dict(self.leads_file)
        queue = self._load_json_dict(self.queue_file)
        ledger = self._load_json_dict(self.ledger_file)
        shortlist = self._load_json_dict(self.shortlist_file)
        prospects = self._load_json_dict(self.prospects_file)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        pending = [d for d in queue.values() if d.get("status") == "PENDING_FOUNDER_APPROVAL"]
        sent_drafts = [d for d in queue.values() if d.get("status") == "SENT"][-10:]
        shortlisted_enriched: List[Dict[str, Any]] = []
        for item in list(shortlist.values())[:12]:
            rec = dict(item)
            rd = queue.get(rec.get("reply_draft_id")) or {}
            rec.setdefault("reply_draft_body", rd.get("body", ""))
            rec["reply_draft_status"] = rd.get("status", "PENDING_FOUNDER_APPROVAL")
            shortlisted_enriched.append(rec)
        return {
            "leads_count": len(leads),
            "prospects_discovered_count": len(prospects),
            "shortlisted_count": len(shortlist),
            "pending_drafts_count": len(pending),
            "total_drafts_count": len(queue),
            "sent_today": int(ledger.get(today, 0)),
            "daily_cap": self.DEFAULT_DAILY_SEND_CAP,
            "pending_drafts": pending[:8],
            "sent_drafts": list(reversed(sent_drafts)),
            "shortlisted": shortlisted_enriched,
        }

    def dismiss_draft(self, draft_id: str) -> Dict[str, Any]:
        """Remove an unwanted queued draft from the outreach queue."""
        with self._lock, cross_process_file_lock(self.lock_file):
            queue = self._load_json_dict(self.queue_file)
            if draft_id not in queue:
                raise KeyError(f"Draft '{draft_id}' not found.")
            removed = queue.pop(draft_id)
            _atomic_write_json(self.queue_file, queue)
        return {"deleted": draft_id, "to_email": removed.get("to_email", "")}

    def discover_website_prospects(
        self,
        *,
        niche: str,
        region: str = "local",
        scope: str = "local",
        limit: int = 6,
        search_fn: Optional[Any] = None,
        fetch_fn: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Search public web/Google-style listings ($0.00 DuckDuckGo HTML or injected search_fn)
        for local/national/international businesses lacking a dedicated website or with weak/broken sites.
        Never fabricates emails or revenue.
        """
        import re as _re
        import urllib.parse
        import urllib.request

        clean_niche = " ".join(str(niche or "local businesses").split()).strip()
        clean_region = " ".join(str(region or "local").split()).strip()
        query = f"{clean_niche} {clean_region}".strip()

        def _default_search(q: str, max_results: int) -> List[Dict[str, str]]:
            from ..operator.full_laptop_controller import FullLaptopController
            import requests

            items: List[Dict[str, str]] = []
            seen_keys: set[str] = set()
            noise_hosts = ("wikipedia.org", "merriam-webster.com", "cambridge.org", "tripadvisor.", "nic.in", "mptourism.com")

            # 1. Real local physical businesses via OpenStreetMap Nominatim (free, $0.00, no CAPTCHA)
            nom_terms = []
            low_niche = clean_niche.lower()
            for kw in ("clothing", "fashion", "apparel", "namkeen", "sweets", "snacks", "bakery", "jewellery", "handicraft", "boutique", "furniture", "electronics", "cafe", "restaurant", "clinic", "store", "shop"):
                if kw in low_niche and kw not in nom_terms:
                    nom_terms.append(kw)
            if not nom_terms:
                nom_terms = ["clothing", "bakery", "boutique", "store"]
            skip_medical = not any(m in low_niche for m in ("medical", "clinic", "dental", "doctor", "pharmacy", "hospital"))
            for term in nom_terms[:3]:
                if len(items) >= max_results:
                    break
                try:
                    nom_q = f"{term} {clean_region}" if clean_region.lower() not in ("local", "global", "worldwide") else term
                    nr = requests.get(
                        "https://nominatim.openstreetmap.org/search",
                        params={"q": nom_q, "format": "json", "extratags": 1, "limit": min(15, max_results)},
                        headers={"User-Agent": "MILO-Outreach-Discovery/1.0"},
                        timeout=6.0,
                    )
                    if nr.status_code == 200:
                        for row in nr.json():
                            disp = str(row.get("display_name") or "").strip()
                            cname = disp.split(",")[0].strip()
                            low_c = f"{cname} {disp}".lower()
                            if skip_medical and any(bad in low_c for bad in ("medical", "pharmacy", "chemist", "photocopy", "photo copy", "mutton")):
                                continue
                            if not cname or cname.lower() in seen_keys:
                                continue
                            seen_keys.add(cname.lower())
                            extra = row.get("extratags") or {}
                            site = str(extra.get("website") or extra.get("contact:website") or "").strip()
                            em = str(extra.get("email") or extra.get("contact:email") or "").strip()
                            ph = str(extra.get("phone") or extra.get("contact:phone") or "").strip()
                            items.append({
                                "title": cname[:100],
                                "url": site,
                                "snippet": f"{disp[:160]} {em} {ph}".strip(),
                                "address": disp[:180],
                                "phone": ph[:40],
                                "osm_email": em,
                                "source": "osm_nominatim",
                            })
                            if len(items) >= max_results:
                                break
                except Exception:
                    continue

            # 2. Email-rich public web listings (Bing/DDG) filtering encyclopedias/travel portals
            if len(items) < max_results:
                web_queries = [
                    f"{clean_niche} {'' if clean_region.lower() in ('local', 'global', 'worldwide') else clean_region} contact email".strip(),
                    q,
                ]
                for wq in web_queries:
                    if len(items) >= max_results:
                        break
                    res = FullLaptopController(self.ws).search_web(wq, max_results=min(20, max_results + 6))
                    for it in res.get("results") or []:
                        u_low = str(it.get("url") or "").lower()
                        t_low = str(it.get("title") or "").strip().lower()
                        if any(nh in u_low for nh in noise_hosts):
                            continue
                        if t_low in seen_keys:
                            continue
                        seen_keys.add(t_low)
                        items.append(it)
                        if len(items) >= max_results:
                            break
            return items

        def _default_fetch(url: str) -> Dict[str, Any]:
            from ..operator.full_laptop_controller import FullLaptopController
            try:
                safe_u = FullLaptopController._validate_public_url(url)
                req = urllib.request.Request(safe_u, headers={"User-Agent": "Mozilla/5.0 MILO-Audit/1.0"})
                with urllib.request.urlopen(req, timeout=4) as resp:
                    FullLaptopController._validate_public_url(str(resp.geturl()))
                    body = resp.read(32768).decode("utf-8", errors="ignore")
                    return {"status": int(resp.status), "url": str(resp.geturl()), "html": body, "error": ""}
            except Exception as exc:
                return {"status": 0, "url": url, "html": "", "error": str(exc)[:120]}

        searcher = search_fn or _default_search
        fetcher = fetch_fn or _default_fetch
        cap_limit = max(1, min(int(limit), 30))
        raw_results = searcher(query, cap_limit)

        directory_hosts = (
            "facebook.com", "instagram.com", "justdial.com", "indiamart.com",
            "sulekha.com", "yelp.com", "yellowpages.com", "linkedin.com", "google.com",
        )
        email_re = _re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")

        with self._lock, cross_process_file_lock(self.lock_file):
            prospects_store = self._load_json_dict(self.prospects_file)
            discovered: List[Dict[str, Any]] = []
            email_leads_to_register: List[Dict[str, Any]] = []

            for item in raw_results[:cap_limit]:
                title = str(item.get("title") or "").strip()
                url = str(item.get("url") or "").strip()
                snippet = str(item.get("snippet") or "").strip()
                phone = str(item.get("phone") or "").strip()
                address = str(item.get("address") or "").strip()
                if not title and not url:
                    continue
                parsed = urllib.parse.urlparse(url) if url else urllib.parse.urlparse("")
                host = (parsed.netloc or "").lower().lstrip("www.")
                is_directory_only = (not host) or any(d in host for d in directory_hosts)

                site_gap = "NO_WEBSITE" if is_directory_only else "NEEDS_AUDIT"
                found_emails: List[str] = []
                audit_notes: List[str] = []
                if item.get("osm_email"):
                    osm_e = str(item["osm_email"]).strip().lower()
                    if email_re.fullmatch(osm_e):
                        found_emails.append(osm_e)

                if is_directory_only:
                    audit_notes.append(
                        "Local business listing has no dedicated website"
                        if not url
                        else "Listed only on directory/social profile; no dedicated website found"
                    )
                else:
                    fetched = fetcher(url)
                    html = str(fetched.get("html") or "")
                    status_code = int(fetched.get("status") or 0)
                    if status_code == 0 or status_code >= 400:
                        site_gap = "BROKEN_WEBSITE"
                        audit_notes.append(f"Website unreachable or returning HTTP {status_code or 'error'}")
                    else:
                        low_html = html.lower()
                        if not str(fetched.get("url") or url).startswith("https://"):
                            audit_notes.append("Missing HTTPS")
                        if "viewport" not in low_html:
                            audit_notes.append("Not mobile-responsive (missing viewport meta)")
                        if "<meta name=\"description\"" not in low_html and "<meta name='description'" not in low_html:
                            audit_notes.append("Missing SEO meta description / Google indexing tags")
                        if audit_notes:
                            site_gap = "WEAK_OR_UNOPTIMIZED_SITE"
                    for em in email_re.findall(html + " " + snippet):
                        em_low = em.lower()
                        if _is_usable_email(em_low) and em_low not in found_emails:
                            found_emails.append(em_low)
                    if not found_emails and html:
                        m_contact = _re.search(r"""href=["']([^"']*(?:contact|about|reach)[^"']*)["']""", html, _re.IGNORECASE)
                        if m_contact:
                            contact_url = urllib.parse.urljoin(str(fetched.get("url") or url), m_contact.group(1))
                            if urllib.parse.urlparse(contact_url).netloc.lower().lstrip("www.") == host:
                                sub_f = fetcher(contact_url)
                                for em in email_re.findall(str(sub_f.get("html") or "")):
                                    em_low = em.lower()
                                    if _is_usable_email(em_low) and em_low not in found_emails:
                                        found_emails.append(em_low)

                for em in email_re.findall(snippet):
                    em_low = em.lower()
                    if _is_usable_email(em_low) and em_low not in found_emails:
                        found_emails.append(em_low)

                fit_score = 90 if site_gap == "NO_WEBSITE" else (82 if site_gap == "BROKEN_WEBSITE" else 74)
                pid = self._stable_id("PROS", f"{title.lower()}|{url.lower()}")
                rec = {
                    "prospect_id": pid,
                    "company": title[:90] or host or "Local Business",
                    "niche": clean_niche,
                    "region": clean_region,
                    "scope": scope,
                    "url": url,
                    "phone": phone,
                    "address": address,
                    "site_gap": site_gap,
                    "audit_notes": audit_notes,
                    "public_emails": found_emails[:3],
                    "fit_score": fit_score,
                    "discovered_at": datetime.now(timezone.utc).isoformat(),
                }
                prospects_store[pid] = rec
                discovered.append(rec)
                for em in found_emails[:1]:
                    email_leads_to_register.append({
                        "company": rec["company"],
                        "email": em,
                        "niche": clean_niche,
                        "website": "" if is_directory_only else url,
                        "verified_contact": True,
                        "source": f"web_discovery:{scope}",
                    })

            _atomic_write_json(self.prospects_file, prospects_store)
            csv_path = assert_dev_path_contained(self.ws / "data" / "business" / "outreach_prospects.csv", self.ws)
            if discovered:
                import csv
                import io
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(["prospect_id", "company", "region", "niche", "site_gap", "emails", "phone", "url", "address", "fit_score"])
                for r in prospects_store.values():
                    w.writerow([
                        r.get("prospect_id", ""),
                        r.get("company", ""),
                        r.get("region", ""),
                        r.get("niche", ""),
                        r.get("site_gap", ""),
                        "; ".join(r.get("public_emails") or []),
                        r.get("phone", ""),
                        r.get("url", ""),
                        r.get("address", ""),
                        r.get("fit_score", 0),
                    ])
                csv_path.parent.mkdir(parents=True, exist_ok=True)
                csv_path.write_text(buf.getvalue(), encoding="utf-8")
            reg = self._register_leads_unlocked(email_leads_to_register) if email_leads_to_register else {"added": 0, "total_leads": len(self._load_json_dict(self.leads_file))}
        return {
            "query": query,
            "region": clean_region,
            "scope": scope,
            "discovered_count": len(discovered),
            "emails_found_count": len(email_leads_to_register),
            "leads_added": reg["added"],
            "csv_export_path": "data/business/outreach_prospects.csv" if discovered else "",
            "prospects": discovered,
        }

    def draft_website_pitch(
        self,
        *,
        company: str,
        email: str,
        region: str = "",
        site_gap: str = "NO_WEBSITE",
        focus: str = "e-commerce & brand showcase website",
        sender_name: str = "Daksh",
    ) -> Dict[str, Any]:
        """Draft a region-tailored freelance web design, hosting, domain & Google SEO pitch (pending approval)."""
        from ..antigravity import sanitize_text

        clean_email = email.strip().lower()
        clean_company = sanitize_text(company.strip() or "Team")
        clean_region = sanitize_text(region.strip())
        region_tag = f" in {clean_region}" if clean_region else ""

        if site_gap.upper() in ("NO_WEBSITE", "NO_SITE"):
            hook = (
                f"While looking up businesses{region_tag}, I noticed {clean_company} doesn't have a dedicated website yet "
                f"where customers can explore your brand or order online."
            )
            subject = f"Website + Google visibility idea for {clean_company}"
        else:
            hook = (
                f"While reviewing {clean_company}'s online presence{region_tag}, I noticed your current site has "
                f"mobile/Google indexing issues that may be costing you local & online customers."
            )
            subject = f"Quick fix for {clean_company}'s website & Google ranking"

        body = (
            f"Hi {clean_company} team,\n\n"
            f"{hook}\n\n"
            f"I build fast, modern {sanitize_text(focus)} solutions end-to-end — including custom design, "
            f"domain setup, reliable hosting, Google indexing, and local SEO optimization so new customers find you first.\n\n"
            f"If you'd like, I can share a quick 2-minute concept tailored to {clean_company}. "
            f"Would a short 10-minute call this week work?\n\n"
            f"Best regards,\n{sanitize_text(sender_name)}"
        )

        with self._lock, cross_process_file_lock(self.lock_file):
            self._register_leads_unlocked([{"company": clean_company, "email": clean_email, "niche": "website_client", "source": "website_pitch"}])
            queue = self._load_json_dict(self.queue_file)
            draft_id = self._stable_id("OUT", f"{clean_email}|{subject}")
            draft = {
                "draft_id": draft_id,
                "kind": "website_pitch",
                "to_email": clean_email,
                "company": clean_company,
                "region": clean_region,
                "site_gap": site_gap,
                "subject": subject,
                "body": body,
                "founder_approved": False,
                "status": "PENDING_FOUNDER_APPROVAL",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            queue[draft_id] = draft
            _atomic_write_json(self.queue_file, queue)
        return draft

    def triage_prospect_reply(
        self,
        *,
        from_email: str,
        incoming_message: str,
        company: str = "",
        region: str = "",
        sender_name: str = "Daksh",
    ) -> Dict[str, Any]:
        """
        Classify a prospect's email reply:
        - Negative -> DO_NOT_CONTACT
        - Questions / Warm / Call-ready -> draft persuasive reply proposing a call/Meet + SHORTLIST for founder!
        """
        clean_email = from_email.strip().lower()
        low = str(incoming_message or "").lower()

        with self._lock, cross_process_file_lock(self.lock_file):
            leads = self._load_json_dict(self.leads_file)
            comp = company or str((leads.get(clean_email) or {}).get("company") or clean_email.split("@")[0])

            if any(w in low for w in ("not interested", "unsubscribe", "stop emailing", "no thanks", "remove me")):
                return {
                    "from_email": clean_email,
                    "company": comp,
                    "classification": "DO_NOT_CONTACT",
                    "shortlisted": False,
                    "reply_draft": None,
                }

            is_question = any(w in low for w in ("price", "cost", "how much", "timeline", "portfolio", "work", "details", "demo"))
            goal = (
                "We handle design, domain, hosting, and Google SEO end-to-end with flexible starter packages for e-commerce and brand sites. "
                "Happy to walk you through 2–3 examples and exact pricing on a quick 10-min call or Google Meet — what slot works tomorrow?"
                if is_question
                else "Great to hear you're open to exploring this! I'd love to book a quick 10-minute Google Meet or call to understand your goals and share a tailored plan. What time works best for you?"
            )
            draft = self._draft_reply_unlocked(from_email=clean_email, incoming_message=incoming_message, reply_goal=goal, sender_name=sender_name)

            shortlist = self._load_json_dict(self.shortlist_file)
            shortlist[clean_email] = {
                "email": clean_email,
                "company": comp,
                "region": region,
                "classification": "HOT_QUESTION" if is_question else "INTERESTED_MEET_READY",
                "last_message": str(incoming_message)[:240],
                "reply_draft_id": draft["draft_id"],
                "reply_draft_body": draft["body"],
                "shortlisted_at": datetime.now(timezone.utc).isoformat(),
            }
            _atomic_write_json(self.shortlist_file, shortlist)
            return {
                "from_email": clean_email,
                "company": comp,
                "classification": shortlist[clean_email]["classification"],
                "shortlisted": True,
                "reply_draft": draft,
            }

    def get_shortlisted_leads(self) -> List[Dict[str, Any]]:
        return list(self._load_json_dict(self.shortlist_file).values())
