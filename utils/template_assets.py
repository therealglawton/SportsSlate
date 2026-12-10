"""Cache-busting helpers for assets shared by HTML templates."""

import re


def version_pga_assets(html: str, version: str) -> str:
    """Set the version query parameter on PGA leaderboard assets."""
    html = re.sub(
        r'href="/static/css/pga_dev\.css(\?v=[^"]*)?',
        f'href="/static/css/pga_dev.css?v={version}',
        html,
    )
    html = re.sub(
        r'src="/static/js/pga_dev\.js(\?v=[^"]*)?',
        f'src="/static/js/pga_dev.js?v={version}',
        html,
    )
    return html
