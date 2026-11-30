"""
Workstream B: Website Code Generator with Bounded Self-Repair.
Generates responsive HTML5, modern CSS3 Grid/Flexbox, and vanilla ES6 JS.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .models import SiteBuildSpec


class SiteCodeGenerator:
    """Generates responsive web assets and performs bounded self-repair on syntax flaws."""

    @staticmethod
    def generate_site(spec: SiteBuildSpec) -> Dict[str, str]:
        html = SiteCodeGenerator._build_html(spec)
        css = SiteCodeGenerator._build_css(spec)
        js = SiteCodeGenerator._build_js(spec)

        # Automatic error correction pass (bounded repair)
        html_repaired, _ = SiteCodeGenerator.self_repair_html(html)

        return {
            "index.html": html_repaired,
            "styles.css": css,
            "app.js": js,
        }

    @staticmethod
    def self_repair_html(html_content: str, max_attempts: int = 3) -> Tuple[str, List[str]]:
        """Bounded repair for unclosed tags, missing DOCTYPE, or missing viewport meta."""
        repairs: List[str] = []
        content = html_content

        for attempt in range(max_attempts):
            changed = False
            # 1. Ensure <!DOCTYPE html>
            if not re.search(r"<!DOCTYPE\s+html>", content, re.IGNORECASE):
                content = "<!DOCTYPE html>\n" + content
                repairs.append(f"Attempt {attempt+1}: Added missing <!DOCTYPE html>")
                changed = True

            # 2. Ensure viewport meta tag
            if 'name="viewport"' not in content:
                content = content.replace("<head>", '<head>\n  <meta name="viewport" content="width=device-width, initial-scale=1.0">', 1)
                repairs.append(f"Attempt {attempt+1}: Inserted responsive viewport meta tag")
                changed = True

            # 3. Ensure closed </html>
            if "</html>" not in content.lower():
                content = content + "\n</html>"
                repairs.append(f"Attempt {attempt+1}: Appended missing </html> closing tag")
                changed = True

            # 4. Ensure closed </body>
            if "</body>" not in content.lower():
                content = content.replace("</html>", "</body>\n</html>")
                repairs.append(f"Attempt {attempt+1}: Appended missing </body> closing tag")
                changed = True

            if not changed:
                break

        return content, repairs

    @staticmethod
    def _build_html(spec: SiteBuildSpec) -> str:
        colors = spec.color_palette
        return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{spec.brand_name} — {spec.tagline}</title>
  <meta name="description" content="{spec.description}">
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <!-- Header & Navigation -->
  <header class="header">
    <div class="nav-container">
      <a href="#" class="brand-logo">{spec.brand_name}</a>
      <nav class="nav-links">
        <a href="#complications">Complications</a>
        <a href="#specifications">Calibre</a>
        <a href="#craftsmanship">Manufacture</a>
        <a href="#consultation" class="btn-consultation">Inquire</a>
      </nav>
      <button class="mobile-menu-btn" aria-label="Toggle navigation menu">☰</button>
    </div>
  </header>

  <!-- Hero Section -->
  <main>
    <section class="hero-section">
      <div class="hero-overlay"></div>
      <div class="hero-content">
        <span class="hero-tagline">{spec.tagline}</span>
        <h1 class="hero-title">{spec.brand_name}</h1>
        <p class="hero-description">{spec.description}</p>
        <div class="hero-actions">
          <a href="#complications" class="btn btn-primary">Discover Timepieces</a>
          <a href="#consultation" class="btn btn-secondary">Private Atelier</a>
        </div>
      </div>
    </section>

    <!-- Complications Showcase -->
    <section id="complications" class="complications-section">
      <div class="section-container">
        <h2 class="section-title">Celestial Complications</h2>
        <div class="cards-grid">
          <article class="card">
            <div class="card-badge">Grade 5 Titanium</div>
            <h3>Tri-Axial Flying Tourbillon</h3>
            <p>Rotating on three independent axes to completely negate gravitational deviation across all orientations.</p>
          </article>
          <article class="card">
            <div class="card-badge">Muonionalusta Meteorite</div>
            <h3>Astronomical Moonphase</h3>
            <p>Guaranteed mathematical precision accurate to one day every 122.6 years with authentic iron-nickel dial inlay.</p>
          </article>
          <article class="card">
            <div class="card-badge">Constant Force</div>
            <h3>Remontoir d'Égalité</h3>
            <p>Delivering an immutable, uniform pulse of energy to the escapement for unwavering chronometric stability.</p>
          </article>
        </div>
      </div>
    </section>

    <!-- Technical Specifications -->
    <section id="specifications" class="specs-section">
      <div class="section-container">
        <h2 class="section-title">Chronometric Calibre Specifications</h2>
        <table class="specs-table">
          <thead>
            <tr><th>Component</th><th>Manufacture Specification</th><th>Horological Significance</th></tr>
          </thead>
          <tbody>
            <tr><td>Movement</td><td>In-House Calibre NV-01 Manual Wind</td><td>384 hand-finished components, 43 jewels</td></tr>
            <tr><td>Frequency</td><td>21,600 vph (3 Hz)</td><td>Slow, hypnotic cadence optimized for flying tourbillon</td></tr>
            <tr><td>Power Reserve</td><td>72 Hours Twin-Barrel</td><td>Constant torque delivery curve across 3 days</td></tr>
            <tr><td>Case Diameter</td><td>41.5 mm Grade 5 Titanium</td><td>Brushed satin finishing with mirror-polished bevels</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Consultation Modal & Contact -->
    <section id="consultation" class="consultation-section">
      <div class="section-container">
        <h2 class="section-title">Private Commission Atelier</h2>
        <p class="section-subtitle">Annual manufacture limited strictly to 12 bespoke timepieces worldwide.</p>
        <form class="consultation-form" id="consultationForm">
          <div class="form-group">
            <label for="clientName">Full Name</label>
            <input type="text" id="clientName" required placeholder="Lord / Lady / Collector">
          </div>
          <div class="form-group">
            <label for="clientEmail">Direct Email</label>
            <input type="email" id="clientEmail" required placeholder="curator@haute-horlogerie.com">
          </div>
          <div class="form-group">
            <label for="clientMessage">Commission Notes</label>
            <textarea id="clientMessage" rows="4" placeholder="Desired dial material and complication preferences..."></textarea>
          </div>
          <button type="submit" class="btn btn-primary btn-block">Request Private Salon Consultation</button>
        </form>
      </div>
    </section>
  </main>

  <!-- Footer -->
  <footer class="footer">
    <div class="footer-container">
      <p>&copy; {spec.brand_name} Manufacture. All horological patents registered.</p>
      <p class="footer-sub">Zurich — Geneva — London — Singapore</p>
    </div>
  </footer>

  <script src="app.js"></script>
</body>
</html>"""

    @staticmethod
    def _build_css(spec: SiteBuildSpec) -> str:
        c = spec.color_palette
        t = spec.typography
        return f"""/* ==========================================================================
   {spec.brand_name} — Haute Horlogerie Responsive Styling
   ========================================================================== */

:root {{
  --bg-primary: {c.get('background', '#090a0f')};
  --bg-surface: {c.get('surface', '#131722')};
  --accent-cyan: {c.get('accent', '#4fc3f7')};
  --accent-gold: {c.get('accent_gold', '#d4af37')};
  --text-primary: {c.get('text_primary', '#f8fafc')};
  --text-secondary: {c.get('text_secondary', '#94a3b8')};
  --font-heading: {t.get('heading', 'serif')};
  --font-body: {t.get('body', 'sans-serif')};
}}

* {{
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

/* Header Navigation */
.header {{
  position: sticky;
  top: 0;
  background: rgba(9, 10, 15, 0.95);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  z-index: 100;
  padding: 1.25rem 2rem;
}}

.nav-container {{
  max-width: 1200px;
  margin: 0 auto;
  display: flex;
  justify-content: space-between;
  align-items: center;
}}

.brand-logo {{
  font-family: var(--font-heading);
  font-size: 1.5rem;
  letter-spacing: 0.25rem;
  color: var(--accent-gold);
  text-decoration: none;
  font-weight: 700;
}}

.nav-links {{
  display: flex;
  gap: 2rem;
  align-items: center;
}}

.nav-links a {{
  color: var(--text-secondary);
  text-decoration: none;
  font-size: 0.9rem;
  letter-spacing: 0.1rem;
  transition: color 0.2s ease;
}}

.nav-links a:hover {{
  color: var(--accent-cyan);
}}

.mobile-menu-btn {{
  display: none;
  background: none;
  border: none;
  color: var(--text-primary);
  font-size: 1.5rem;
  cursor: pointer;
}}

/* Hero Section */
.hero-section {{
  min-height: 85vh;
  display: flex;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 6rem 2rem;
  position: relative;
  background: radial-gradient(circle at 50% 30%, rgba(79, 195, 247, 0.12) 0%, rgba(9, 10, 15, 1) 70%);
}}

.hero-content {{
  max-width: 800px;
  z-index: 10;
}}

.hero-tagline {{
  display: inline-block;
  font-size: 0.85rem;
  letter-spacing: 0.3rem;
  text-transform: uppercase;
  color: var(--accent-cyan);
  margin-bottom: 1rem;
}}

.hero-title {{
  font-family: var(--font-heading);
  font-size: clamp(2.5rem, 6vw, 4.5rem);
  letter-spacing: 0.35rem;
  margin-bottom: 1.5rem;
  color: var(--text-primary);
}}

.hero-description {{
  color: var(--text-secondary);
  font-size: 1.15rem;
  margin-bottom: 2.5rem;
  line-height: 1.8;
}}

.hero-actions {{
  display: flex;
  gap: 1.5rem;
  justify-content: center;
}}

/* Buttons */
.btn {{
  padding: 0.9rem 2rem;
  font-size: 0.85rem;
  letter-spacing: 0.15rem;
  text-transform: uppercase;
  text-decoration: none;
  border-radius: 2px;
  transition: all 0.3s ease;
  font-weight: 600;
  display: inline-block;
}}

.btn-primary {{
  background: var(--accent-cyan);
  color: #090a0f;
}}

.btn-primary:hover {{
  background: #38bdf8;
  box-shadow: 0 0 20px rgba(79, 195, 247, 0.4);
}}

.btn-secondary {{
  border: 1px solid rgba(255, 255, 255, 0.2);
  color: var(--text-primary);
}}

.btn-secondary:hover {{
  border-color: var(--accent-cyan);
  color: var(--accent-cyan);
}}

/* Complications Section */
.complications-section, .specs-section, .consultation-section {{
  padding: 6rem 2rem;
}}

.section-container {{
  max-width: 1200px;
  margin: 0 auto;
}}

.section-title {{
  font-family: var(--font-heading);
  font-size: 2.25rem;
  letter-spacing: 0.2rem;
  text-align: center;
  margin-bottom: 3.5rem;
  color: var(--accent-gold);
}}

.cards-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 2rem;
}}

.card {{
  background: var(--bg-surface);
  border: 1px solid rgba(255, 255, 255, 0.05);
  padding: 2.5rem;
  border-radius: 4px;
  transition: transform 0.3s ease, border-color 0.3s ease;
}}

.card:hover {{
  transform: translateY(-4px);
  border-color: rgba(79, 195, 247, 0.3);
}}

.card-badge {{
  font-size: 0.75rem;
  letter-spacing: 0.15rem;
  text-transform: uppercase;
  color: var(--accent-cyan);
  margin-bottom: 1rem;
}}

.card h3 {{
  font-family: var(--font-heading);
  font-size: 1.4rem;
  margin-bottom: 1rem;
  color: var(--text-primary);
}}

.card p {{
  color: var(--text-secondary);
  font-size: 0.95rem;
}}

/* Specifications Table */
.specs-table {{
  width: 100%;
  border-collapse: collapse;
  background: var(--bg-surface);
  border-radius: 4px;
  overflow: hidden;
}}

.specs-table th, .specs-table td {{
  padding: 1.25rem 1.75rem;
  text-align: left;
  border-bottom: 1px solid rgba(255, 255, 255, 0.05);
}}

.specs-table th {{
  background: rgba(255, 255, 255, 0.02);
  color: var(--accent-cyan);
  font-size: 0.85rem;
  letter-spacing: 0.15rem;
  text-transform: uppercase;
}}

/* Consultation Form */
.consultation-form {{
  max-width: 600px;
  margin: 0 auto;
  background: var(--bg-surface);
  padding: 3rem;
  border-radius: 4px;
  border: 1px solid rgba(255, 255, 255, 0.05);
}}

.form-group {{
  margin-bottom: 1.5rem;
}}

.form-group label {{
  display: block;
  font-size: 0.85rem;
  letter-spacing: 0.1rem;
  text-transform: uppercase;
  color: var(--text-secondary);
  margin-bottom: 0.5rem;
}}

.form-group input, .form-group textarea {{
  width: 100%;
  padding: 0.9rem;
  background: rgba(0, 0, 0, 0.4);
  border: 1px solid rgba(255, 255, 255, 0.15);
  color: var(--text-primary);
  border-radius: 2px;
}}

.btn-block {{
  width: 100%;
  cursor: pointer;
}}

/* Footer */
.footer {{
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  padding: 3rem 2rem;
  text-align: center;
  color: var(--text-secondary);
  font-size: 0.85rem;
}}

/* Responsive Breakpoints */
@media (max-width: 820px) {{
  .nav-links {{
    display: none;
  }}
  .mobile-menu-btn {{
    display: block;
  }}
  .hero-section {{
    padding: 4rem 1.5rem;
  }}
  .cards-grid {{
    grid-template-columns: 1fr;
  }}
}}

@media (max-width: 480px) {{
  .hero-actions {{
    flex-direction: column;
  }}
  .btn {{
    width: 100%;
  }}
}}
"""

    @staticmethod
    def _build_js(spec: SiteBuildSpec) -> str:
        return f"""// {spec.brand_name} Interactive Client Experience
document.addEventListener("DOMContentLoaded", () => {{
  console.log("{spec.brand_name} manufacture experience initialized.");

  // Mobile menu toggle
  const menuBtn = document.querySelector(".mobile-menu-btn");
  const navLinks = document.querySelector(".nav-links");
  if (menuBtn && navLinks) {{
    menuBtn.addEventListener("click", () => {{
      const isVisible = navLinks.style.display === "flex";
      navLinks.style.display = isVisible ? "none" : "flex";
      navLinks.style.flexDirection = "column";
      navLinks.style.position = "absolute";
      navLinks.style.top = "100%";
      navLinks.style.left = "0";
      navLinks.style.right = "0";
      navLinks.style.background = "#090a0f";
      navLinks.style.padding = "2rem";
    }});
  }}

  // Consultation form validation
  const form = document.getElementById("consultationForm");
  if (form) {{
    form.addEventListener("submit", (e) => {{
      e.preventDefault();
      const email = document.getElementById("clientEmail").value;
      alert(`Thank you. Private atelier curator will contact: ${{email}} within 24 hours.`);
      form.reset();
    }});
  }}
}});
"""
