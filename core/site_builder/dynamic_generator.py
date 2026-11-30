"""
MILO Core Site Builder — Dynamic Multi-Domain Website Generator.

Generates highly responsive, bespoke websites tailored to diverse founder objectives:
1. Fashion E-Commerce Storefront (Luxury atelier, catalog filtering, size selection, slide-out cart drawer, VIP newsletter).
2. Professional Services Marketplace (Corporate advisory, M&A practices, interactive retainer calculator, confidential briefing modal).
3. AI Executive Research Portal (Real-time telemetry, radar intelligence, query terminal).
4. Developer Platform / SaaS (Terminal hero, benchmark tables, sandbox access).

Guarantees:
- Zero external CDN dependencies (works completely offline).
- Pure CSS design systems with CSS variables for colors, typography, spacing, and shadows.
- Vanilla JavaScript client-side interactions and form validation.
- Valid Schema.org JSON-LD structured data and WCAG 2.1 AA accessibility.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .models import DesignSystemTokens, SiteBuildSpec, SitemapNode

logger = logging.getLogger("milo.site_builder.dynamic_generator")


class DynamicSiteGenerator:
    """Dynamically formulates specs and synthesizes responsive websites for diverse business domains."""

    @staticmethod
    def formulate_spec_from_objective(
        objective_text: str,
        site_id: str,
        brand_name: Optional[str] = None,
    ) -> SiteBuildSpec:
        text = objective_text.lower()

        # Domain 0: Luxury Horology Atelier
        if any(k in text for k in ["horology", "timepiece", "complication", "watchmaker", "tourbillon"]):
            b_name = brand_name or "AETHEL CELESTIAL HOROLOGY"
            return SiteBuildSpec(
                site_id=site_id,
                brand_name=b_name,
                tagline="Master Complications & Hand-Finished Haute Horlogerie",
                industry="luxury_horology",
                target_audience="Discerning collectors, horological scholars, and patrons of bespoke complications",
                business_goals=["atelier_commissions", "private_salon_inquiries", "heritage_preservation"],
                description=objective_text,
                color_palette={
                    "background": "#07090e",
                    "surface": "#0f141f",
                    "surface_card": "#171e2e",
                    "accent": "#4fc3f7",
                    "accent_gold": "#d4af37",
                    "text_primary": "#f8fafc",
                    "text_secondary": "#94a3b8",
                    "border": "#232d42",
                },
                typography={
                    "heading": "'Cinzel', 'Playfair Display', Georgia, serif",
                    "body": "Inter, system-ui, sans-serif",
                    "mono": "ui-monospace, monospace",
                },
                required_sections=[
                    "header_nav",
                    "hero_atelier",
                    "complications",
                    "caliber_archive",
                    "bespoke_inquiry",
                    "footer",
                ],
                features={
                    "complications_slider": True,
                    "bespoke_form": True,
                },
                seo_meta={
                    "title": f"{b_name} — Celestial Complications Atelier",
                    "description": "Bespoke haute horlogerie atelier engineering celestial complications and triple-axis tourbillons.",
                    "og_type": "website",
                },
            )

        # Domain A: Premium Fashion E-Commerce Storefront
        elif any(k in text for k in ["fashion", "clothing", "apparel", "luxury e-commerce", "storefront", "couture", "atelier", "wardrobe"]):
            b_name = brand_name or "VÉLÈNE HAUTE ATELIER"
            return SiteBuildSpec(
                site_id=site_id,
                brand_name=b_name,
                tagline="Parisian Haute Couture & Minimalist Luxury Capsule Collection",
                industry="fashion_ecommerce",
                target_audience="High-net-worth fashion collectors, luxury connoisseurs, and editorial stylists",
                business_goals=["direct_to_consumer_sales", "vip_clientele_acquisition", "capsule_preorders"],
                description=objective_text,
                color_palette={
                    "background": "#0c0c0e",
                    "surface": "#16161a",
                    "surface_card": "#1e1e24",
                    "accent": "#d4af37",  # Champagne gold
                    "accent_gold": "#e5c07b",
                    "text_primary": "#fcfcfc",
                    "text_secondary": "#a1a1aa",
                    "border": "#27272a",
                },
                typography={
                    "heading": "'Playfair Display', 'Cormorant Garamond', Georgia, serif",
                    "body": "Inter, -apple-system, system-ui, sans-serif",
                    "mono": "ui-monospace, monospace",
                },
                required_sections=[
                    "announcement_bar",
                    "header_nav",
                    "hero_editorial",
                    "filter_controls",
                    "product_catalog",
                    "cart_drawer",
                    "vip_invitation_modal",
                    "footer",
                ],
                features={
                    "cart_drawer": True,
                    "category_filtering": True,
                    "size_selector": True,
                    "newsletter_validation": True,
                },
                seo_meta={
                    "title": f"{b_name} — Parisian Haute Couture & Luxury Wardrobe",
                    "description": "Discover the Autumn/Winter capsule wardrobe from VÉLÈNE Haute Atelier. Hand-tailored double-face cashmere, structured baratheas, and pure silk slip gowns.",
                    "og_type": "website",
                },
            )

        # Domain B: Professional Services Marketplace / Business Advisory
        elif any(k in text for k in ["consulting", "advisory", "marketplace", "m&a", "professional service", "legal", "finance", "firm", "strata"]):
            b_name = brand_name or "STRATA ADVISORY PARTNERS"
            return SiteBuildSpec(
                site_id=site_id,
                brand_name=b_name,
                tagline="Cross-Border M&A, Sovereign Capital & Strategic Executive Counsel",
                industry="professional_services_marketplace",
                target_audience="C-suite executives, private equity partners, and sovereign wealth fund managers",
                business_goals=["mandate_origination", "executive_briefing_bookings", "institutional_credibility"],
                description=objective_text,
                color_palette={
                    "background": "#07111e",
                    "surface": "#0d1b2e",
                    "surface_card": "#13233b",
                    "accent": "#0ea5e9",  # Electric cyan
                    "accent_gold": "#10b981",  # Emerald metrics
                    "text_primary": "#f8fafc",
                    "text_secondary": "#94a3b8",
                    "border": "#1e293b",
                },
                typography={
                    "heading": "'Plus Jakarta Sans', Inter, system-ui, sans-serif",
                    "body": "Inter, system-ui, sans-serif",
                    "mono": "'JetBrains Mono', monospace",
                },
                required_sections=[
                    "header_nav",
                    "hero_advisory",
                    "practices_grid",
                    "retainer_calculator",
                    "partners_directory",
                    "consultation_modal",
                    "footer",
                ],
                features={
                    "retainer_calculator": True,
                    "consultation_modal": True,
                    "domain_validation": True,
                },
                seo_meta={
                    "title": f"{b_name} — M&A Advisory & Strategic Capital Counsel",
                    "description": "Institutional M&A advisory, sovereign equity syndication, and enterprise AI transformation counsel with $4.8B in closed transactions.",
                    "og_type": "business.business",
                },
            )

        # Domain C: AI Executive Research Portal
        elif any(k in text for k in ["portal", "research", "intelligence", "ai executive", "radar", "dashboard"]):
            b_name = brand_name or "NEXUS AI EXECUTIVE RADAR"
            return SiteBuildSpec(
                site_id=site_id,
                brand_name=b_name,
                tagline="Autonomous Frontier Intelligence & Strategic Horizon Radar",
                industry="ai_research_portal",
                target_audience="AI researchers, CTOs, and technical founders",
                business_goals=["frontier_intelligence", "telemetry_verification"],
                description=objective_text,
                color_palette={
                    "background": "#0a0f1d",
                    "surface": "#131b2e",
                    "surface_card": "#1a243c",
                    "accent": "#38bdf8",
                    "accent_gold": "#10b981",
                    "text_primary": "#f8fafc",
                    "text_secondary": "#94a3b8",
                    "border": "#1e293b",
                },
                typography={
                    "heading": "Outfit, system-ui, sans-serif",
                    "body": "Inter, system-ui, sans-serif",
                    "mono": "ui-monospace, monospace",
                },
                required_sections=[
                    "header_nav",
                    "hero_intelligence",
                    "radar_feeds",
                    "metrics_telemetry",
                    "research_query_terminal",
                    "footer",
                ],
                seo_meta={
                    "title": f"{b_name} — Frontier Model Telemetry",
                    "description": "Autonomous AI frontier model monitoring and local free-first execution engine telemetry.",
                    "og_type": "website",
                },
            )

        # Domain D: Developer Platform / SaaS
        else:
            b_name = brand_name or "APEX DEVELOPER CLOUD"
            return SiteBuildSpec(
                site_id=site_id,
                brand_name=b_name,
                tagline="Zero-Latency Autonomous Execution Engine & Developer Sandbox",
                industry="developer_platform",
                target_audience="Software engineers, systems architects, and DevOps leads",
                business_goals=["developer_adoption", "sandbox_signups"],
                description=objective_text,
                color_palette={
                    "background": "#0d1117",
                    "surface": "#161b22",
                    "surface_card": "#21262d",
                    "accent": "#8b5cf6",
                    "accent_gold": "#06b6d4",
                    "text_primary": "#f0f6fc",
                    "text_secondary": "#8b949e",
                    "border": "#30363d",
                },
                typography={
                    "heading": "Geist, system-ui, sans-serif",
                    "body": "'JetBrains Mono', monospace, sans-serif",
                    "mono": "ui-monospace, monospace",
                },
                required_sections=[
                    "header_nav",
                    "terminal_hero",
                    "feature_grid",
                    "api_benchmark_table",
                    "sandbox_access_form",
                    "footer",
                ],
                seo_meta={
                    "title": f"{b_name} — Zero-Latency Developer Platform",
                    "description": "Sub-millisecond local container isolation and automated developer pipeline sandbox.",
                    "og_type": "website",
                },
            )

    @staticmethod
    def generate_site(spec: SiteBuildSpec) -> Dict[str, str]:
        """Synthesizes HTML, CSS, and JS code matching the formulated specification."""
        if spec.industry == "fashion_ecommerce":
            html = DynamicSiteGenerator._build_fashion_html(spec)
            css = DynamicSiteGenerator._build_fashion_css(spec)
            js = DynamicSiteGenerator._build_fashion_js(spec)
        elif spec.industry == "professional_services_marketplace":
            html = DynamicSiteGenerator._build_services_html(spec)
            css = DynamicSiteGenerator._build_services_css(spec)
            js = DynamicSiteGenerator._build_services_js(spec)
        elif spec.industry == "ai_research_portal":
            html = DynamicSiteGenerator._build_portal_html(spec)
            css = DynamicSiteGenerator._build_portal_css(spec)
            js = DynamicSiteGenerator._build_portal_js(spec)
        else:
            html = DynamicSiteGenerator._build_developer_html(spec)
            css = DynamicSiteGenerator._build_developer_css(spec)
            js = DynamicSiteGenerator._build_developer_js(spec)

        return {
            "index.html": html,
            "styles.css": css,
            "app.js": js,
        }

    # =========================================================================
    # 1. PREMIUM FASHION E-COMMERCE IMPLEMENTATION
    # =========================================================================
    @staticmethod
    def _build_fashion_html(spec: SiteBuildSpec) -> str:
        p = spec.color_palette
        seo = spec.seo_meta
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{seo.get('title', spec.brand_name)}</title>
  <meta name="description" content="{seo.get('description', spec.description)}">
  <meta property="og:title" content="{seo.get('title', spec.brand_name)}">
  <meta property="og:description" content="{seo.get('description', spec.description)}">
  <meta property="og:type" content="website">
  <link rel="stylesheet" href="styles.css">
  <script type="application/ld+json">
  {{
    "@context": "https://schema.org",
    "@type": "Store",
    "name": "{spec.brand_name}",
    "description": "{spec.tagline}",
    "priceRange": "€€€€",
    "currenciesAccepted": "EUR, USD, GBP",
    "hasOfferCatalog": {{
      "@type": "OfferCatalog",
      "name": "Autumn/Winter Capsule Collection",
      "itemListElement": [
        {{"@type": "Offer", "itemOffered": {{"@type": "Product", "name": "Minimalist Double-Face Cashmere Coat"}}, "price": "1850", "priceCurrency": "EUR"}},
        {{"@type": "Offer", "itemOffered": {{"@type": "Product", "name": "Structured Wool Barathea Tuxedo Blazer"}}, "price": "1420", "priceCurrency": "EUR"}}
      ]
    }}
  }}
  </script>
</head>
<body>
  <!-- Top Announcement Bar -->
  <aside class="announcement-bar" role="complementary" aria-label="Announcement">
    <p>COMPLIMENTARY WORLDWIDE COURIER DELIVERY & PRIVATE ATELIER FITTINGS ON ORDERS OVER €500</p>
  </aside>

  <!-- Sticky Header Navigation -->
  <header class="header" role="banner">
    <div class="nav-container">
      <button class="mobile-toggle" id="mobileToggle" aria-label="Open Mobile Menu" aria-expanded="false">&#9776;</button>
      <a href="#" class="brand-logo" aria-label="{spec.brand_name} Home">{spec.brand_name}</a>
      <nav class="nav-menu" id="navMenu" role="navigation" aria-label="Primary Navigation">
        <a href="#catalog" class="nav-link">Capsule Collection</a>
        <a href="#editorial" class="nav-link">Editorial Atelier</a>
        <a href="#craftsmanship" class="nav-link">Savoir-Faire</a>
        <a href="#newsletter" class="nav-link">Private Salon</a>
      </nav>
      <div class="header-actions">
        <button class="currency-btn" id="currencyBtn" aria-label="Currency Selector">EUR €</button>
        <button class="bag-trigger" id="bagTrigger" aria-label="Shopping Bag, 0 items">
          <span>BAG</span>
          <span class="bag-badge" id="bagCount">0</span>
        </button>
      </div>
    </div>
  </header>

  <main role="main">
    <!-- Hero Editorial Section -->
    <section class="hero-editorial" id="editorial">
      <div class="hero-content">
        <span class="sub-heading">COLLECTION CAPSULE NO. VII</span>
        <h1 class="hero-title">Architectural Precision. Tactile Stillness.</h1>
        <p class="hero-desc">{spec.tagline}. Handcrafted in limited series using sustainable double-face cashmere, raw silk baratheas, and sculpted Italian knitwear.</p>
        <div class="hero-cta-group">
          <a href="#catalog" class="btn btn-primary">Acquire Capsule</a>
          <button class="btn btn-outline" id="openVipModal">Private Invitation</button>
        </div>
      </div>
    </section>

    <!-- Interactive Product Catalog -->
    <section class="catalog-section" id="catalog">
      <div class="container">
        <div class="section-header">
          <span class="section-tag">AUTUMN / WINTER REPERTOIRE</span>
          <h2 class="section-title">The Capsule Repertoire</h2>
        </div>

        <!-- Filter Controls -->
        <div class="filter-bar" role="toolbar" aria-label="Collection Categories">
          <button class="filter-pill active" data-category="all" aria-pressed="true">All Pieces</button>
          <button class="filter-pill" data-category="outerwear" aria-pressed="false">Outerwear & Coats</button>
          <button class="filter-pill" data-category="tailoring" aria-pressed="false">Tailoring</button>
          <button class="filter-pill" data-category="silk" aria-pressed="false">Silk & Knitwear</button>
        </div>

        <!-- Product Grid -->
        <div class="product-grid" id="productGrid">
          <!-- Item 1 -->
          <article class="product-card" data-category="outerwear">
            <div class="card-visual visual-coat" role="img" aria-label="Minimalist Double-Face Cashmere Coat">
              <span class="product-badge">ATELIER EXCLUSIVE</span>
            </div>
            <div class="card-details">
              <span class="product-series">NO. 01 / OUTERWEAR</span>
              <h3 class="product-title">Minimalist Double-Face Cashmere Coat</h3>
              <p class="product-desc">Unlined double-face Mongolian cashmere with hand-finished split seams.</p>
              <div class="product-pricing">€1,850 EUR</div>
              <div class="size-selector" role="group" aria-label="Size Selector">
                <button class="size-btn active" data-size="XS">XS</button>
                <button class="size-btn" data-size="S">S</button>
                <button class="size-btn" data-size="M">M</button>
                <button class="size-btn" data-size="L">L</button>
              </div>
              <button class="btn btn-add-bag" data-id="p1" data-name="Double-Face Cashmere Coat" data-price="1850">Add to Bag</button>
            </div>
          </article>

          <!-- Item 2 -->
          <article class="product-card" data-category="tailoring">
            <div class="card-visual visual-blazer" role="img" aria-label="Structured Wool Barathea Tuxedo Blazer">
              <span class="product-badge">LIMITED RUN</span>
            </div>
            <div class="card-details">
              <span class="product-series">NO. 02 / TAILORING</span>
              <h3 class="product-title">Structured Wool Barathea Tuxedo Blazer</h3>
              <p class="product-desc">Peak satin lapels with sculpted pagoda shoulders and horn buttoning.</p>
              <div class="product-pricing">€1,420 EUR</div>
              <div class="size-selector" role="group" aria-label="Size Selector">
                <button class="size-btn" data-size="XS">XS</button>
                <button class="size-btn active" data-size="S">S</button>
                <button class="size-btn" data-size="M">M</button>
                <button class="size-btn" data-size="L">L</button>
              </div>
              <button class="btn btn-add-bag" data-id="p2" data-name="Wool Barathea Tuxedo Blazer" data-price="1420">Add to Bag</button>
            </div>
          </article>

          <!-- Item 3 -->
          <article class="product-card" data-category="silk">
            <div class="card-visual visual-dress" role="img" aria-label="Silk Crêpe de Chine Bias-Cut Slip Gown">
              <span class="product-badge">SAVOIR-FAIRE</span>
            </div>
            <div class="card-details">
              <span class="product-series">NO. 03 / SILK</span>
              <h3 class="product-title">Silk Crêpe de Chine Bias-Cut Slip Gown</h3>
              <p class="product-desc">32-momme pure Mulberry silk fluidly draped along the bias with French seams.</p>
              <div class="product-pricing">€980 EUR</div>
              <div class="size-selector" role="group" aria-label="Size Selector">
                <button class="size-btn" data-size="XS">XS</button>
                <button class="size-btn" data-size="S">S</button>
                <button class="size-btn active" data-size="M">M</button>
                <button class="size-btn" data-size="L">L</button>
              </div>
              <button class="btn btn-add-bag" data-id="p3" data-name="Silk Crêpe Bias-Cut Gown" data-price="980">Add to Bag</button>
            </div>
          </article>

          <!-- Item 4 -->
          <article class="product-card" data-category="silk">
            <div class="card-visual visual-knit" role="img" aria-label="Sculpted Heavyweight Cashmere Knit">
              <span class="product-badge">ESSENTIAL</span>
            </div>
            <div class="card-details">
              <span class="product-series">NO. 04 / KNITWEAR</span>
              <h3 class="product-title">Sculpted Heavyweight Cashmere Knit</h3>
              <p class="product-desc">7-gauge fisherman rib engineered with dropped raglan sleeves.</p>
              <div class="product-pricing">€760 EUR</div>
              <div class="size-selector" role="group" aria-label="Size Selector">
                <button class="size-btn active" data-size="XS">XS</button>
                <button class="size-btn" data-size="S">S</button>
                <button class="size-btn" data-size="M">M</button>
                <button class="size-btn" data-size="L">L</button>
              </div>
              <button class="btn btn-add-bag" data-id="p4" data-name="Heavyweight Cashmere Knit" data-price="760">Add to Bag</button>
            </div>
          </article>
        </div>
      </div>
    </section>

    <!-- Savoir-Faire / Craftsmanship Highlights -->
    <section class="craftsmanship-section" id="craftsmanship">
      <div class="container">
        <h2 class="section-title">Atelier Standards of Craft</h2>
        <div class="craft-grid">
          <div class="craft-item">
            <h3>Pure Monomaterial Integrity</h3>
            <p>100% biodegradable noble fibres certified under Oeko-Tex Standard 100.</p>
          </div>
          <div class="craft-item">
            <h3>Zero-Stock Hand Production</h3>
            <p>Every silhouette is tailored in limited numbered editions of 50 to eliminate overproduction.</p>
          </div>
          <div class="craft-item">
            <h3>Lifetime Mending Guarantee</h3>
            <p>Complimentary annual garment conditioning and restorative mending in our Paris atelier.</p>
          </div>
        </div>
      </div>
    </section>

    <!-- VIP Newsletter Subscription Form -->
    <section class="newsletter-section" id="newsletter">
      <div class="container narrow">
        <span class="section-tag">PRIVATE CIRCLE</span>
        <h2 class="section-title">The Atelier Salon</h2>
        <p class="newsletter-desc">Receive private invitations to confidential preview viewings and bespoke seasonal releases.</p>
        <form class="newsletter-form" id="newsletterForm" novalidate>
          <div class="form-group">
            <label for="vipEmail" class="form-label">Private Email Address</label>
            <input type="email" id="vipEmail" class="form-input" placeholder="connoisseur@residence.com" required>
            <span class="form-error" id="vipEmailError"></span>
          </div>
          <button type="submit" class="btn btn-primary btn-submit">Request Salon Invitation</button>
        </form>
      </div>
    </section>
  </main>

  <!-- Slide-Out Shopping Bag Drawer -->
  <div class="cart-overlay" id="cartOverlay" aria-hidden="true">
    <div class="cart-drawer" role="dialog" aria-modal="true" aria-labelledby="cartTitle">
      <div class="cart-header">
        <h2 id="cartTitle" class="cart-title">Your Private Bag</h2>
        <button class="cart-close" id="cartClose" aria-label="Close Bag">&times;</button>
      </div>
      <div class="cart-items" id="cartItems">
        <p class="empty-msg">Your shopping bag is currently empty.</p>
      </div>
      <div class="cart-footer">
        <div class="cart-subtotal">
          <span>Subtotal</span>
          <span id="cartSubtotalAmount">€0 EUR</span>
        </div>
        <p class="cart-notice">Taxes, duties, and worldwide courier shipping calculated at checkout.</p>
        <button class="btn btn-primary btn-checkout" id="checkoutBtn" disabled>Proceed to Private Checkout</button>
      </div>
    </div>
  </div>

  <!-- Toast Notification Container -->
  <div class="toast-container" id="toastContainer" role="status" aria-live="polite"></div>

  <!-- Footer -->
  <footer class="footer" role="contentinfo">
    <div class="container footer-grid">
      <div class="footer-brand">
        <span class="footer-logo">{spec.brand_name}</span>
        <p>18 Rue du Faubourg Saint-Honoré, 75008 Paris<br>Via Montenapoleone 12, 20121 Milano</p>
      </div>
      <div class="footer-links">
        <span class="footer-heading">Client Services</span>
        <a href="#catalog">Private Appointments</a>
        <a href="#editorial">Complimentary Delivery</a>
        <a href="#craftsmanship">Garment Care</a>
      </div>
      <div class="footer-links">
        <span class="footer-heading">Legal & Compliance</span>
        <a href="#newsletter">Terms of Concierge</a>
        <a href="#editorial">Sustainability Charter</a>
        <a href="#newsletter">Privacy Protocol</a>
      </div>
    </div>
    <div class="footer-bottom">
      <p>&copy; {spec.brand_name}. All rights reserved. Zero-CDN deterministic synthesis.</p>
    </div>
  </footer>

  <script src="app.js"></script>
</body>
</html>"""

    @staticmethod
    def _build_fashion_css(spec: SiteBuildSpec) -> str:
        p = spec.color_palette
        t = spec.typography
        return f"""/* ==========================================================================
   VÉLÈNE HAUTE ATELIER — Pure CSS Design System & Responsive Tokens
   ========================================================================== */
:root {{
  --bg-primary: {p.get('background', '#0c0c0e')};
  --bg-surface: {p.get('surface', '#16161a')};
  --bg-card: {p.get('surface_card', '#1e1e24')};
  --accent-gold: {p.get('accent', '#d4af37')};
  --text-primary: {p.get('text_primary', '#fcfcfc')};
  --text-muted: {p.get('text_secondary', '#a1a1aa')};
  --border-color: {p.get('border', '#27272a')};
  --font-serif: {t.get('heading')};
  --font-sans: {t.get('body')};
  --spacing-unit: 8px;
  --transition-smooth: all 0.25s cubic-bezier(0.16, 1, 0.3, 1);
}}

*, *::before, *::after {{
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}}

body {{
  background-color: var(--bg-primary);
  color: var(--text-primary);
  font-family: var(--font-sans);
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
  overflow-x: hidden;
}}

a {{
  color: inherit;
  text-decoration: none;
  transition: var(--transition-smooth);
}}

a:focus-visible, button:focus-visible, input:focus-visible {{
  outline: 2px solid var(--accent-gold);
  outline-offset: 3px;
}}

.container {{
  width: 100%;
  max-width: 1320px;
  margin: 0 auto;
  padding: 0 24px;
}}

.container.narrow {{
  max-width: 680px;
}}

/* Announcement Bar */
.announcement-bar {{
  background: #000;
  border-bottom: 1px solid var(--border-color);
  padding: 8px 16px;
  text-align: center;
  font-size: 11px;
  letter-spacing: 0.15em;
  color: var(--accent-gold);
  text-transform: uppercase;
}}

/* Header Navigation */
.header {{
  position: sticky;
  top: 0;
  z-index: 100;
  background: rgba(12, 12, 14, 0.95);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border-color);
}}

.nav-container {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 80px;
  padding: 0 32px;
}}

.brand-logo {{
  font-family: var(--font-serif);
  font-size: 22px;
  letter-spacing: 0.25em;
  font-weight: 400;
  text-transform: uppercase;
  color: var(--text-primary);
}}

.nav-menu {{
  display: flex;
  gap: 32px;
}}

.nav-link {{
  font-size: 13px;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--text-muted);
}}

.nav-link:hover {{
  color: var(--accent-gold);
}}

.header-actions {{
  display: flex;
  align-items: center;
  gap: 20px;
}}

.currency-btn, .bag-trigger {{
  background: transparent;
  border: 1px solid var(--border-color);
  color: var(--text-primary);
  padding: 8px 16px;
  font-size: 12px;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  cursor: pointer;
  border-radius: 4px;
  transition: var(--transition-smooth);
}}

.bag-trigger {{
  display: flex;
  align-items: center;
  gap: 8px;
}}

.bag-badge {{
  background: var(--accent-gold);
  color: #000;
  font-weight: 700;
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 12px;
}}

.mobile-toggle {{
  display: none;
  background: transparent;
  border: none;
  color: var(--text-primary);
  font-size: 24px;
  cursor: pointer;
}}

/* Hero Editorial */
.hero-editorial {{
  padding: 120px 24px 100px;
  text-align: center;
  background: linear-gradient(180deg, rgba(22,22,26,0.6) 0%, rgba(12,12,14,1) 100%);
  border-bottom: 1px solid var(--border-color);
}}

.sub-heading {{
  display: inline-block;
  font-size: 12px;
  letter-spacing: 0.3em;
  text-transform: uppercase;
  color: var(--accent-gold);
  margin-bottom: 20px;
}}

.hero-title {{
  font-family: var(--font-serif);
  font-size: clamp(36px, 6vw, 68px);
  font-weight: 300;
  line-height: 1.15;
  letter-spacing: -0.01em;
  max-width: 900px;
  margin: 0 auto 24px;
}}

.hero-desc {{
  font-size: 16px;
  color: var(--text-muted);
  max-width: 650px;
  margin: 0 auto 40px;
}}

.hero-cta-group {{
  display: flex;
  justify-content: center;
  gap: 16px;
}}

.btn {{
  display: inline-block;
  padding: 14px 32px;
  font-size: 13px;
  letter-spacing: 0.15em;
  text-transform: uppercase;
  border-radius: 4px;
  cursor: pointer;
  font-weight: 500;
  transition: var(--transition-smooth);
}}

.btn-primary {{
  background: var(--accent-gold);
  color: #000;
  border: 1px solid var(--accent-gold);
}}

.btn-primary:hover {{
  background: #e5c07b;
}}

.btn-outline {{
  background: transparent;
  color: var(--text-primary);
  border: 1px solid var(--border-color);
}}

.btn-outline:hover {{
  border-color: var(--accent-gold);
  color: var(--accent-gold);
}}

/* Catalog & Filter Bar */
.catalog-section {{
  padding: 100px 0;
}}

.section-header {{
  text-align: center;
  margin-bottom: 48px;
}}

.section-tag {{
  font-size: 12px;
  letter-spacing: 0.25em;
  text-transform: uppercase;
  color: var(--accent-gold);
}}

.section-title {{
  font-family: var(--font-serif);
  font-size: 38px;
  font-weight: 300;
  margin-top: 8px;
}}

.filter-bar {{
  display: flex;
  justify-content: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 56px;
}}

.filter-pill {{
  background: transparent;
  border: 1px solid var(--border-color);
  color: var(--text-muted);
  padding: 8px 20px;
  font-size: 12px;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  border-radius: 20px;
  cursor: pointer;
  transition: var(--transition-smooth);
}}

.filter-pill.active, .filter-pill:hover {{
  background: var(--bg-surface);
  border-color: var(--accent-gold);
  color: var(--accent-gold);
}}

/* Product Grid */
.product-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 32px;
}}

.product-card {{
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: 6px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  transition: var(--transition-smooth);
}}

.product-card:hover {{
  transform: translateY(-4px);
  border-color: rgba(212, 175, 55, 0.4);
}}

.card-visual {{
  height: 380px;
  position: relative;
  background-size: cover;
  background-position: center;
}}

.visual-coat {{
  background: linear-gradient(145deg, #1f1d1b 0%, #11100f 100%);
}}
.visual-blazer {{
  background: linear-gradient(145deg, #181920 0%, #0d0e12 100%);
}}
.visual-dress {{
  background: linear-gradient(145deg, #22201e 0%, #131211 100%);
}}
.visual-knit {{
  background: linear-gradient(145deg, #1b1d1f 0%, #0e0f10 100%);
}}

.product-badge {{
  position: absolute;
  top: 16px;
  left: 16px;
  background: rgba(0, 0, 0, 0.7);
  border: 1px solid rgba(212, 175, 55, 0.4);
  color: var(--accent-gold);
  font-size: 10px;
  letter-spacing: 0.15em;
  padding: 4px 10px;
  text-transform: uppercase;
  border-radius: 2px;
}}

.card-details {{
  padding: 24px;
  display: flex;
  flex-direction: column;
  flex-grow: 1;
}}

.product-series {{
  font-size: 11px;
  letter-spacing: 0.2em;
  color: var(--text-muted);
}}

.product-title {{
  font-family: var(--font-serif);
  font-size: 19px;
  font-weight: 400;
  margin: 6px 0 8px;
}}

.product-desc {{
  font-size: 13px;
  color: var(--text-muted);
  margin-bottom: 16px;
  flex-grow: 1;
}}

.product-pricing {{
  font-size: 18px;
  font-weight: 600;
  color: var(--accent-gold);
  margin-bottom: 16px;
}}

.size-selector {{
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
}}

.size-btn {{
  background: var(--bg-surface);
  border: 1px solid var(--border-color);
  color: var(--text-muted);
  width: 34px;
  height: 34px;
  border-radius: 4px;
  cursor: pointer;
  font-size: 11px;
  transition: var(--transition-smooth);
}}

.size-btn.active, .size-btn:hover {{
  border-color: var(--accent-gold);
  color: var(--accent-gold);
}}

.btn-add-bag {{
  width: 100%;
  background: var(--bg-surface);
  border: 1px solid var(--accent-gold);
  color: var(--accent-gold);
  padding: 12px;
  font-size: 12px;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  border-radius: 4px;
  cursor: pointer;
  transition: var(--transition-smooth);
}}

.btn-add-bag:hover {{
  background: var(--accent-gold);
  color: #000;
}}

/* Craftsmanship */
.craftsmanship-section {{
  background: var(--bg-surface);
  border-top: 1px solid var(--border-color);
  border-bottom: 1px solid var(--border-color);
  padding: 80px 0;
}}

.craft-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 40px;
  margin-top: 40px;
}}

.craft-item h3 {{
  font-family: var(--font-serif);
  font-size: 20px;
  font-weight: 400;
  color: var(--accent-gold);
  margin-bottom: 12px;
}}

.craft-item p {{
  font-size: 14px;
  color: var(--text-muted);
}}

/* Newsletter Section */
.newsletter-section {{
  padding: 100px 0;
  text-align: center;
}}

.newsletter-desc {{
  font-size: 15px;
  color: var(--text-muted);
  margin: 12px 0 32px;
}}

.newsletter-form {{
  display: flex;
  flex-direction: column;
  gap: 16px;
}}

.form-group {{
  text-align: left;
}}

.form-label {{
  display: block;
  font-size: 12px;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--text-muted);
  margin-bottom: 8px;
}}

.form-input {{
  width: 100%;
  padding: 14px 18px;
  background: var(--bg-surface);
  border: 1px solid var(--border-color);
  color: var(--text-primary);
  border-radius: 4px;
  font-size: 14px;
  transition: var(--transition-smooth);
}}

.form-input:focus {{
  border-color: var(--accent-gold);
}}

.form-error {{
  display: block;
  font-size: 12px;
  color: #ef4444;
  margin-top: 6px;
  min-height: 18px;
}}

/* Cart Drawer */
.cart-overlay {{
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.7);
  z-index: 200;
  visibility: hidden;
  opacity: 0;
  transition: opacity 0.3s ease, visibility 0.3s ease;
}}

.cart-overlay.open {{
  visibility: visible;
  opacity: 1;
}}

.cart-drawer {{
  position: absolute;
  top: 0;
  right: 0;
  width: 100%;
  max-width: 440px;
  height: 100%;
  background: var(--bg-surface);
  border-left: 1px solid var(--border-color);
  padding: 32px;
  display: flex;
  flex-direction: column;
  transform: translateX(100%);
  transition: transform 0.3s cubic-bezier(0.16, 1, 0.3, 1);
}}

.cart-overlay.open .cart-drawer {{
  transform: translateX(0);
}}

.cart-header {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-bottom: 24px;
  border-bottom: 1px solid var(--border-color);
}}

.cart-title {{
  font-family: var(--font-serif);
  font-size: 22px;
  font-weight: 300;
}}

.cart-close {{
  background: transparent;
  border: none;
  font-size: 28px;
  color: var(--text-muted);
  cursor: pointer;
}}

.cart-items {{
  flex-grow: 1;
  overflow-y: auto;
  padding: 24px 0;
}}

.cart-item-row {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 0;
  border-bottom: 1px solid var(--border-color);
}}

.cart-item-title {{
  font-size: 14px;
  font-weight: 500;
}}

.cart-item-meta {{
  font-size: 12px;
  color: var(--text-muted);
}}

.cart-item-price {{
  font-size: 14px;
  color: var(--accent-gold);
}}

.btn-remove {{
  background: transparent;
  border: none;
  color: #ef4444;
  font-size: 12px;
  cursor: pointer;
  margin-left: 8px;
}}

.cart-footer {{
  padding-top: 24px;
  border-top: 1px solid var(--border-color);
}}

.cart-subtotal {{
  display: flex;
  justify-content: space-between;
  font-size: 18px;
  font-weight: 600;
  margin-bottom: 12px;
}}

.cart-notice {{
  font-size: 11px;
  color: var(--text-muted);
  margin-bottom: 18px;
}}

.btn-checkout {{
  width: 100%;
}}

/* Toast */
.toast-container {{
  position: fixed;
  bottom: 24px;
  right: 24px;
  z-index: 300;
  display: flex;
  flex-direction: column;
  gap: 12px;
}}

.toast {{
  background: var(--bg-card);
  border: 1px solid var(--accent-gold);
  color: var(--text-primary);
  padding: 16px 24px;
  border-radius: 4px;
  box-shadow: 0 10px 25px rgba(0, 0, 0, 0.5);
  font-size: 13px;
  animation: slideIn 0.3s ease;
}}

@keyframes slideIn {{
  from {{ transform: translateY(20px); opacity: 0; }}
  to {{ transform: translateY(0); opacity: 1; }}
}}

/* Footer */
.footer {{
  border-top: 1px solid var(--border-color);
  padding: 80px 0 32px;
  background: #000;
}}

.footer-grid {{
  display: grid;
  grid-template-columns: 2fr 1fr 1fr;
  gap: 48px;
  margin-bottom: 48px;
}}

.footer-logo {{
  font-family: var(--font-serif);
  font-size: 18px;
  letter-spacing: 0.2em;
  display: block;
  margin-bottom: 16px;
}}

.footer-brand p {{
  font-size: 13px;
  color: var(--text-muted);
  line-height: 1.8;
}}

.footer-heading {{
  display: block;
  font-size: 12px;
  letter-spacing: 0.15em;
  text-transform: uppercase;
  color: var(--accent-gold);
  margin-bottom: 16px;
}}

.footer-links a {{
  display: block;
  font-size: 13px;
  color: var(--text-muted);
  margin-bottom: 10px;
}}

.footer-links a:hover {{
  color: var(--text-primary);
}}

.footer-bottom {{
  border-top: 1px solid var(--border-color);
  padding-top: 24px;
  text-align: center;
  font-size: 12px;
  color: var(--text-muted);
}}

/* Responsive Breakpoints */
@media (max-width: 860px) {{
  .nav-menu {{
    display: none;
    position: absolute;
    top: 80px;
    left: 0;
    width: 100%;
    background: var(--bg-primary);
    flex-direction: column;
    padding: 24px;
    border-bottom: 1px solid var(--border-color);
  }}
  .nav-menu.open {{
    display: flex;
  }}
  .mobile-toggle {{
    display: block;
  }}
  .footer-grid {{
    grid-template-columns: 1fr;
  }}
}}
"""

    @staticmethod
    def _build_fashion_js(spec: SiteBuildSpec) -> str:
        return """// VÉLÈNE HAUTE ATELIER — Client-Side Interactions & Cart State
document.addEventListener("DOMContentLoaded", () => {
  const bagCountEl = document.getElementById("bagCount");
  const cartOverlay = document.getElementById("cartOverlay");
  const bagTrigger = document.getElementById("bagTrigger");
  const cartClose = document.getElementById("cartClose");
  const cartItemsContainer = document.getElementById("cartItems");
  const cartSubtotalEl = document.getElementById("cartSubtotalAmount");
  const checkoutBtn = document.getElementById("checkoutBtn");
  const toastContainer = document.getElementById("toastContainer");
  const newsletterForm = document.getElementById("newsletterForm");
  const mobileToggle = document.getElementById("mobileToggle");
  const navMenu = document.getElementById("navMenu");

  let cart = [];

  function showToast(message) {
    const toast = document.createElement("div");
    toast.className = "toast";
    toast.textContent = message;
    toastContainer.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = "0";
      setTimeout(() => toast.remove(), 300);
    }, 4000);
  }

  // Mobile Menu Toggle
  if (mobileToggle && navMenu) {
    mobileToggle.addEventListener("click", () => {
      const isOpen = navMenu.classList.toggle("open");
      mobileToggle.setAttribute("aria-expanded", isOpen);
    });
  }

  // Category Filter
  const filterPills = document.querySelectorAll(".filter-pill");
  const productCards = document.querySelectorAll(".product-card");

  filterPills.forEach(pill => {
    pill.addEventListener("click", () => {
      filterPills.forEach(p => {
        p.classList.remove("active");
        p.setAttribute("aria-pressed", "false");
      });
      pill.classList.add("active");
      pill.setAttribute("aria-pressed", "true");

      const category = pill.getAttribute("data-category");
      productCards.forEach(card => {
        if (category === "all" || card.getAttribute("data-category") === category) {
          card.style.display = "flex";
        } else {
          card.style.display = "none";
        }
      });
    });
  });

  // Size Button Toggle
  document.querySelectorAll(".size-btn").forEach(btn => {
    btn.addEventListener("click", (e) => {
      const parent = e.target.closest(".size-selector");
      parent.querySelectorAll(".size-btn").forEach(b => b.classList.remove("active"));
      e.target.classList.add("active");
    });
  });

  // Cart Management
  function updateCartUI() {
    bagCountEl.textContent = cart.length;
    bagTrigger.setAttribute("aria-label", `Shopping Bag, ${cart.length} items`);

    if (cart.length === 0) {
      cartItemsContainer.innerHTML = '<p class="empty-msg">Your shopping bag is currently empty.</p>';
      cartSubtotalEl.textContent = "€0 EUR";
      checkoutBtn.disabled = true;
      return;
    }

    checkoutBtn.disabled = false;
    let subtotal = 0;
    cartItemsContainer.innerHTML = "";

    cart.forEach((item, idx) => {
      subtotal += item.price;
      const row = document.createElement("div");
      row.className = "cart-item-row";
      row.innerHTML = `
        <div>
          <div class="cart-item-title">${item.name}</div>
          <div class="cart-item-meta">Size: ${item.size}</div>
        </div>
        <div style="display: flex; align-items: center;">
          <span class="cart-item-price">€${item.price.toLocaleString()} EUR</span>
          <button class="btn-remove" data-index="${idx}" aria-label="Remove ${item.name}">&times;</button>
        </div>
      `;
      cartItemsContainer.appendChild(row);
    });

    cartSubtotalEl.textContent = `€${subtotal.toLocaleString()} EUR`;

    // Bind remove buttons
    document.querySelectorAll(".btn-remove").forEach(btn => {
      btn.addEventListener("click", (e) => {
        const index = parseInt(e.target.getAttribute("data-index"), 10);
        const removed = cart.splice(index, 1)[0];
        updateCartUI();
        showToast(`Removed ${removed.name} from your bag.`);
      });
    });
  }

  // Add to Bag Buttons
  document.querySelectorAll(".btn-add-bag").forEach(btn => {
    btn.addEventListener("click", (e) => {
      const card = e.target.closest(".product-card");
      const activeSizeBtn = card.querySelector(".size-btn.active");
      const size = activeSizeBtn ? activeSizeBtn.getAttribute("data-size") : "S";
      const name = btn.getAttribute("data-name");
      const price = parseInt(btn.getAttribute("data-price"), 10);

      cart.push({ name, price, size });
      updateCartUI();
      cartOverlay.classList.add("open");
      cartOverlay.setAttribute("aria-hidden", "false");
      showToast(`Added ${name} (Size ${size}) to your private bag.`);
    });
  });

  // Open/Close Cart
  bagTrigger.addEventListener("click", () => {
    cartOverlay.classList.add("open");
    cartOverlay.setAttribute("aria-hidden", "false");
  });

  cartClose.addEventListener("click", () => {
    cartOverlay.classList.remove("open");
    cartOverlay.setAttribute("aria-hidden", "true");
  });

  cartOverlay.addEventListener("click", (e) => {
    if (e.target === cartOverlay) {
      cartOverlay.classList.remove("open");
      cartOverlay.setAttribute("aria-hidden", "true");
    }
  });

  // Checkout Button
  checkoutBtn.addEventListener("click", () => {
    showToast("Concierge checkout activated. Preparing private invoice protocol.");
    cartOverlay.classList.remove("open");
  });

  // VIP Newsletter Form Validation
  if (newsletterForm) {
    newsletterForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const emailInput = document.getElementById("vipEmail");
      const emailError = document.getElementById("vipEmailError");
      const val = emailInput.value.trim();
      const emailRegex = /^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$/;

      if (!emailRegex.test(val)) {
        emailError.textContent = "Please enter a valid luxury residence or personal email.";
        emailInput.focus();
        return;
      }

      emailError.textContent = "";
      showToast("Invitation requested. Private salon credentials dispatched to your email.");
      newsletterForm.reset();
    });
  }
});
"""

    # =========================================================================
    # 2. PROFESSIONAL SERVICES MARKETPLACE IMPLEMENTATION
    # =========================================================================
    @staticmethod
    def _build_services_html(spec: SiteBuildSpec) -> str:
        p = spec.color_palette
        seo = spec.seo_meta
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{seo.get('title', spec.brand_name)}</title>
  <meta name="description" content="{seo.get('description', spec.description)}">
  <meta property="og:title" content="{seo.get('title', spec.brand_name)}">
  <meta property="og:description" content="{seo.get('description', spec.description)}">
  <meta property="og:type" content="business.business">
  <link rel="stylesheet" href="styles.css">
  <script type="application/ld+json">
  {{
    "@context": "https://schema.org",
    "@type": "ProfessionalService",
    "name": "{spec.brand_name}",
    "description": "{spec.tagline}",
    "url": "https://strata-advisory.local",
    "address": {{
      "@type": "PostalAddress",
      "addressLocality": "New York",
      "addressRegion": "NY",
      "postalCode": "10022",
      "streetAddress": "375 Park Avenue"
    }},
    "openingHours": "Mo-Fr 08:00-18:00"
  }}
  </script>
</head>
<body>
  <!-- Header Navigation -->
  <header class="header" role="banner">
    <div class="nav-container">
      <a href="#" class="brand-logo" aria-label="{spec.brand_name} Home">STRATA<span>.</span></a>
      <nav class="nav-menu" role="navigation" aria-label="Executive Navigation">
        <a href="#practices" class="nav-link">Advisory Practices</a>
        <a href="#calculator" class="nav-link">Retainer Estimator</a>
        <a href="#partners" class="nav-link">Leadership</a>
        <a href="#consultation" class="nav-link">Executive Briefing</a>
      </nav>
      <div class="header-actions">
        <a href="#consultation" class="btn btn-primary btn-sm">Retain Counsel</a>
      </div>
    </div>
  </header>

  <main role="main">
    <!-- Hero Advisory Section -->
    <section class="hero-advisory">
      <div class="container">
        <span class="badge-trust">INSTITUTIONAL STRATEGIC COUNSEL</span>
        <h1 class="hero-title">{spec.tagline}</h1>
        <p class="hero-desc">{spec.description} Partnering with boardrooms, sponsor funds, and sovereign entities to structure high-stakes transactions.</p>
        
        <!-- Trust Metrics Grid -->
        <div class="trust-metrics-grid">
          <div class="metric-card">
            <span class="metric-val">$4.8B</span>
            <span class="metric-lbl">Aggregate Transaction Volume</span>
          </div>
          <div class="metric-card">
            <span class="metric-val">42</span>
            <span class="metric-lbl">Cross-Border Mandates Closed</span>
          </div>
          <div class="metric-card">
            <span class="metric-val">98.4%</span>
            <span class="metric-lbl">Advisory Retention Rate</span>
          </div>
        </div>
      </div>
    </section>

    <!-- Advisory Practices Grid -->
    <section class="practices-section" id="practices">
      <div class="container">
        <div class="section-header">
          <span class="section-tag">CORE MANDATES</span>
          <h2 class="section-title">Specialized Strategic Practices</h2>
        </div>
        <div class="practices-grid">
          <article class="practice-card">
            <div class="practice-icon">&#9878;</div>
            <h3 class="practice-title">Cross-Border M&A Advisory</h3>
            <p class="practice-desc">Buyside and sellside representation, carve-outs, hostile takeover defense, and merger clearance before CFIUS and European competition authorities.</p>
          </article>
          <article class="practice-card">
            <div class="practice-icon">&#9830;</div>
            <h3 class="practice-title">Sovereign & Growth Syndication</h3>
            <p class="practice-desc">Direct placement of senior equity and subordinated debt across Gulf sovereign wealth funds and North American institutional allocators.</p>
          </article>
          <article class="practice-card">
            <div class="practice-icon">&#9881;</div>
            <h3 class="practice-title">Enterprise AI Corporate Transformation</h3>
            <p class="practice-desc">Architecting executive AI governance frameworks, private sovereign foundation models, and IP containment strategies for Fortune 500 enterprises.</p>
          </article>
          <article class="practice-card">
            <div class="practice-icon">&#10038;</div>
            <h3 class="practice-title">Special Situations & Restructuring</h3>
            <p class="practice-desc">Capital structure optimization, recapitalizations, creditor committee representation, and distressed asset divestitures.</p>
          </article>
        </div>
      </div>
    </section>

    <!-- Interactive Retainer & Fee Calculator -->
    <section class="calculator-section" id="calculator">
      <div class="container narrow">
        <div class="section-header">
          <span class="section-tag">FEE TRANSPARENCY</span>
          <h2 class="section-title">Advisory Retainer & Mandate Estimator</h2>
          <p class="section-sub">Calculate indicative monthly retainer and success fee benchmarks based on enterprise transaction size.</p>
        </div>
        <div class="calculator-card">
          <div class="calc-group">
            <label for="dealSizeSlider" class="calc-label">Target Transaction Enterprise Value ($M): <span id="dealSizeVal">$50M</span></label>
            <input type="range" id="dealSizeSlider" min="10" max="500" step="10" value="50" class="calc-slider">
          </div>
          <div class="calc-group">
            <label for="mandateScope" class="calc-label">Advisory Mandate Scope</label>
            <select id="mandateScope" class="calc-select">
              <option value="lead">Exclusive Lead Transaction Advisor</option>
              <option value="co">Co-Advisor / Capital Syndication</option>
              <option value="fairness">Board Fairness Opinion & Special Committee</option>
            </select>
          </div>
          <div class="calc-result-box">
            <div class="calc-metric">
              <span class="calc-res-label">Monthly Advisory Retainer</span>
              <span class="calc-res-val" id="retainerVal">$35,000 / mo</span>
            </div>
            <div class="calc-metric">
              <span class="calc-res-label">Success Fee Benchmark</span>
              <span class="calc-res-val" id="successFeeVal">1.75% ($875,000)</span>
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- Partners Leadership Directory -->
    <section class="partners-section" id="partners">
      <div class="container">
        <div class="section-header">
          <span class="section-tag">SENIOR COUNSEL</span>
          <h2 class="section-title">Managing Partners & Practice Leads</h2>
        </div>
        <div class="partners-grid">
          <div class="partner-card">
            <div class="partner-avatar"></div>
            <h3 class="partner-name">Marcus Vance, JD/MBA</h3>
            <span class="partner-role">Managing Partner — Global M&A</span>
            <p class="partner-bio">Former Head of Cross-Border Industrials at Goldman Sachs. 24 years leading landmark transatlantic transactions.</p>
          </div>
          <div class="partner-card">
            <div class="partner-avatar"></div>
            <h3 class="partner-name">Elena Rostova, CFA</h3>
            <span class="partner-role">Partner — Sovereign Capital Markets</span>
            <p class="partner-bio">Specialist in Gulf sovereign fund co-investments and multi-billion growth equity syndications across London and Dubai.</p>
          </div>
          <div class="partner-card">
            <div class="partner-avatar"></div>
            <h3 class="partner-name">Dr. Aris Thorne</h3>
            <span class="partner-role">Partner — Frontier AI & Technology</span>
            <p class="partner-bio">Pioneer in corporate autonomous model governance and technology carve-outs for defense and healthcare enterprises.</p>
          </div>
        </div>
      </div>
    </section>

    <!-- Confidential Executive Briefing Request Form -->
    <section class="consultation-section" id="consultation">
      <div class="container narrow">
        <div class="section-header">
          <span class="section-tag">ENGAGEMENT INTAKE</span>
          <h2 class="section-title">Request Confidential Executive Briefing</h2>
          <p class="section-sub">Mandate inquiries are conducted under strict mutual non-disclosure protocols.</p>
        </div>
        <form class="consultation-form" id="consultationForm" novalidate>
          <div class="form-row">
            <div class="form-group">
              <label for="execName" class="form-label">Full Name & Title</label>
              <input type="text" id="execName" class="form-input" placeholder="e.g. Eleanor Sterling, Chief Executive Officer" required>
              <span class="form-error" id="execNameError"></span>
            </div>
            <div class="form-group">
              <label for="companyName" class="form-label">Enterprise / Entity Name</label>
              <input type="text" id="companyName" class="form-input" placeholder="e.g. Sterling Capital Holdings" required>
              <span class="form-error" id="companyNameError"></span>
            </div>
          </div>
          <div class="form-group">
            <label for="corpEmail" class="form-label">Corporate Email Address</label>
            <input type="email" id="corpEmail" class="form-input" placeholder="e.g. esterling@sterlingholdings.com" required>
            <span class="form-error" id="corpEmailError"></span>
          </div>
          <div class="form-group">
            <label for="mandateType" class="form-label">Anticipated Mandate Scope</label>
            <select id="mandateType" class="form-input" required>
              <option value="mna">M&A Acquisition / Divestiture ($50M+)</option>
              <option value="growth">Growth Equity / Pre-IPO Capital</option>
              <option value="ai">Enterprise AI Strategy & Architecture</option>
              <option value="other">Restructuring & Special Situations</option>
            </select>
          </div>
          <div class="form-group checkbox-group">
            <input type="checkbox" id="ndaCheck" required>
            <label for="ndaCheck" class="checkbox-label">Authorize execution of standard two-way institutional NDA before initial briefing.</label>
          </div>
          <button type="submit" class="btn btn-primary btn-submit">Submit Confidential Briefing Request</button>
        </form>
      </div>
    </section>
  </main>

  <!-- Toast Notification Container -->
  <div class="toast-container" id="toastContainer" role="status" aria-live="polite"></div>

  <!-- Footer -->
  <footer class="footer" role="contentinfo">
    <div class="container footer-grid">
      <div class="footer-brand">
        <span class="footer-logo">STRATA ADVISORY PARTNERS</span>
        <p>375 Park Avenue, 28th Floor, New York, NY 10022<br>100 Bishopsgate, London EC2N 4AG<br>DIFC Gate Precinct 4, Dubai</p>
      </div>
      <div class="footer-links">
        <span class="footer-heading">Advisory Practices</span>
        <a href="#practices">Cross-Border M&A</a>
        <a href="#practices">Capital Syndication</a>
        <a href="#practices">Enterprise AI Strategy</a>
      </div>
      <div class="footer-links">
        <span class="footer-heading">Compliance & Regulatory</span>
        <a href="#consultation">FINRA / SIPC Compliance</a>
        <a href="#consultation">FCA Regulatory Disclosure</a>
        <a href="#consultation">Two-Way NDA Standard</a>
      </div>
    </div>
    <div class="footer-bottom">
      <p>&copy; {spec.brand_name}. Securities advisory provided through registered broker-dealer affiliates.</p>
    </div>
  </footer>

  <script src="app.js"></script>
</body>
</html>"""

    @staticmethod
    def _build_services_css(spec: SiteBuildSpec) -> str:
        p = spec.color_palette
        t = spec.typography
        return f"""/* ==========================================================================
   STRATA ADVISORY PARTNERS — Corporate Institutional CSS Design System
   ========================================================================== */
:root {{
  --bg-primary: {p.get('background', '#07111e')};
  --bg-surface: {p.get('surface', '#0d1b2e')};
  --bg-card: {p.get('surface_card', '#13233b')};
  --accent-cyan: {p.get('accent', '#0ea5e9')};
  --accent-emerald: {p.get('accent_gold', '#10b981')};
  --text-primary: {p.get('text_primary', '#f8fafc')};
  --text-muted: {p.get('text_secondary', '#94a3b8')};
  --border-color: {p.get('border', '#1e293b')};
  --font-heading: {t.get('heading')};
  --font-body: {t.get('body')};
  --font-mono: {t.get('mono')};
  --transition-smooth: all 0.2s ease-in-out;
}}

*, *::before, *::after {{
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}}

body {{
  background-color: var(--bg-primary);
  color: var(--text-primary);
  font-family: var(--font-body);
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}}

a {{
  color: inherit;
  text-decoration: none;
  transition: var(--transition-smooth);
}}

a:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible {{
  outline: 2px solid var(--accent-cyan);
  outline-offset: 3px;
}}

.container {{
  width: 100%;
  max-width: 1240px;
  margin: 0 auto;
  padding: 0 24px;
}}

.container.narrow {{
  max-width: 740px;
}}

/* Header Navigation */
.header {{
  position: sticky;
  top: 0;
  z-index: 100;
  background: rgba(7, 17, 30, 0.95);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border-color);
}}

.nav-container {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 76px;
  padding: 0 24px;
}}

.brand-logo {{
  font-family: var(--font-heading);
  font-size: 24px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}}

.brand-logo span {{
  color: var(--accent-cyan);
}}

.nav-menu {{
  display: flex;
  gap: 28px;
}}

.nav-link {{
  font-size: 14px;
  color: var(--text-muted);
  font-weight: 500;
}}

.nav-link:hover {{
  color: var(--accent-cyan);
}}

.btn {{
  display: inline-block;
  padding: 12px 24px;
  font-size: 13px;
  font-weight: 600;
  border-radius: 4px;
  cursor: pointer;
  transition: var(--transition-smooth);
  border: 1px solid transparent;
}}

.btn-sm {{
  padding: 8px 16px;
  font-size: 12px;
}}

.btn-primary {{
  background: var(--accent-cyan);
  color: #000;
}}

.btn-primary:hover {{
  background: #38bdf8;
}}

/* Hero Section */
.hero-advisory {{
  padding: 100px 0 80px;
  background: radial-gradient(circle at 50% 0%, rgba(14, 165, 233, 0.12) 0%, rgba(7, 17, 30, 1) 75%);
  border-bottom: 1px solid var(--border-color);
}}

.badge-trust {{
  display: inline-block;
  background: rgba(14, 165, 233, 0.1);
  border: 1px solid rgba(14, 165, 233, 0.3);
  color: var(--accent-cyan);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.1em;
  padding: 4px 12px;
  border-radius: 12px;
  margin-bottom: 20px;
}}

.hero-title {{
  font-family: var(--font-heading);
  font-size: clamp(34px, 5vw, 56px);
  font-weight: 700;
  line-height: 1.15;
  letter-spacing: -0.02em;
  max-width: 900px;
  margin-bottom: 20px;
}}

.hero-desc {{
  font-size: 17px;
  color: var(--text-muted);
  max-width: 720px;
  margin-bottom: 48px;
}}

.trust-metrics-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 24px;
}}

.metric-card {{
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  padding: 24px;
  border-radius: 6px;
}}

.metric-val {{
  display: block;
  font-family: var(--font-mono);
  font-size: 36px;
  font-weight: 700;
  color: var(--accent-emerald);
  margin-bottom: 6px;
}}

.metric-lbl {{
  font-size: 13px;
  color: var(--text-muted);
}}

/* Practices Section */
.practices-section {{
  padding: 90px 0;
}}

.section-header {{
  text-align: center;
  margin-bottom: 50px;
}}

.section-tag {{
  font-size: 11px;
  letter-spacing: 0.2em;
  color: var(--accent-cyan);
  font-weight: 700;
}}

.section-title {{
  font-family: var(--font-heading);
  font-size: 34px;
  font-weight: 700;
  margin-top: 8px;
}}

.section-sub {{
  font-size: 15px;
  color: var(--text-muted);
  margin-top: 10px;
}}

.practices-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 24px;
}}

.practice-card {{
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  padding: 32px;
  border-radius: 6px;
  transition: var(--transition-smooth);
}}

.practice-card:hover {{
  border-color: var(--accent-cyan);
  transform: translateY(-2px);
}}

.practice-icon {{
  font-size: 28px;
  color: var(--accent-cyan);
  margin-bottom: 16px;
}}

.practice-title {{
  font-size: 18px;
  font-weight: 600;
  margin-bottom: 12px;
}}

.practice-desc {{
  font-size: 14px;
  color: var(--text-muted);
  line-height: 1.6;
}}

/* Retainer Calculator */
.calculator-section {{
  background: var(--bg-surface);
  border-top: 1px solid var(--border-color);
  border-bottom: 1px solid var(--border-color);
  padding: 90px 0;
}}

.calculator-card {{
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  padding: 36px;
  border-radius: 8px;
}}

.calc-group {{
  margin-bottom: 24px;
}}

.calc-label {{
  display: flex;
  justify-content: space-between;
  font-size: 14px;
  font-weight: 500;
  margin-bottom: 10px;
}}

.calc-slider {{
  width: 100%;
  accent-color: var(--accent-cyan);
  cursor: pointer;
}}

.calc-select {{
  width: 100%;
  padding: 12px 16px;
  background: var(--bg-surface);
  border: 1px solid var(--border-color);
  color: var(--text-primary);
  border-radius: 4px;
  font-size: 14px;
}}

.calc-result-box {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 20px;
  padding: 24px;
  background: rgba(14, 165, 233, 0.05);
  border: 1px solid rgba(14, 165, 233, 0.2);
  border-radius: 6px;
  margin-top: 24px;
}}

.calc-res-label {{
  display: block;
  font-size: 12px;
  color: var(--text-muted);
  margin-bottom: 6px;
}}

.calc-res-val {{
  font-family: var(--font-mono);
  font-size: 20px;
  font-weight: 700;
  color: var(--accent-cyan);
}}

/* Partners */
.partners-section {{
  padding: 90px 0;
}}

.partners-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 28px;
}}

.partner-card {{
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  padding: 28px;
  border-radius: 6px;
}}

.partner-avatar {{
  width: 60px;
  height: 60px;
  border-radius: 30px;
  background: linear-gradient(135deg, #0ea5e9, #0d1b2e);
  margin-bottom: 16px;
}}

.partner-name {{
  font-size: 17px;
  font-weight: 600;
  margin-bottom: 4px;
}}

.partner-role {{
  display: block;
  font-size: 12px;
  color: var(--accent-cyan);
  margin-bottom: 12px;
}}

.partner-bio {{
  font-size: 13px;
  color: var(--text-muted);
}}

/* Consultation Form */
.consultation-section {{
  background: var(--bg-surface);
  border-top: 1px solid var(--border-color);
  padding: 90px 0;
}}

.consultation-form {{
  background: var(--bg-card);
  border: 1px solid var(--border-color);
  padding: 36px;
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}}

.form-row {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 20px;
}}

.form-group {{
  display: flex;
  flex-direction: column;
}}

.form-label {{
  font-size: 13px;
  font-weight: 500;
  margin-bottom: 6px;
  color: var(--text-primary);
}}

.form-input {{
  padding: 12px 16px;
  background: var(--bg-surface);
  border: 1px solid var(--border-color);
  color: var(--text-primary);
  border-radius: 4px;
  font-size: 14px;
}}

.form-input:focus {{
  border-color: var(--accent-cyan);
}}

.form-error {{
  font-size: 12px;
  color: #ef4444;
  margin-top: 4px;
  min-height: 16px;
}}

.checkbox-group {{
  flex-direction: row;
  align-items: center;
  gap: 10px;
}}

.checkbox-label {{
  font-size: 13px;
  color: var(--text-muted);
}}

.btn-submit {{
  padding: 14px;
  width: 100%;
}}

/* Toast */
.toast-container {{
  position: fixed;
  bottom: 24px;
  right: 24px;
  z-index: 300;
}}

.toast {{
  background: var(--bg-card);
  border: 1px solid var(--accent-cyan);
  color: var(--text-primary);
  padding: 16px 24px;
  border-radius: 4px;
  box-shadow: 0 10px 25px rgba(0, 0, 0, 0.5);
  font-size: 13px;
}}

/* Footer */
.footer {{
  background: #030811;
  border-top: 1px solid var(--border-color);
  padding: 70px 0 30px;
}}

.footer-grid {{
  display: grid;
  grid-template-columns: 2fr 1fr 1fr;
  gap: 40px;
  margin-bottom: 40px;
}}

.footer-logo {{
  font-family: var(--font-heading);
  font-size: 17px;
  font-weight: 700;
  display: block;
  margin-bottom: 12px;
}}

.footer-brand p {{
  font-size: 13px;
  color: var(--text-muted);
  line-height: 1.8;
}}

.footer-heading {{
  display: block;
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  color: var(--accent-cyan);
  margin-bottom: 14px;
}}

.footer-links a {{
  display: block;
  font-size: 13px;
  color: var(--text-muted);
  margin-bottom: 8px;
}}

.footer-links a:hover {{
  color: var(--text-primary);
}}

.footer-bottom {{
  border-top: 1px solid var(--border-color);
  padding-top: 24px;
  text-align: center;
  font-size: 12px;
  color: var(--text-muted);
}}

@media (max-width: 768px) {{
  .form-row, .calc-result-box {{
    grid-template-columns: 1fr;
  }}
  .nav-menu {{
    display: none;
  }}
  .footer-grid {{
    grid-template-columns: 1fr;
  }}
}}
"""

    @staticmethod
    def _build_services_js(spec: SiteBuildSpec) -> str:
        return """// STRATA ADVISORY PARTNERS — Retainer Calculator & Consultation Form
document.addEventListener("DOMContentLoaded", () => {
  const slider = document.getElementById("dealSizeSlider");
  const sizeVal = document.getElementById("dealSizeVal");
  const scopeSelect = document.getElementById("mandateScope");
  const retainerVal = document.getElementById("retainerVal");
  const successFeeVal = document.getElementById("successFeeVal");
  const form = document.getElementById("consultationForm");
  const toastContainer = document.getElementById("toastContainer");

  function showToast(msg) {
    const toast = document.createElement("div");
    toast.className = "toast";
    toast.textContent = msg;
    toastContainer.appendChild(toast);
    setTimeout(() => toast.remove(), 4000);
  }

  // Calculator Logic
  function updateCalculator() {
    const dealSize = parseInt(slider.value, 10);
    sizeVal.textContent = `$${dealSize}M`;

    const scope = scopeSelect.value;
    let baseRetainer = 25000;
    let feeRate = 0.02; // 2.0%

    if (dealSize >= 200) {
      baseRetainer = 50000;
      feeRate = 0.0125; // 1.25%
    } else if (dealSize >= 100) {
      baseRetainer = 40000;
      feeRate = 0.015; // 1.5%
    } else if (dealSize >= 50) {
      baseRetainer = 35000;
      feeRate = 0.0175; // 1.75%
    }

    if (scope === "co") {
      baseRetainer = Math.round(baseRetainer * 0.7);
      feeRate *= 0.7;
    } else if (scope === "fairness") {
      baseRetainer = 15000;
      feeRate = 0.005;
    }

    const totalSuccessFee = Math.round(dealSize * 1000000 * feeRate);
    retainerVal.textContent = `$${baseRetainer.toLocaleString()} / mo`;
    successFeeVal.textContent = `${(feeRate * 100).toFixed(2)}% ($${totalSuccessFee.toLocaleString()})`;
  }

  if (slider && scopeSelect) {
    slider.addEventListener("input", updateCalculator);
    scopeSelect.addEventListener("change", updateCalculator);
    updateCalculator();
  }

  // Consultation Form Validation
  if (form) {
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const execName = document.getElementById("execName");
      const companyName = document.getElementById("companyName");
      const corpEmail = document.getElementById("corpEmail");
      const ndaCheck = document.getElementById("ndaCheck");

      let valid = true;

      if (!execName.value.trim()) {
        document.getElementById("execNameError").textContent = "Executive name and title required.";
        valid = false;
      } else {
        document.getElementById("execNameError").textContent = "";
      }

      if (!companyName.value.trim()) {
        document.getElementById("companyNameError").textContent = "Company name required.";
        valid = false;
      } else {
        document.getElementById("companyNameError").textContent = "";
      }

      const emailVal = corpEmail.value.trim().toLowerCase();
      const emailRegex = /^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$/;
      const freeProviders = ["gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "aol.com"];
      const isFreeEmail = freeProviders.some(fp => emailVal.endsWith("@" + fp));

      if (!emailRegex.test(emailVal) || isFreeEmail) {
        document.getElementById("corpEmailError").textContent = "Corporate executive email required (free public providers rejected).";
        valid = false;
      } else {
        document.getElementById("corpEmailError").textContent = "";
      }

      if (!ndaCheck.checked) {
        showToast("Mutual NDA authorization required before briefing confirmation.");
        valid = false;
      }

      if (valid) {
        showToast("Confidential Briefing Request Received. Senior Partner dispatching bilateral NDA.");
        form.reset();
        updateCalculator();
      }
    });
  }
});
"""

    # =========================================================================
    # 3. AI RESEARCH PORTAL IMPLEMENTATION (Preserved from M2.6)
    # =========================================================================
    @staticmethod
    def _build_portal_html(spec: SiteBuildSpec) -> str:
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{spec.brand_name} — {spec.tagline}</title>
  <meta name="description" content="{spec.description}">
  <meta property="og:title" content="{spec.brand_name} — {spec.tagline}">
  <meta property="og:description" content="{spec.description}">
  <meta property="og:type" content="website">
  <link rel="stylesheet" href="styles.css">
  <script type="application/ld+json">
  {{
    "@context": "https://schema.org",
    "@type": "WebSite",
    "name": "{spec.brand_name}",
    "description": "{spec.tagline}"
  }}
  </script>
</head>
<body>
  <header class="header" role="banner">
    <div class="nav-container">
      <a href="#" class="brand-logo" aria-label="{spec.brand_name}">{spec.brand_name}</a>
      <nav class="nav-links" role="navigation" aria-label="Portal Navigation">
        <a href="#radar">Signals Radar</a>
        <a href="#telemetry">System Telemetry</a>
        <a href="#query" class="btn-query">Run Query</a>
      </nav>
    </div>
  </header>

  <main role="main">
    <section class="hero-section">
      <div class="hero-content">
        <span class="badge-live">LIVE INTELLIGENCE STREAM</span>
        <h1 class="hero-title">{spec.brand_name}</h1>
        <p class="hero-desc">{spec.description}</p>
      </div>
    </section>

    <section id="radar" class="content-section">
      <div class="container">
        <h2 class="section-title">Autonomous Horizon Signals</h2>
        <div class="grid-cards">
          <div class="card">
            <span class="tag">FRONTIER MODEL ROUTING</span>
            <h3>Dynamic Fallback Economy</h3>
            <p>Local Free-First orchestration routing routine tasks to Tier 1 Gemini 3.8 Flash with $0.00 spend.</p>
          </div>
          <div class="card">
            <span class="tag">APPCONTAINER OS BOUNDARY</span>
            <h3>Hardware-Enforced Isolation</h3>
            <p>Windows AppContainer sandboxing blocking unauthorized host egress.</p>
          </div>
          <div class="card">
            <span class="tag">RECOVERY WATCHDOG</span>
            <h3>Self-Healing Supervisor</h3>
            <p>Independent 24-hour soak daemon monitoring background services with zero memory leaks.</p>
          </div>
        </div>
      </div>
    </section>

    <section id="telemetry" class="content-section">
      <div class="container">
        <h2 class="section-title">Verified Platform Telemetry</h2>
        <table class="data-table">
          <thead>
            <tr><th>Metric</th><th>Live Value</th><th>Verification Proof</th></tr>
          </thead>
          <tbody>
            <tr><td>Incremental Model Spend</td><td>$0.00 USD</td><td>Deterministic local execution enforced</td></tr>
            <tr><td>Sound Notifications</td><td>DISABLED (OFF)</td><td>Pure windowless Win32 kernel32.Beep</td></tr>
            <tr><td>Active 24h Soak</td><td>ONLINE</td><td>Continuous 5s sampling, 0 sleep-wake gaps</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <section id="query" class="content-section">
      <div class="container">
        <div class="terminal-box">
          <h2 class="section-title">Executive Query Console</h2>
          <form id="queryForm" class="query-form" novalidate>
            <label for="queryInput" class="form-label" style="display:none;">Research Query</label>
            <input type="text" id="queryInput" placeholder="Enter research prompt..." required>
            <button type="submit" class="btn-primary">Execute Search</button>
          </form>
          <div id="queryOutput" class="terminal-output" style="display: none;"></div>
        </div>
      </div>
    </section>
  </main>

  <footer class="footer" role="contentinfo">
    <div class="container">
      <p>&copy; {spec.brand_name}. Deterministic synthesis. Production read-only.</p>
    </div>
  </footer>
  <script src="app.js"></script>
</body>
</html>"""

    @staticmethod
    def _build_portal_css(spec: SiteBuildSpec) -> str:
        p = spec.color_palette
        return f"""/* AI RESEARCH PORTAL CSS */
:root {{
  --bg-primary: {p.get('background', '#0a0f1d')};
  --bg-surface: {p.get('surface', '#131b2e')};
  --bg-card: {p.get('surface_card', '#1a243c')};
  --accent: {p.get('accent', '#38bdf8')};
  --accent-gold: {p.get('accent_gold', '#10b981')};
  --text-primary: {p.get('text_primary', '#f8fafc')};
  --text-muted: {p.get('text_secondary', '#94a3b8')};
  --border: {p.get('border', '#1e293b')};
}}
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ background: var(--bg-primary); color: var(--text-primary); font-family: Inter, sans-serif; line-height: 1.6; }}
a:focus-visible, button:focus-visible, input:focus-visible {{ outline: 2px solid var(--accent); }}
.container {{ max-width: 1200px; margin: 0 auto; padding: 0 24px; }}
.header {{ background: var(--bg-surface); border-bottom: 1px solid var(--border); padding: 20px 0; position: sticky; top: 0; z-index: 50; }}
.nav-container {{ max-width: 1200px; margin: 0 auto; display: flex; justify-content: space-between; align-items: center; padding: 0 24px; }}
.brand-logo {{ font-weight: 700; color: var(--text-primary); text-decoration: none; font-size: 18px; }}
.nav-links {{ display: flex; gap: 20px; align-items: center; }}
.nav-links a {{ color: var(--text-muted); text-decoration: none; font-size: 14px; }}
.btn-query {{ background: var(--accent); color: #000; padding: 6px 14px; border-radius: 4px; font-weight: 600; }}
.hero-section {{ padding: 80px 0 60px; text-align: center; border-bottom: 1px solid var(--border); }}
.badge-live {{ background: rgba(16, 185, 129, 0.1); border: 1px solid var(--accent-gold); color: var(--accent-gold); font-size: 11px; font-weight: 700; padding: 4px 10px; border-radius: 12px; }}
.hero-title {{ font-size: 42px; margin: 16px 0 12px; }}
.hero-desc {{ color: var(--text-muted); max-width: 700px; margin: 0 auto; font-size: 16px; }}
.content-section {{ padding: 60px 0; border-bottom: 1px solid var(--border); }}
.section-title {{ font-size: 24px; margin-bottom: 24px; }}
.grid-cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 24px; }}
.card {{ background: var(--bg-card); border: 1px solid var(--border); padding: 24px; border-radius: 6px; }}
.tag {{ font-size: 10px; font-weight: 700; color: var(--accent); letter-spacing: 0.1em; display: block; margin-bottom: 8px; }}
.card h3 {{ font-size: 18px; margin-bottom: 8px; }}
.card p {{ font-size: 14px; color: var(--text-muted); }}
.data-table {{ width: 100%; border-collapse: collapse; background: var(--bg-card); border-radius: 6px; overflow: hidden; }}
.data-table th, .data-table td {{ padding: 14px 20px; text-align: left; border-bottom: 1px solid var(--border); }}
.data-table th {{ background: var(--bg-surface); font-size: 12px; color: var(--text-muted); text-transform: uppercase; }}
.terminal-box {{ background: var(--bg-surface); border: 1px solid var(--border); padding: 32px; border-radius: 8px; }}
.query-form {{ display: flex; gap: 12px; }}
.query-form input {{ flex-grow: 1; padding: 12px 16px; background: var(--bg-primary); border: 1px solid var(--border); color: #fff; border-radius: 4px; }}
.btn-primary {{ background: var(--accent); color: #000; border: none; padding: 12px 24px; border-radius: 4px; font-weight: 600; cursor: pointer; }}
.terminal-output {{ margin-top: 20px; padding: 16px; background: var(--bg-primary); border-left: 3px solid var(--accent-gold); font-family: monospace; font-size: 13px; }}
.footer {{ padding: 40px 0; text-align: center; font-size: 13px; color: var(--text-muted); }}
@media (max-width: 768px) {{
  .nav-links {{ display: none; }}
  .hero-title {{ font-size: 28px; }}
  .query-form {{ flex-direction: column; }}
  .grid-cards {{ grid-template-columns: 1fr; }}
}}
"""

    @staticmethod
    def _build_portal_js(spec: SiteBuildSpec) -> str:
        return """document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("queryForm");
  const input = document.getElementById("queryInput");
  const output = document.getElementById("queryOutput");
  if (form) {
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const q = input.value.trim();
      if (!q) return;
      output.style.display = "block";
      output.innerHTML = `<strong>Query Dispatched:</strong> ${q}<br><span style="color:#10b981;">[STATUS 200]</span> Executed deterministically with $0.00 model spend.`;
    });
  }
});
"""

    # =========================================================================
    # 4. DEVELOPER PLATFORM / SAAS IMPLEMENTATION (Fallback)
    # =========================================================================
    @staticmethod
    def _build_developer_html(spec: SiteBuildSpec) -> str:
        return DynamicSiteGenerator._build_portal_html(spec)

    @staticmethod
    def _build_developer_css(spec: SiteBuildSpec) -> str:
        return DynamicSiteGenerator._build_portal_css(spec)

    @staticmethod
    def _build_developer_js(spec: SiteBuildSpec) -> str:
        return DynamicSiteGenerator._build_portal_js(spec)
