# SPDX-License-Identifier: GPL-3.0-or-later
"""Compact, themed rich-text tooltips for chart hover details."""
from html import escape


def chart_tooltip_html(text, palette):
    groups = [group.splitlines() for group in str(text or "").split("\n\n") if group.strip()]
    if not groups:
        return ""

    background = escape(str(palette.get("panel", "#ffffff")), quote=True)
    border = escape(str(palette.get("line", "#d9e2ed")), quote=True)
    text_color = escape(str(palette.get("text", "#1e293b")), quote=True)
    muted = escape(str(palette.get("muted", "#475569")), quote=True)
    accent = escape(str(palette.get("accent_text", palette.get("accent", "#2864a8"))), quote=True)
    parts = [
        "<html><body>",
        f"<table cellpadding='8' cellspacing='0' width='360' "
        f"style='background-color:{background}; border:1px solid {border};'>",
    ]

    lead, *sections = groups
    heading = escape(lead[0].strip())
    parts.append(
        f"<tr><td style='color:{muted}; font-size:9pt; border-bottom:1px solid {border};'>"
        f"{heading}</td></tr>"
    )
    if len(lead) > 1:
        metric = "<br>".join(escape(line.strip()) for line in lead[1:])
        parts.append(
            f"<tr><td style='color:{accent}; font-size:10pt; font-weight:600;'>"
            f"{metric}</td></tr>"
        )

    for section in sections:
        if not section:
            continue
        title = escape(section[0].strip())
        body = "<br>".join(escape(line.strip()) for line in section[1:] if line.strip())
        if body:
            content = (
                f"<span style='color:{muted}; font-weight:600;'>{title}</span>"
                f"<br><span style='color:{text_color};'>{body}</span>"
            )
        else:
            content = f"<span style='color:{text_color};'>{title}</span>"
        parts.append(
            f"<tr><td style='border-top:1px solid {border}; padding-top:6px;'>"
            f"{content}</td></tr>"
        )

    parts.extend(("</table>", "</body></html>"))
    return "".join(parts)
