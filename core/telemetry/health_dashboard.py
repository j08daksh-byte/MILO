"""health_dashboard module - Automated Project Health Metric Dashboard with Visual Proofs."""
from dataclasses import dataclass
from typing import Dict, Any, List, Optional
import datetime
import html
import json

@dataclass
class ProjectHealthMetrics:
    working_set_mb: float
    healthy: bool
    active_soak: bool
    timestamp: Optional[str] = None
    cpu_percent: float = 0.0
    disk_free_gb: float = 0.0
    error_count: int = 0
    passed_tests: int = 0
    total_tests: int = 0

    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()

    def to_summary(self) -> Dict[str, Any]:
        """Convert health metrics to a summarized dictionary."""
        test_pass_rate = 100.0 if self.total_tests == 0 else round((self.passed_tests / self.total_tests) * 100.0, 2)
        status_label = "HEALTHY" if self.healthy else "DEGRADED"
        soak_label = "ACTIVE" if self.active_soak else "IDLE"
        
        return {
            "working_set_mb": round(self.working_set_mb, 2),
            "healthy": self.healthy,
            "active_soak": self.active_soak,
            "status": status_label,
            "soak_status": soak_label,
            "timestamp": self.timestamp,
            "cpu_percent": round(self.cpu_percent, 2),
            "disk_free_gb": round(self.disk_free_gb, 2),
            "error_count": self.error_count,
            "test_pass_rate": test_pass_rate,
            "passed_tests": self.passed_tests,
            "total_tests": self.total_tests
        }


class HealthDashboard:
    """Automated Project Health Metric Dashboard with Visual Proofs generator."""

    def __init__(self, title: str = "Project Health Telemetry Dashboard"):
        self.title = title
        self.history: List[ProjectHealthMetrics] = []

    def record_metrics(self, metrics: ProjectHealthMetrics) -> None:
        """Record a telemetry snapshot."""
        self.history.append(metrics)

    def get_latest_metrics(self) -> Optional[ProjectHealthMetrics]:
        """Return latest recorded metric snapshot."""
        return self.history[-1] if self.history else None

    def render_ascii_proof(self, width: int = 40) -> str:
        """Render an ASCII visual telemetry status card and sparkline."""
        if not self.history:
            return "[No Telemetry Data Recorded]"

        latest = self.history[-1]
        status_tag = "[OK] HEALTHY" if latest.healthy else "[FAIL] UNHEALTHY"
        soak_tag = "RUNNING" if latest.active_soak else "STOPPED"

        lines = [
            "=" * width,
            f"{self.title.center(width)}",
            "=" * width,
            f" Status:      {status_tag}",
            f" Working Set: {latest.working_set_mb:.2f} MB",
            f" Soak Test:   {soak_tag}",
            f" Error Count: {latest.error_count}",
            f" CPU Usage:   {latest.cpu_percent:.1f} %",
            f" Disk Free:   {latest.disk_free_gb:.1f} GB",
            f" Tests:       {latest.passed_tests}/{latest.total_tests}",
            "-" * width,
            " Memory Sparkline:",
            " " + self._generate_sparkline([m.working_set_mb for m in self.history]),
            "=" * width
        ]
        return "\n".join(lines)

    def _generate_sparkline(self, values: List[float]) -> str:
        """Generate Unicode sparkline bars for telemetry trend."""
        if not values:
            return ""
        bars = [" ", "▂", "▃", "▄", "▅", "▆", "▇", "█"]
        min_v = min(values)
        max_v = max(values)
        span = max_v - min_v
        if span == 0:
            return bars[3] * len(values)
        
        result = []
        for v in values: 
            idx = int((v - min_v) / span * (len(bars) - 1))
            idx = max(0, min(len(bars) - 1, idx))
            result.append(bars[idx])
        return "".join(result)

    def render_svg_proof(self, width: int = 600, height: int = 300) -> str:
        """Render SVG visual telemetry proof with trend line graph."""
        if not self.history:
            return (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
                f'<rect width="100%" height="100%" fill="#1e1e2e"/>'
                f'<text x="{width//2}" y="{height//2}" fill="#cdd6f4" font-family="sans-serif" '
                f'font-size="14" text-anchor="middle">No Telemetry Data</text></svg>'
            )

        latest = self.history[-1]
        status_color = "#a6e3a1" if latest.healthy else "#f38ba8"
        status_text = "HEALTHY" if latest.healthy else "DEGRADED"
        soak_color = "#89b4fa" if latest.active_soak else "#6c7086"
        soak_text = "SOAK ACTIVE" if latest.active_soak else "SOAK IDLE"

        margin = 40
        plot_w = width - 2 * margin
        plot_h = height - 120
        plot_top = 80

        values = [m.working_set_mb for m in self.history]
        min_val = min(values)
        max_val = max(values)
        val_range = max_val - min_val if max_val != min_val else 1.0

        points = []
        for i, val in enumerate(values):
            x = margin + (i / max(1, len(values) - 1)) * plot_w if len(values) > 1 else margin + plot_w / 2
            y = plot_top + plot_h - ((val - min_val) / val_range) * plot_h
            points.append(f"{x:.1f},{y:.1f}")

        polyline_points = " ".join(points)

        svg = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
            '<rect width="100%" height="100%" fill="#11111b" rx="10"/>',
            f'<text x="{margin}" y="32" fill="#cdd6f4" font-family="monospace" font-size="16" font-weight="bold">{html.escape(self.title)}</text>',
            f'<rect x="{width - 220}" y="16" width="95" height="24" rx="4" fill="{status_color}" fill-opacity="0.2" stroke="{status_color}" stroke-width="1.5"/>',
            f'<text x="{width - 172.5}" y="32" fill="{status_color}" font-family="monospace" font-size="11" font-weight="bold" text-anchor="middle">{status_text}</text>',
            f'<rect x="{width - 115}" y="16" width="95" height="24" rx="4" fill="{soak_color}" fill-opacity="0.2" stroke="{soak_color}" stroke-width="1.5"/>',
            f'<text x="{width - 67.5}" y="32" fill="{soak_color}" font-family="monospace" font-size="11" font-weight="bold" text-anchor="middle">{soak_text}</text>',
            f'<text x="{margin}" y="55" fill="#a6adc8" font-family="monospace" font-size="11">Latest Memory: {latest.working_set_mb:.2f} MB | Errors: {latest.error_count}</text>',
            f'<rect x="{margin}" y="{plot_top}" width="{plot_w}" height="{plot_h}" fill="#181825" stroke="#313244" stroke-width="1" rx="4"/>',
            f'<polyline fill="none" stroke="#89b4fa" stroke-width="2.5" points="{polyline_points}"/>'
        ]

        for pt in points:
            px, py = pt.split(',')
            svg.append(f'<circle cx="{px}" cy="{py}" r="3.5" fill="#f5c2e7" stroke="#11111b" stroke-width="1"/>')

        svg.append('</svg>')
        return "\n".join(svg)

    def render_html_dashboard(self) -> str:
        """Render self-contained HTML dashboard with SVG visual proof embedded."""
        latest = self.get_latest_metrics()
        svg_content = self.render_svg_proof()
        summary = latest.to_summary() if latest else {}
        summary_json = json.dumps(summary, indent=2)

        return f'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>{html.escape(self.title)}</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0f111a; color: #f8f9fa; margin: 0; padding: 24px; }}
.card {{ background: #1a1c23; border: 1px solid #2e3440; border-radius: 8px; padding: 20px; max-width: 700px; margin: 0 auto; }}
h1 {{ font-size: 20px; margin-bottom: 16px; }}
pre {{ background: #0f111a; padding: 12px; border-radius: 6px; overflow-x: auto; color: #89b4fa; }}
</style>
</head>
<body>
<div class="card">
<h1>{html.escape(self.title)}</h1>
{svg_content}
<h3>Telemetry Summary</h3>
<pre>{html.escape(summary_json)}</pre>
</div>
</body>
</html>'''

    def export_summary(self) -> Dict[str, Any]:
        """Export complete health telemetry report."""
        latest = self.get_latest_metrics()
        return {
            "title": self.title,
            "snapshot_count": len(self.history),
            "latest": latest.to_summary() if latest else None,
            "healthy": latest.healthy if latest else False,
            "active_soak": latest.active_soak if latest else False
        }