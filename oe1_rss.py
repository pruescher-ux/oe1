#!/usr/bin/env python3
"""
Ö1 Themen-Monitor & RSS-Generator
==================================
Holt das Sendeprogramm der ORF Audio-API ab, filtert nach den in config.yaml
definierten Sendungen und generiert:
1. feed.xml   - Reiner Text/Artikel-RSS-Feed für jeden RSS-Reader (NetNewsWire, Feedly, Reeder etc.)
2. index.html - Übersichtliche, ansprechende Webseite mit Zeitraum-Wahl (3, 7, 14, 30 Tage),
                Volltextsuche und Sendungsfiltern.

Benötigt nur die Python 3 Standardbibliothek (kein pip install nötig).
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from html import escape, unescape
from pathlib import Path

# ---------------------------------------------------------------------------
# Config Parser
# ---------------------------------------------------------------------------

def parse_yaml_config(path):
    """Simple YAML parser without external dependencies."""
    config = {
        "feed": {
            "title": "Ö1 Themen-Übersicht",
            "description": "Tägliche Themen ausgewählter Ö1-Sendungen",
            "link": "https://pruescher-ux.github.io/oe1/",
            "language": "de-AT",
        },
        "days_back": 30,
        "output_feed": "feed.xml",
        "output_html": "index.html",
        "shows": [],
    }

    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    current_section = None

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if not line[0].isspace() and ":" in stripped:
            key, _, val = stripped.partition(":")
            key = key.strip()
            val = val.strip().strip('"').strip("'")

            if key == "feed":
                current_section = "feed"
                continue
            elif key == "shows":
                current_section = "shows"
                continue
            elif key == "days_back":
                config["days_back"] = int(val)
                current_section = None
                continue
            elif key in ("output_feed", "output_file"):
                config["output_feed"] = val
                current_section = None
                continue
            elif key == "output_html":
                config["output_html"] = val
                current_section = None
                continue

        if current_section == "feed" and line.startswith("  "):
            key, _, val = stripped.partition(":")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key in config["feed"]:
                config["feed"][key] = val

        if current_section == "shows" and "match:" in stripped:
            match = stripped.split("match:")[-1].strip().strip('"').strip("'")
            if match:
                config["shows"].append(match)

    seen = set()
    unique = []
    for s in config["shows"]:
        lower = s.lower()
        if lower not in seen:
            seen.add(lower)
            unique.append(s)
    config["shows"] = unique

    return config


# ---------------------------------------------------------------------------
# ORF Audio API
# ---------------------------------------------------------------------------

API_BASE = "https://audioapi.orf.at/oe1/api/json/5.0"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

REQUEST_DELAY = 0.15  # seconds between API requests


def api_get(url):
    """Fetch JSON from ORF Audio API."""
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except Exception as e:
        print("  ⚠ API-Fehler für {}: {}".format(url, e), file=sys.stderr)
        return None


def fetch_broadcasts_for_day(date_str):
    """Fetch all broadcasts for a given day (YYYYMMDD)."""
    url = "{}/broadcasts/{}".format(API_BASE, date_str)
    data = api_get(url)
    if data and "payload" in data:
        return data["payload"]
    return []


def fetch_broadcast_detail(broadcast_id):
    """Fetch detailed metadata for a single broadcast."""
    time.sleep(REQUEST_DELAY)
    url = "{}/broadcast/{}".format(API_BASE, broadcast_id)
    data = api_get(url)
    if data and "payload" in data:
        return data["payload"]
    return None


# ---------------------------------------------------------------------------
# Content & Topic Extraction
# ---------------------------------------------------------------------------

def clean_html(text):
    """Strip HTML tags and unescape entities."""
    if not text:
        return ""
    clean = re.sub(r"<[^>]+>", " ", text)
    return unescape(re.sub(r"\s+", " ", clean)).strip()


def parse_topics_and_meta(subtitle, description):
    """Extract individual topics, subtopics, and contributors."""
    raw_sub = subtitle or ""
    clean_sub = clean_html(raw_sub)

    topics = []
    meta_info = []

    if not clean_sub:
        return topics, meta_info

    if "+++" in clean_sub:
        parts = [p.strip() for p in clean_sub.split("+++") if p.strip()]
        for p in parts:
            topics.append(p)
    elif re.search(r"<br\s*/?>", raw_sub, re.IGNORECASE):
        parts = [clean_html(p) for p in re.split(r"<br\s*/?>", raw_sub, flags=re.IGNORECASE)]
        for p in parts:
            if not p:
                continue
            if re.match(r"^(Moderation|Gestaltung|Gäste|Mit):", p, re.IGNORECASE):
                meta_info.append(p)
            else:
                topics.append(p)
    else:
        guest_match = re.search(r"(Gäste:|Mit:|Moderation:|Gestaltung:)(.*)", clean_sub, re.IGNORECASE)
        if guest_match:
            main_topic = clean_sub[:guest_match.start()].strip().rstrip(".")
            if main_topic:
                topics.append(main_topic)
            meta_info.append(guest_match.group(0).strip())
        else:
            topics.append(clean_sub)

    return topics, meta_info


def build_item_content(program_title, episode_title, subtitle, detail_desc):
    """Creates a clear title, structured topic list, and rich text."""
    topics, meta_info = parse_topics_and_meta(subtitle, detail_desc)
    clean_desc = clean_html(detail_desc)
    clean_sub = clean_html(subtitle)

    pt = (program_title or "").strip()
    et = (episode_title or "").strip()
    is_generic = (not et) or (pt and et.lower() == pt.lower())

    if is_generic:
        if len(topics) > 1:
            short_topics = []
            for t in topics:
                t_short = re.split(r"Gestaltung:|Mit:|Gäste:|Moderation:", t, flags=re.IGNORECASE)[0].strip().rstrip(".")
                if t_short:
                    short_topics.append(t_short)
            display_title = "{}: {}".format(pt or et, " | ".join(short_topics))
        elif topics:
            display_title = "{}: {}".format(pt or et, topics[0])
        else:
            display_title = pt or et
    else:
        if topics and len(topics) == 1:
            subtopic = re.split(r"Gäste:|Mit:|Gestaltung:|Moderation:", topics[0], flags=re.IGNORECASE)[0].strip().rstrip(".")
            if subtopic and subtopic.lower() not in et.lower() and len(subtopic) > 3 and len(subtopic) < 75:
                display_title = "{}: {} – {}".format(pt, et, subtopic) if pt else "{} – {}".format(et, subtopic)
            else:
                display_title = "{}: {}".format(pt, et) if pt else et
        else:
            display_title = "{}: {}".format(pt, et) if pt else et

    return display_title, topics, meta_info, clean_desc or clean_sub


def normalize_show_name(raw_name):
    """Normalize show names to avoid duplicate pills due to minor spelling/whitespace differences."""
    name = (raw_name or "").strip()
    # Merge "Journal-Panorama-Klartext" and "Journal-Panorama - Klartext"
    if re.search(r"journal-panorama\s*-\s*klartext", name, re.IGNORECASE):
        return "Journal-Panorama - Klartext"
    # Normalize Digital.Leben
    if re.search(r"digital\.?leben", name, re.IGNORECASE):
        return "Digital.Leben"
    # Normalize Kontext (e.g. "Kontext - Sachbücher & Themen" vs "Kontext - Sachbücher und Themen")
    if re.search(r"^kontext", name, re.IGNORECASE):
        return "Kontext"
    # Normalize Moment (e.g. "Moment" and "Moment - Kulinarium")
    if re.search(r"^moment", name, re.IGNORECASE):
        return "Moment"
    return name


def matches_show(broadcast, show_patterns):
    """Match broadcast against user's configured show list."""
    program_title = (broadcast.get("programTitle") or "").lower()
    link_text = ""
    if broadcast.get("link"):
        link_text = (broadcast["link"].get("text") or "").lower()
    link_url = ""
    if broadcast.get("link") and broadcast["link"].get("url"):
        link_url = broadcast["link"]["url"].lower()
    title = (broadcast.get("title") or "").lower()

    for pattern in show_patterns:
        p = pattern.lower()
        if p in program_title or p in link_text or p in link_url:
            return True
        # Only fall back to episode title if program_title is missing
        if not program_title and p in title:
            return True
    return False


# ---------------------------------------------------------------------------
# RSS 2.0 Feed Generator (News / Article Feed)
# ---------------------------------------------------------------------------

def generate_rss_xml(items, feed_config):
    """Builds clean, standard-compliant RSS 2.0 text/news feed."""
    lines = []
    lines.append('<?xml version="1.0" encoding="utf-8"?>')
    lines.append('<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:atom="http://www.w3.org/2005/Atom">')
    lines.append('  <channel>')
    lines.append('    <title>{}</title>'.format(escape(feed_config["title"])))
    lines.append('    <description>{}</description>'.format(escape(feed_config["description"])))
    lines.append('    <link>{}</link>'.format(escape(feed_config["link"])))
    lines.append('    <language>{}</language>'.format(escape(feed_config["language"])))
    lines.append('    <lastBuildDate>{}</lastBuildDate>'.format(format_datetime(datetime.now(timezone.utc))))
    lines.append('    <generator>oe1-themen-monitor</generator>')

    for item in items:
        lines.append('    <item>')
        lines.append('      <title>{}</title>'.format(escape(item["title"])))
        if item.get("link"):
            lines.append('      <link>{}</link>'.format(escape(item["link"])))
        lines.append('      <guid isPermaLink="false">{}</guid>'.format(escape(item["guid"])))
        if item.get("pub_date"):
            lines.append('      <pubDate>{}</pubDate>'.format(item["pub_date"]))

        desc_html = []
        if item.get("topics"):
            if len(item["topics"]) > 1:
                desc_html.append("<p><strong>📌 Themen dieser Sendung:</strong></p><ul>")
                for t in item["topics"]:
                    desc_html.append("  <li>{}</li>".format(escape(t)))
                desc_html.append("</ul>")
            else:
                desc_html.append("<p><strong>📌 Thema:</strong> {}</p>".format(escape(item["topics"][0])))

        if item.get("meta_info"):
            for m in item["meta_info"]:
                desc_html.append("<p><strong>👥 </strong>{}</p>".format(escape(m)))

        if item.get("description"):
            desc_html.append("<p>{}</p>".format(escape(item["description"])))

        if item.get("link"):
            desc_html.append('<p><a href="{}">🔗 Zur Sendung auf oe1.ORF.at</a></p>'.format(escape(item["link"])))

        content_str = "\n".join(desc_html)
        lines.append('      <description><![CDATA[{}]]></description>'.format(content_str))
        lines.append('      <content:encoded><![CDATA[{}]]></content:encoded>'.format(content_str))
        lines.append('    </item>')

    lines.append('  </channel>')
    lines.append('</rss>')
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# HTML Web Magazine Generator (mit Zeitraum-Auswahl & Volltextsuche)
# ---------------------------------------------------------------------------

GERMAN_DAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
GERMAN_MONTHS = ["", "Jänner", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]

def format_german_date(dt):
    """Format datetime as German string, e.g. 'Mittwoch, 04. November 2026'."""
    day_name = GERMAN_DAYS[dt.weekday()]
    month_name = GERMAN_MONTHS[dt.month]
    return "{}, {:02d}. {} {}".format(day_name, dt.day, month_name, dt.year)


def generate_web_html(items, feed_config, show_patterns):
    """Builds an interactive responsive HTML magazine with time period selector & live search."""
    days_dict = {}
    all_shows = set()

    for item in items:
        dt = item.get("pub_date_dt")
        date_key = dt.strftime("%Y-%m-%d") if dt else "Unbekannt"
        if date_key not in days_dict:
            days_dict[date_key] = {
                "date": dt,
                "days_ago": item.get("days_ago", 0),
                "items": []
            }
        days_dict[date_key]["items"].append(item)
        if item.get("show_name"):
            all_shows.add(item["show_name"])

    sorted_dates = sorted(days_dict.keys(), reverse=True)
    sorted_shows = sorted(list(all_shows))

    html = []
    html.append('<!DOCTYPE html>')
    html.append('<html lang="de">')
    html.append('<head>')
    html.append('  <meta charset="utf-8">')
    html.append('  <meta name="viewport" content="width=device-width, initial-scale=1.0">')
    html.append('  <title>Ö1 Themen-Übersicht</title>')
    html.append('  <link rel="icon" type="image/png" sizes="32x32" href="favicon-32x32.png">')
    html.append('  <link rel="icon" type="image/png" sizes="192x192" href="icon-192.png">')
    html.append('  <link rel="apple-touch-icon" sizes="180x180" href="apple-touch-icon.png">')
    html.append('  <link rel="manifest" href="manifest.json">')
    html.append('  <meta name="apple-mobile-web-app-capable" content="yes">')
    html.append('  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">')
    html.append('  <meta name="apple-mobile-web-app-title" content="Ö1 Monitor">')
    html.append('  <meta name="theme-color" content="#c62828">')
    html.append('  <link rel="alternate" type="application/rss+xml" title="Ö1 Themen RSS" href="feed.xml">')
    html.append('  <style>')
    html.append("""
      :root {
        --primary: #c62828;
        --primary-light: #ffcdd2;
        --primary-hover: #b71c1c;
        --bg: #f7f8fa;
        --card-bg: #ffffff;
        --text: #1f2937;
        --text-muted: #6b7280;
        --border: #e5e7eb;
      }
      * { box-sizing: border-box; }
      body {
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
        background-color: var(--bg);
        color: var(--text);
        margin: 0;
        padding: 0;
        line-height: 1.55;
      }
      header {
        background: #ffffff;
        border-bottom: 2px solid var(--primary);
        padding: 20px 20px 14px;
        position: sticky;
        top: 0;
        z-index: 100;
        box-shadow: 0 2px 10px rgba(0,0,0,0.05);
      }
      .header-content {
        max-width: 950px;
        margin: 0 auto;
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 12px;
      }
      .header-brand {
        display: flex;
        align-items: center;
        gap: 12px;
      }
      .brand-icon {
        width: 42px;
        height: 42px;
        border-radius: 8px;
        box-shadow: 0 2px 6px rgba(0,0,0,0.12);
        flex-shrink: 0;
      }
      h1 { margin: 0; font-size: 1.5rem; color: var(--primary); font-weight: 700; }
      .header-sub { font-size: 0.85rem; color: var(--text-muted); margin-top: 2px; }
      .header-actions {
        display: flex;
        align-items: center;
        gap: 10px;
      }
      .search-box {
        padding: 7px 14px;
        border: 1px solid var(--border);
        border-radius: 20px;
        font-size: 0.88rem;
        width: 220px;
        outline: none;
        transition: border 0.15s ease;
      }
      .search-box:focus { border-color: var(--primary); box-shadow: 0 0 0 2px rgba(198,40,40,0.15); }
      .rss-badge {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        background: #f57c00;
        color: #ffffff;
        padding: 7px 14px;
        border-radius: 20px;
        font-size: 0.82rem;
        font-weight: 600;
        text-decoration: none;
      }
      .rss-badge:hover { background: #e65100; }
      .archive-badge {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        background: #374151;
        color: #ffffff;
        padding: 7px 14px;
        border-radius: 20px;
        font-size: 0.82rem;
        font-weight: 600;
        text-decoration: none;
        white-space: nowrap;
      }
      .archive-badge:hover { background: #1f2937; }
      .controls-bar {
        max-width: 950px;
        margin: 14px auto 0;
        display: flex;
        flex-direction: column;
        gap: 10px;
      }
      .filter-group {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 6px;
      }
      .group-label {
        font-size: 0.78rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        color: var(--text-muted);
        margin-right: 4px;
        min-width: 65px;
      }
      .pill {
        background: #f3f4f6;
        border: 1px solid var(--border);
        border-radius: 16px;
        padding: 4px 11px;
        font-size: 0.82rem;
        cursor: pointer;
        color: #4b5563;
        user-select: none;
        transition: all 0.15s ease;
      }
      .pill:hover { background: #e5e7eb; }
      .pill.active {
        background: var(--primary);
        color: #ffffff;
        border-color: var(--primary);
        font-weight: 600;
      }
      .time-pill.active {
        background: #2563eb;
        border-color: #2563eb;
      }
      .show-pills {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 6px;
      }
      .show-select-wrapper {
        display: none;
        position: relative;
        flex: 1;
        max-width: 340px;
      }
      .show-select {
        width: 100%;
        padding: 8px 34px 8px 12px;
        font-size: 0.88rem;
        font-weight: 500;
        color: var(--text);
        background-color: #ffffff;
        border: 1px solid var(--border);
        border-radius: 8px;
        outline: none;
        appearance: none;
        -webkit-appearance: none;
        cursor: pointer;
        box-shadow: 0 1px 2px rgba(0,0,0,0.04);
        background-image: url("data:image/svg+xml;charset=UTF-8,%3csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%236b7280'%3e%3cpath d='M7 10l5 5 5-5z'/%3e%3c/svg%3e");
        background-repeat: no-repeat;
        background-position: right 10px center;
        background-size: 18px;
      }
      .show-select:focus {
        border-color: var(--primary);
        box-shadow: 0 0 0 2px rgba(198,40,40,0.15);
      }
      @media (max-width: 768px) {
        header {
          padding: 12px 14px 10px;
        }
        .brand-icon {
          width: 34px;
          height: 34px;
        }
        h1 {
          font-size: 1.25rem;
        }
        .header-sub {
          display: none;
        }
        .header-content {
          gap: 8px;
        }
        .header-actions {
          width: 100%;
          display: flex;
          gap: 6px;
        }
        .search-box {
          flex: 1;
          min-width: 0;
          width: 100%;
        }
        .rss-badge, .archive-badge {
          padding: 7px 10px;
          font-size: 0.78rem;
          white-space: nowrap;
          flex-shrink: 0;
        }
        .controls-bar {
          margin-top: 10px;
          gap: 8px;
        }
        .filter-group.timeframe-group {
          overflow-x: auto;
          flex-wrap: nowrap;
          -webkit-overflow-scrolling: touch;
          padding-bottom: 2px;
          margin-right: -14px;
          padding-right: 14px;
        }
        .filter-group.timeframe-group::-webkit-scrollbar {
          display: none;
        }
        .time-pill {
          flex-shrink: 0;
          white-space: nowrap;
        }
        .show-filter-group {
          flex-wrap: nowrap;
        }
        .show-pills {
          display: none !important;
        }
        .show-select-wrapper {
          display: block !important;
          max-width: none;
        }
        .broadcast-card {
          padding: 14px 14px;
        }
        .broadcast-title {
          font-size: 1.05rem;
        }
      }
      .stats-bar {
        max-width: 950px;
        margin: 14px auto 0;
        font-size: 0.82rem;
        color: var(--text-muted);
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 8px;
      }
      .expand-actions {
        display: inline-flex;
        align-items: center;
        gap: 6px;
      }
      .text-btn {
        background: none;
        border: none;
        color: var(--primary);
        font-size: 0.82rem;
        font-weight: 600;
        cursor: pointer;
        padding: 2px 4px;
        text-decoration: underline;
        font-family: inherit;
      }
      .text-btn:hover {
        color: var(--primary-hover);
      }
      .sep {
        color: #d1d5db;
        font-size: 0.75rem;
      }
      main {
        max-width: 950px;
        margin: 24px auto;
        padding: 0 16px;
      }
      .day-section {
        margin-bottom: 36px;
      }
      .day-title {
        font-size: 1.25rem;
        font-weight: 700;
        margin-bottom: 14px;
        padding-bottom: 6px;
        border-bottom: 1px solid #d1d5db;
        color: #111827;
        display: flex;
        align-items: center;
        gap: 8px;
      }
      .broadcast-card {
        background: var(--card-bg);
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 16px 20px;
        margin-bottom: 14px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.03);
        transition: box-shadow 0.2s ease;
      }
      .broadcast-card:hover {
        box-shadow: 0 4px 12px rgba(0,0,0,0.06);
      }
      .card-meta {
        display: flex;
        align-items: center;
        gap: 10px;
        margin-bottom: 6px;
        flex-wrap: wrap;
      }
      .show-badge {
        background: var(--primary-light);
        color: #991b1b;
        font-size: 0.78rem;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 4px;
        text-transform: uppercase;
        letter-spacing: 0.5px;
      }
      .broadcast-time {
        font-size: 0.82rem;
        color: var(--text-muted);
      }
      .broadcast-title {
        font-size: 1.15rem;
        font-weight: 700;
        margin: 4px 0 10px;
        color: #111827;
        line-height: 1.35;
      }
      .topics-list {
        background: #f9fafb;
        border-left: 3px solid var(--primary);
        padding: 10px 14px 10px 24px;
        margin: 12px 0;
        border-radius: 0 6px 6px 0;
      }
      .topics-list strong {
        display: block;
        font-size: 0.82rem;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        color: var(--primary);
        margin-bottom: 6px;
        margin-left: -10px;
      }
      .topics-list ul {
        margin: 0;
        padding-left: 0;
        list-style: none;
      }
      .topics-list li {
        font-size: 0.94rem;
        margin-bottom: 6px;
        position: relative;
        padding-left: 14px;
        color: #1f2937;
      }
      .topics-list li::before {
        content: "•";
        color: var(--primary);
        font-weight: bold;
        position: absolute;
        left: 0;
      }
      .contributors {
        font-size: 0.88rem;
        color: #374151;
        margin: 8px 0;
        padding: 6px 12px;
        background: #f3f4f6;
        border-radius: 4px;
      }
      .description-text {
        font-size: 0.92rem;
        color: #4b5563;
        margin-top: 8px;
        line-height: 1.5;
      }
      .card-footer {
        margin-top: 10px;
        padding-top: 8px;
        border-top: 1px solid #f3f4f6;
        display: flex;
        justify-content: flex-end;
      }
      .oe1-link {
        font-size: 0.84rem;
        color: var(--primary);
        text-decoration: none;
        font-weight: 600;
      }
      .oe1-link:hover { text-decoration: underline; }
      /* Details / Accordion */
      .broadcast-details {
        margin-top: 8px;
      }
      .details-toggle {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        cursor: pointer;
        font-size: 0.82rem;
        font-weight: 600;
        color: var(--primary);
        background: #fef2f2;
        border: 1px solid #fecaca;
        border-radius: 6px;
        padding: 5px 12px;
        user-select: none;
        transition: all 0.15s ease;
        list-style: none;
      }
      .details-toggle::-webkit-details-marker,
      .details-toggle::marker {
        display: none;
      }
      .details-toggle:hover {
        background: #fee2e2;
        border-color: #f87171;
      }
      .broadcast-details[open] .details-toggle {
        background: #f3f4f6;
        border-color: #d1d5db;
        color: #4b5563;
        margin-bottom: 12px;
      }
      .broadcast-details .toggle-label-open { display: none; }
      .broadcast-details .toggle-label-closed { display: inline-flex; align-items: center; gap: 6px; }
      .broadcast-details[open] .toggle-label-open { display: inline-flex; align-items: center; gap: 6px; }
      .broadcast-details[open] .toggle-label-closed { display: none; }
      .details-body {
        animation: fadeIn 0.15s ease-in-out;
      }
      @keyframes fadeIn {
        from { opacity: 0; transform: translateY(-4px); }
        to { opacity: 1; transform: translateY(0); }
      }
      .no-results {
        text-align: center;
        padding: 60px 20px;
        color: var(--text-muted);
        font-size: 1.1rem;
        display: none;
      }
      footer {
        text-align: center;
        padding: 40px 20px;
        color: var(--text-muted);
        font-size: 0.85rem;
        border-top: 1px solid var(--border);
        background: #ffffff;
      }
      footer a { color: var(--primary); text-decoration: none; }
    """)
    html.append('  </style>')
    html.append('</head>')
    html.append('<body>')

    # Header
    html.append('  <header>')
    html.append('    <div class="header-content">')
    html.append('      <div class="header-brand">')
    html.append('        <img src="apple-touch-icon.png" class="brand-icon" alt="Ö1 Logo">')
    html.append('        <div>')
    html.append('          <h1>Ö1 Themen-Monitor</h1>')
    html.append('          <div class="header-sub">Themen & Schwerpunkte ausgewählter Ö1-Sendungen</div>')
    html.append('        </div>')
    html.append('      </div>')
    html.append('      <div class="header-actions">')
    html.append('        <input type="text" id="searchInput" class="search-box" placeholder="🔍 Thema / Begriff suchen..." oninput="applyAllFilters()">')
    html.append('        <a href="archiv.html" class="archive-badge" title="Ältere Sendungen im Archiv durchsuchen">')
    html.append('          <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M20.54 5.23l-1.39-1.68C18.88 3.21 18.47 3 18 3H6c-.47 0-.88.21-1.16.55L3.46 5.23C3.17 5.57 3 6.02 3 6.5V19c0 1.1.9 2 2 2h14c1.1 0 2-.9 2-2V6.5c0-.48-.17-.93-.46-1.27zM12 17.5L6.5 12H10v-2h4v2h3.5L12 17.5zM5.12 5l.81-1h12l.94 1H5.12z"/></svg>')
    html.append('          Archiv')
    html.append('        </a>')
    html.append('        <a href="feed.xml" class="rss-badge" target="_blank" title="In RSS-Reader abonnieren">')
    html.append('          <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><circle cx="6.18" cy="17.82" r="2.18"/><path d="M4 4.44v2.83c7.03 0 12.73 5.7 12.73 12.73h2.83c0-8.59-6.97-15.56-15.56-15.56zm0 5.66v2.83c3.9 0 7.07 3.17 7.07 7.07h2.83c0-5.46-4.44-9.9-9.9-9.9z"/></svg>')
    html.append('          RSS-Feed')
    html.append('        </a>')
    html.append('      </div>')
    html.append('    </div>')

    # Controls Bar (Timeframe & Shows)
    html.append('    <div class="controls-bar">')

    # 1. Timeframe selection
    html.append('      <div class="filter-group timeframe-group">')
    html.append('        <span class="group-label">Zeitraum:</span>')
    html.append('        <button class="pill time-pill" data-days="3" onclick="setTimeframe(3, this)">Letzte 3 Tage</button>')
    html.append('        <button class="pill time-pill" data-days="7" onclick="setTimeframe(7, this)">Letzte 7 Tage</button>')
    html.append('        <button class="pill time-pill active" data-days="14" onclick="setTimeframe(14, this)">Letzte 14 Tage (2 Wochen)</button>')
    html.append('        <button class="pill time-pill" data-days="30" onclick="setTimeframe(30, this)">Voller Monat (30 Tage)</button>')
    html.append('      </div>')

    # 2. Show selection
    html.append('      <div class="filter-group show-filter-group">')
    html.append('        <span class="group-label">Sendung:</span>')
    html.append('        <div class="show-pills">')
    html.append('          <button class="pill show-pill active" data-show="all" onclick="setShowFilter(\'all\')">Alle Sendungen</button>')
    for s in sorted_shows:
        count = sum(1 for it in items if it.get("show_name") == s)
        html.append('          <button class="pill show-pill" data-show="{}" onclick="setShowFilter(\'{}\')">{}</button>'.format(
            escape(s), escape(s), escape(s)
        ))
    html.append('        </div>')
    html.append('        <div class="show-select-wrapper">')
    html.append('          <select id="showSelect" class="show-select" onchange="setShowFilter(this.value)" aria-label="Sendung auswählen">')
    html.append('            <option value="all">📻 Alle Sendungen ({})</option>'.format(len(items)))
    for s in sorted_shows:
        count = sum(1 for it in items if it.get("show_name") == s)
        html.append('            <option value="{}">{} ({})</option>'.format(
            escape(s), escape(s), count
        ))
    html.append('          </select>')
    html.append('        </div>')
    html.append('      </div>')

    html.append('    </div>')

    # Stats
    html.append('    <div class="stats-bar">')
    html.append('      <span id="counterText">Lade Beiträge...</span>')
    html.append('      <div class="expand-actions">')
    html.append('        <button type="button" class="text-btn" onclick="toggleAllDetails(true)">Alle aufklappen</button>')
    html.append('        <span class="sep">•</span>')
    html.append('        <button type="button" class="text-btn" onclick="toggleAllDetails(false)">Alle zuklappen</button>')
    html.append('      </div>')
    html.append('    </div>')
    html.append('  </header>')

    # Main content
    html.append('  <main>')
    html.append('    <div id="noResults" class="no-results">Keine passenden Sendungen für diese Auswahl gefunden.</div>')

    for date_key in sorted_dates:
        day_data = days_dict[date_key]
        dt = day_data["date"]
        days_ago = day_data["days_ago"]
        date_title = format_german_date(dt) if dt else date_key

        html.append('    <section class="day-section" data-date="{}" data-days-ago="{}">'.format(date_key, days_ago))
        html.append('      <h2 class="day-title">📅 {}</h2>'.format(escape(date_title)))

        for item in day_data["items"]:
            show_name = item.get("show_name", "")
            search_corpus = " ".join([
                item.get("title", ""),
                " ".join(item.get("topics", [])),
                " ".join(item.get("meta_info", [])),
                item.get("description", "")
            ]).lower()

            html.append('      <article class="broadcast-card" data-show="{}" data-days-ago="{}" data-search="{}">'.format(
                escape(show_name), days_ago, escape(search_corpus)
            ))
            html.append('        <div class="card-meta">')
            html.append('          <span class="show-badge">{}</span>'.format(escape(show_name)))
            if item.get("time_str"):
                html.append('          <span class="broadcast-time">🕒 {}</span>'.format(escape(item["time_str"])))
            html.append('        </div>')

            html.append('        <h3 class="broadcast-title">{}</h3>'.format(escape(item["title"])))

            has_details = bool(item.get("topics") or item.get("meta_info") or item.get("description") or item.get("link"))
            if has_details:
                html.append('        <details class="broadcast-details">')
                html.append('          <summary class="details-toggle">')
                html.append('            <span class="toggle-label-closed">')
                html.append('              <svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>')
                html.append('              Details &amp; Themen anzeigen')
                html.append('            </span>')
                html.append('            <span class="toggle-label-open">')
                html.append('              <svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor"><path d="M7.41 8.59L12 13.17l4.59-4.58L18 10l-6 6-6-6 1.41-1.41z"/></svg>')
                html.append('              Details verbergen')
                html.append('            </span>')
                html.append('          </summary>')
                html.append('          <div class="details-body">')

                if item.get("topics"):
                    html.append('            <div class="topics-list">')
                    if len(item["topics"]) > 1:
                        html.append('              <strong>Themen dieser Sendung:</strong>')
                        html.append('              <ul>')
                        for t in item["topics"]:
                            html.append('                <li>{}</li>'.format(escape(t)))
                        html.append('              </ul>')
                    else:
                        html.append('              <strong>Thema:</strong>')
                        html.append('              <div>{}</div>'.format(escape(item["topics"][0])))
                    html.append('            </div>')

                if item.get("meta_info"):
                    for m in item["meta_info"]:
                        html.append('            <div class="contributors">👥 {}</div>'.format(escape(m)))

                if item.get("description"):
                    html.append('            <div class="description-text">{}</div>'.format(escape(item["description"])))

                if item.get("link"):
                    html.append('            <div class="card-footer">')
                    html.append('              <a href="{}" target="_blank" rel="noopener" class="oe1-link">Zur Sendung auf oe1.ORF.at ↗</a>'.format(escape(item["link"])))
                    html.append('            </div>')

                html.append('          </div>')
                html.append('        </details>')

            html.append('      </article>')

        html.append('    </section>')

    html.append('  </main>')

    # Footer
    html.append('  <footer>')
    html.append('    <p>Aktualisiert: {} Uhr (UTC)</p>'.format(datetime.now(timezone.utc).strftime("%d.%m.%Y um %H:%M")))
    html.append('    <p>Datenquelle: <a href="https://oe1.orf.at" target="_blank">Österreich 1 / ORF Audio-API</a></p>')
    html.append('  </footer>')

    # Interactive Client-Side JavaScript
    html.append("""
  <script>
    let currentTimeframe = 14; // Default: 14 days
    let currentShow = 'all';
    let previousSearch = '';

    // Restore saved timeframe if available
    try {
      const savedTf = localStorage.getItem('oe1_timeframe');
      if (savedTf) {
        currentTimeframe = parseInt(savedTf, 10);
        document.querySelectorAll('.time-pill').forEach(btn => {
          if (parseInt(btn.getAttribute('data-days'), 10) === currentTimeframe) {
            document.querySelectorAll('.time-pill').forEach(p => p.classList.remove('active'));
            btn.classList.add('active');
          }
        });
      }
    } catch(e) {}

    function toggleAllDetails(open) {
      document.querySelectorAll('.broadcast-card').forEach(card => {
        if (card.style.display !== 'none') {
          const details = card.querySelector('.broadcast-details');
          if (details) details.open = open;
        }
      });
    }

    function setTimeframe(days, button) {
      currentTimeframe = days;
      try { localStorage.setItem('oe1_timeframe', days); } catch(e) {}
      document.querySelectorAll('.time-pill').forEach(p => p.classList.remove('active'));
      button.classList.add('active');
      applyAllFilters();
    }

    function setShowFilter(showName) {
      currentShow = showName;

      // Update desktop pills
      document.querySelectorAll('.show-pill').forEach(btn => {
        if (btn.getAttribute('data-show') === showName) {
          btn.classList.add('active');
        } else {
          btn.classList.remove('active');
        }
      });

      // Update mobile select
      const select = document.getElementById('showSelect');
      if (select && select.value !== showName) {
        select.value = showName;
      }

      applyAllFilters();
    }

    function applyAllFilters() {
      const searchQuery = (document.getElementById('searchInput').value || '').trim().toLowerCase();
      const cards = document.querySelectorAll('.broadcast-card');
      const sections = document.querySelectorAll('.day-section');
      let visibleCount = 0;

      cards.forEach(card => {
        const daysAgo = parseInt(card.getAttribute('data-days-ago'), 10);
        const cardShow = card.getAttribute('data-show');
        const cardSearch = card.getAttribute('data-search') || '';

        const matchTime = daysAgo < currentTimeframe;
        const matchShow = (currentShow === 'all' || cardShow === currentShow);
        const matchSearch = (!searchQuery || cardSearch.includes(searchQuery));

        if (matchTime && matchShow && matchSearch) {
          card.style.display = 'block';
          visibleCount++;
        } else {
          card.style.display = 'none';
        }
      });

      // Auto-expand details when user enters a search query
      if (searchQuery) {
        cards.forEach(card => {
          if (card.style.display !== 'none') {
            const d = card.querySelector('.broadcast-details');
            if (d) d.open = true;
          }
        });
      } else if (previousSearch && !searchQuery) {
        // Reset/close details when search was cleared
        cards.forEach(card => {
          const d = card.querySelector('.broadcast-details');
          if (d) d.open = false;
        });
      }
      previousSearch = searchQuery;

      // Show/hide date sections
      sections.forEach(sec => {
        const daysAgo = parseInt(sec.getAttribute('data-days-ago'), 10);
        if (daysAgo >= currentTimeframe) {
          sec.style.display = 'none';
          return;
        }
        let hasVisible = false;
        sec.querySelectorAll('.broadcast-card').forEach(c => {
          if (c.style.display !== 'none') hasVisible = true;
        });
        sec.style.display = hasVisible ? 'block' : 'none';
      });

      // Update counter
      const counter = document.getElementById('counterText');
      if (counter) {
        const showLabel = (currentShow === 'all') ? '' : ` • ${currentShow}`;
        counter.innerText = `${visibleCount} Beiträge${showLabel} (${currentTimeframe} Tage)`;
      }

      // No results message
      const noRes = document.getElementById('noResults');
      if (noRes) {
        noRes.style.display = (visibleCount === 0) ? 'block' : 'none';
      }
    }

    // Run filters on load
    applyAllFilters();
  </script>
    """)
    html.append('</body>')
    html.append('</html>')

    return "\n".join(html)


# ---------------------------------------------------------------------------
# Archive Storage & HTML Generators (Monats-Unterseiten & Monatsfilter)
# ---------------------------------------------------------------------------

def format_german_month(month_key):
    """Format 'YYYY-MM' as German string, e.g. 'November 2026'."""
    try:
        year_str, month_str = month_key.split("-")
        month_num = int(month_str)
        if 1 <= month_num <= 12:
            return "{} {}".format(GERMAN_MONTHS[month_num], year_str)
    except (ValueError, IndexError):
        pass
    return month_key


def item_dedup_key(rec):
    """Return stable deduplication key for an archive record."""
    guid = (rec.get("guid") or "").strip()
    if guid and guid != "oe1-":
        return guid
    return "{}|{}|{}".format(
        rec.get("date_key", ""),
        (rec.get("show_name") or "").strip().lower(),
        (rec.get("title") or "").strip().lower(),
    )


def item_to_archive_record(item):
    """Convert an in-memory broadcast item into a JSON-serializable archive record."""
    dt = item.get("pub_date_dt")
    pub_date_iso = dt.isoformat() if dt else ""
    date_key = item.get("date_key") or (dt.strftime("%Y-%m-%d") if dt else "Unbekannt")
    return {
        "guid": item.get("guid", ""),
        "title": item.get("title", ""),
        "show_name": item.get("show_name", ""),
        "topics": list(item.get("topics") or []),
        "meta_info": list(item.get("meta_info") or []),
        "description": item.get("description", ""),
        "link": item.get("link", ""),
        "pub_date": item.get("pub_date", ""),
        "pub_date_iso": pub_date_iso,
        "date_key": date_key,
        "time_str": item.get("time_str", ""),
    }


def parse_iso_datetime(iso_str):
    """Parse ISO timestamp string into aware datetime or None."""
    if not iso_str:
        return None
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _is_richer_record(existing, incoming):
    """Merge incoming record into existing without losing fields on partial API failures."""
    merged = dict(existing)
    for key in ("title", "show_name", "link", "pub_date", "pub_date_iso", "date_key", "time_str", "guid"):
        val = incoming.get(key)
        if val:
            merged[key] = val

    # Keep non-empty / richer list & description fields
    if incoming.get("topics"):
        merged["topics"] = list(incoming["topics"])
    elif existing.get("topics"):
        merged["topics"] = list(existing["topics"])

    if incoming.get("meta_info"):
        merged["meta_info"] = list(incoming["meta_info"])
    elif existing.get("meta_info"):
        merged["meta_info"] = list(existing["meta_info"])

    inc_desc = (incoming.get("description") or "").strip()
    ext_desc = (existing.get("description") or "").strip()
    if inc_desc and (len(inc_desc) >= len(ext_desc) or not ext_desc):
        merged["description"] = inc_desc
    elif ext_desc:
        merged["description"] = ext_desc

    if merged.get("show_name"):
        merged["show_name"] = normalize_show_name(merged["show_name"])
    return merged


def load_archive_months(archive_dir):
    """Load all archive/YYYY-MM.json files into a dict {month_key: [records]}."""
    months_data = {}
    if not os.path.isdir(archive_dir):
        return months_data

    for entry in sorted(os.listdir(archive_dir)):
        if not re.match(r"^\d{4}-\d{2}\.json$", entry):
            continue
        month_key = entry[:-5]
        file_path = os.path.join(archive_dir, entry)
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                months_data[month_key] = data
        except Exception as e:
            print("  ⚠ Archiv-Fehler beim Lesen von {}: {}".format(file_path, e), file=sys.stderr)
    return months_data


def _sort_month_records(records):
    """Sort records newest-first."""
    return sorted(
        records,
        key=lambda r: (r.get("pub_date_iso") or r.get("date_key") or "", r.get("guid") or ""),
        reverse=True,
    )


def merge_items_into_archive(archive_dir, fresh_items):
    """Merge newly fetched items into monthly archive JSON files without deleting older entries."""
    os.makedirs(archive_dir, exist_ok=True)
    months_data = load_archive_months(archive_dir)
    updated_months = set()

    # Build lookup index per month
    month_maps = {}
    for mk, recs in months_data.items():
        month_maps[mk] = {item_dedup_key(r): r for r in recs}

    for item in fresh_items:
        rec = item_to_archive_record(item)
        date_key = rec.get("date_key") or ""
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_key):
            continue
        mk = date_key[:7]
        if mk not in month_maps:
            month_maps[mk] = {}

        key = item_dedup_key(rec)
        if key in month_maps[mk]:
            merged = _is_richer_record(month_maps[mk][key], rec)
            if merged != month_maps[mk][key]:
                month_maps[mk][key] = merged
                updated_months.add(mk)
        else:
            month_maps[mk][key] = rec
            updated_months.add(mk)

    # Save sorted lists back
    for mk, mapping in month_maps.items():
        sorted_recs = _sort_month_records(list(mapping.values()))
        months_data[mk] = sorted_recs
        out_path = os.path.join(archive_dir, "{}.json".format(mk))
        if mk in updated_months or not os.path.exists(out_path):
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(sorted_recs, f, ensure_ascii=False, indent=2)

    return months_data, sorted(list(updated_months))


def build_archive_index_meta(months_data, today_date_str, cutoff_days=30):
    """Build archive index metadata sorted newest month first."""
    today_dt = datetime.strptime(today_date_str, "%Y-%m-%d").date()
    cutoff_date_str = (today_dt - timedelta(days=cutoff_days - 1)).strftime("%Y-%m-%d")

    months_meta = []
    total_items = 0
    total_archived = 0
    all_shows = set()

    for mk in sorted(months_data.keys(), reverse=True):
        recs = months_data[mk]
        if not recs:
            continue
        dates = sorted([r.get("date_key", "") for r in recs if re.match(r"^\d{4}-\d{2}-\d{2}$", r.get("date_key", ""))])
        date_from = dates[0] if dates else ""
        date_to = dates[-1] if dates else ""
        archived_count = sum(1 for r in recs if r.get("date_key", "") and r.get("date_key", "") < cutoff_date_str)
        is_fully_archived = bool(date_to and date_to < cutoff_date_str)
        is_current_only = bool(archived_count == 0)

        for r in recs:
            if r.get("show_name"):
                all_shows.add(r["show_name"])

        year_val = int(mk.split("-")[0]) if "-" in mk else 0
        total_items += len(recs)
        total_archived += archived_count

        months_meta.append({
            "month": mk,
            "label": format_german_month(mk),
            "year": year_val,
            "count": len(recs),
            "archived_count": archived_count,
            "file": "archive/{}.json".format(mk),
            "page": "archiv/{}.html".format(mk),
            "date_from": date_from,
            "date_to": date_to,
            "is_fully_archived": is_fully_archived,
            "is_current_only": is_current_only,
        })

    return {
        "updated_utc": datetime.now(timezone.utc).strftime("%d.%m.%Y um %H:%M"),
        "today_date": today_date_str,
        "cutoff_date": cutoff_date_str,
        "cutoff_days": cutoff_days,
        "total_items": total_items,
        "total_archived": total_archived,
        "shows": sorted(list(all_shows)),
        "months": months_meta,
    }


def _shared_archive_styles():
    """Shared CSS matching the main Ö1 Themen-Monitor aesthetic."""
    return """
      :root {
        --primary: #c62828;
        --primary-light: #ffcdd2;
        --primary-hover: #b71c1c;
        --bg: #f7f8fa;
        --card-bg: #ffffff;
        --text: #1f2937;
        --text-muted: #6b7280;
        --border: #e5e7eb;
      }
      * { box-sizing: border-box; }
      body {
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
        background-color: var(--bg);
        color: var(--text);
        margin: 0;
        padding: 0;
        line-height: 1.55;
      }
      header {
        background: #ffffff;
        border-bottom: 2px solid var(--primary);
        padding: 20px 20px 14px;
        position: sticky;
        top: 0;
        z-index: 100;
        box-shadow: 0 2px 10px rgba(0,0,0,0.05);
      }
      .header-content {
        max-width: 950px;
        margin: 0 auto;
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 12px;
      }
      .header-brand {
        display: flex;
        align-items: center;
        gap: 12px;
        text-decoration: none;
        color: inherit;
      }
      .brand-icon {
        width: 42px;
        height: 42px;
        border-radius: 8px;
        box-shadow: 0 2px 6px rgba(0,0,0,0.12);
        flex-shrink: 0;
      }
      h1 { margin: 0; font-size: 1.5rem; color: var(--primary); font-weight: 700; }
      .header-sub { font-size: 0.85rem; color: var(--text-muted); margin-top: 2px; }
      .header-actions {
        display: flex;
        align-items: center;
        gap: 8px;
      }
      .search-box {
        padding: 7px 14px;
        border: 1px solid var(--border);
        border-radius: 20px;
        font-size: 0.88rem;
        width: 220px;
        outline: none;
        transition: border 0.15s ease;
      }
      .search-box:focus { border-color: var(--primary); box-shadow: 0 0 0 2px rgba(198,40,40,0.15); }
      .nav-badge, .rss-badge {
        display: inline-flex;
        align-items: center;
        gap: 5px;
        padding: 7px 14px;
        border-radius: 20px;
        font-size: 0.82rem;
        font-weight: 600;
        text-decoration: none;
        white-space: nowrap;
      }
      .nav-badge {
        background: #374151;
        color: #ffffff;
      }
      .nav-badge:hover { background: #1f2937; }
      .rss-badge {
        background: #f57c00;
        color: #ffffff;
      }
      .rss-badge:hover { background: #e65100; }
      .controls-bar {
        max-width: 950px;
        margin: 14px auto 0;
        display: flex;
        flex-direction: column;
        gap: 10px;
      }
      .filter-group {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 6px;
      }
      .group-label {
        font-size: 0.78rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        color: var(--text-muted);
        margin-right: 4px;
        min-width: 65px;
      }
      .pill {
        background: #f3f4f6;
        border: 1px solid var(--border);
        border-radius: 16px;
        padding: 4px 11px;
        font-size: 0.82rem;
        cursor: pointer;
        color: #4b5563;
        user-select: none;
        transition: all 0.15s ease;
        text-decoration: none;
        display: inline-flex;
        align-items: center;
        gap: 4px;
        font-family: inherit;
      }
      .pill:hover { background: #e5e7eb; }
      .pill.active {
        background: var(--primary);
        color: #ffffff;
        border-color: var(--primary);
        font-weight: 600;
      }
      .month-pill.active {
        background: #2563eb;
        border-color: #2563eb;
      }
      .toggle-older-pill.active {
        background: #0f766e;
        border-color: #0f766e;
        color: #ffffff;
      }
      .show-pills, .month-pills {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 6px;
      }
      .filter-select {
        padding: 6px 32px 6px 12px;
        font-size: 0.86rem;
        font-weight: 500;
        color: var(--text);
        background-color: #ffffff;
        border: 1px solid var(--border);
        border-radius: 8px;
        outline: none;
        appearance: none;
        -webkit-appearance: none;
        cursor: pointer;
        box-shadow: 0 1px 2px rgba(0,0,0,0.04);
        background-image: url("data:image/svg+xml;charset=UTF-8,%3csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='%236b7280'%3e%3cpath d='M7 10l5 5 5-5z'/%3e%3c/svg%3e");
        background-repeat: no-repeat;
        background-position: right 8px center;
        background-size: 18px;
      }
      .filter-select:focus {
        border-color: var(--primary);
        box-shadow: 0 0 0 2px rgba(198,40,40,0.15);
      }
      .show-select-wrapper {
        display: none;
        position: relative;
        flex: 1;
        max-width: 340px;
      }
      .show-select {
        width: 100%;
      }
      .stats-bar {
        max-width: 950px;
        margin: 14px auto 0;
        font-size: 0.82rem;
        color: var(--text-muted);
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 8px;
      }
      .expand-actions {
        display: inline-flex;
        align-items: center;
        gap: 6px;
      }
      .text-btn {
        background: none;
        border: none;
        color: var(--primary);
        font-size: 0.82rem;
        font-weight: 600;
        cursor: pointer;
        padding: 2px 4px;
        text-decoration: underline;
        font-family: inherit;
      }
      .text-btn:hover { color: var(--primary-hover); }
      .sep { color: #d1d5db; font-size: 0.75rem; }
      main {
        max-width: 950px;
        margin: 24px auto;
        padding: 0 16px;
      }
      .archive-overview {
        background: #ffffff;
        border: 1px solid var(--border);
        border-radius: 10px;
        padding: 18px 20px;
        margin-bottom: 28px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.03);
      }
      .archive-overview-title {
        margin: 0 0 4px;
        font-size: 1.05rem;
        font-weight: 700;
        color: #111827;
      }
      .archive-overview-sub {
        margin: 0 0 14px;
        font-size: 0.84rem;
        color: var(--text-muted);
      }
      .year-heading {
        font-size: 0.82rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.6px;
        color: var(--text-muted);
        margin: 14px 0 8px;
      }
      .year-heading:first-of-type { margin-top: 6px; }
      .months-grid {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
        gap: 10px;
      }
      .month-card {
        display: flex;
        flex-direction: column;
        gap: 4px;
        padding: 12px 14px;
        background: #f9fafb;
        border: 1px solid var(--border);
        border-radius: 8px;
        text-decoration: none;
        color: var(--text);
        transition: all 0.15s ease;
      }
      .month-card:hover {
        border-color: var(--primary);
        background: #fff5f5;
        transform: translateY(-1px);
        box-shadow: 0 3px 8px rgba(0,0,0,0.05);
      }
      .month-card-title {
        font-size: 0.96rem;
        font-weight: 700;
        color: #111827;
      }
      .month-card-meta {
        font-size: 0.8rem;
        color: var(--text-muted);
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 6px;
      }
      .status-tag {
        font-size: 0.68rem;
        font-weight: 700;
        padding: 2px 6px;
        border-radius: 4px;
        text-transform: uppercase;
        letter-spacing: 0.3px;
        white-space: nowrap;
      }
      .status-archived {
        background: #e5e7eb;
        color: #374151;
      }
      .status-mixed {
        background: #dbeafe;
        color: #1d4ed8;
      }
      .status-current {
        background: #fef3c7;
        color: #92400e;
      }
      .month-nav {
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 10px;
        margin-bottom: 20px;
        padding: 10px 14px;
        background: #ffffff;
        border: 1px solid var(--border);
        border-radius: 8px;
      }
      .month-nav-link {
        font-size: 0.85rem;
        font-weight: 600;
        color: var(--primary);
        text-decoration: none;
        padding: 4px 8px;
        border-radius: 6px;
      }
      .month-nav-link:hover { background: #fef2f2; }
      .month-nav-disabled {
        font-size: 0.85rem;
        color: #9ca3af;
        padding: 4px 8px;
      }
      .day-section { margin-bottom: 36px; }
      .day-title {
        font-size: 1.25rem;
        font-weight: 700;
        margin-bottom: 14px;
        padding-bottom: 6px;
        border-bottom: 1px solid #d1d5db;
        color: #111827;
        display: flex;
        align-items: center;
        gap: 8px;
      }
      .broadcast-card {
        background: var(--card-bg);
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 16px 20px;
        margin-bottom: 14px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.03);
        transition: box-shadow 0.2s ease;
      }
      .broadcast-card:hover { box-shadow: 0 4px 12px rgba(0,0,0,0.06); }
      .card-meta {
        display: flex;
        align-items: center;
        gap: 10px;
        margin-bottom: 6px;
        flex-wrap: wrap;
      }
      .show-badge {
        background: var(--primary-light);
        color: #991b1b;
        font-size: 0.78rem;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 4px;
        text-transform: uppercase;
        letter-spacing: 0.5px;
      }
      .broadcast-time {
        font-size: 0.82rem;
        color: var(--text-muted);
      }
      .broadcast-title {
        font-size: 1.15rem;
        font-weight: 700;
        margin: 4px 0 10px;
        color: #111827;
        line-height: 1.35;
      }
      .topics-list {
        background: #f9fafb;
        border-left: 3px solid var(--primary);
        padding: 10px 14px 10px 24px;
        margin: 12px 0;
        border-radius: 0 6px 6px 0;
      }
      .topics-list strong {
        display: block;
        font-size: 0.82rem;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        color: var(--primary);
        margin-bottom: 6px;
        margin-left: -10px;
      }
      .topics-list ul { margin: 0; padding-left: 0; list-style: none; }
      .topics-list li {
        font-size: 0.94rem;
        margin-bottom: 6px;
        position: relative;
        padding-left: 14px;
        color: #1f2937;
      }
      .topics-list li::before {
        content: "•";
        color: var(--primary);
        font-weight: bold;
        position: absolute;
        left: 0;
      }
      .contributors {
        font-size: 0.88rem;
        color: #374151;
        margin: 8px 0;
        padding: 6px 12px;
        background: #f3f4f6;
        border-radius: 4px;
      }
      .description-text {
        font-size: 0.92rem;
        color: #4b5563;
        margin-top: 8px;
        line-height: 1.5;
      }
      .card-footer {
        margin-top: 10px;
        padding-top: 8px;
        border-top: 1px solid #f3f4f6;
        display: flex;
        justify-content: flex-end;
      }
      .oe1-link {
        font-size: 0.84rem;
        color: var(--primary);
        text-decoration: none;
        font-weight: 600;
      }
      .oe1-link:hover { text-decoration: underline; }
      .broadcast-details { margin-top: 8px; }
      .details-toggle {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        cursor: pointer;
        font-size: 0.82rem;
        font-weight: 600;
        color: var(--primary);
        background: #fef2f2;
        border: 1px solid #fecaca;
        border-radius: 6px;
        padding: 5px 12px;
        user-select: none;
        transition: all 0.15s ease;
        list-style: none;
      }
      .details-toggle::-webkit-details-marker,
      .details-toggle::marker { display: none; }
      .details-toggle:hover { background: #fee2e2; border-color: #f87171; }
      .broadcast-details[open] .details-toggle {
        background: #f3f4f6;
        border-color: #d1d5db;
        color: #4b5563;
        margin-bottom: 12px;
      }
      .broadcast-details .toggle-label-open { display: none; }
      .broadcast-details .toggle-label-closed { display: inline-flex; align-items: center; gap: 6px; }
      .broadcast-details[open] .toggle-label-open { display: inline-flex; align-items: center; gap: 6px; }
      .broadcast-details[open] .toggle-label-closed { display: none; }
      .details-body { animation: fadeIn 0.15s ease-in-out; }
      @keyframes fadeIn {
        from { opacity: 0; transform: translateY(-4px); }
        to { opacity: 1; transform: translateY(0); }
      }
      .no-results, .loading-state {
        text-align: center;
        padding: 50px 20px;
        color: var(--text-muted);
        font-size: 1rem;
      }
      .no-results { display: none; }
      footer {
        text-align: center;
        padding: 40px 20px;
        color: var(--text-muted);
        font-size: 0.85rem;
        border-top: 1px solid var(--border);
        background: #ffffff;
      }
      footer a { color: var(--primary); text-decoration: none; }
      @media (max-width: 768px) {
        header { padding: 12px 14px 10px; }
        .brand-icon { width: 34px; height: 34px; }
        h1 { font-size: 1.2rem; }
        .header-sub { display: none; }
        .header-content { gap: 8px; }
        .header-actions { width: 100%; display: flex; gap: 6px; }
        .search-box { flex: 1; min-width: 0; width: 100%; }
        .nav-badge, .rss-badge { padding: 7px 10px; font-size: 0.78rem; flex-shrink: 0; }
        .controls-bar { margin-top: 10px; gap: 8px; }
        .show-filter-group { flex-wrap: nowrap; }
        .show-pills { display: none !important; }
        .show-select-wrapper { display: block !important; max-width: none; }
        .month-pills { display: none !important; }
        .broadcast-card { padding: 14px 14px; }
        .broadcast-title { font-size: 1.05rem; }
        .months-grid { grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); }
      }
    """


def generate_archive_month_html(month_key, month_records, all_months_meta, feed_config, cutoff_date_str):
    """Build a standalone static HTML subpage for one archived month (archiv/YYYY-MM.html)."""
    month_label = format_german_month(month_key)
    days_dict = {}
    all_shows = set()

    for rec in month_records:
        date_key = rec.get("date_key") or "Unbekannt"
        if date_key not in days_dict:
            dt = parse_iso_datetime(rec.get("pub_date_iso"))
            if not dt and re.match(r"^\d{4}-\d{2}-\d{2}$", date_key):
                dt = datetime.strptime(date_key, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            days_dict[date_key] = {"date": dt, "items": []}
        days_dict[date_key]["items"].append(rec)
        if rec.get("show_name"):
            all_shows.add(rec["show_name"])

    sorted_dates = sorted(days_dict.keys(), reverse=True)
    sorted_shows = sorted(list(all_shows))

    # Determine prev (older) and next (newer) month links
    ordered = [m["month"] for m in all_months_meta]  # newest first
    idx = ordered.index(month_key) if month_key in ordered else -1
    newer_meta = all_months_meta[idx - 1] if idx > 0 else None
    older_meta = all_months_meta[idx + 1] if 0 <= idx < len(all_months_meta) - 1 else None

    html = []
    html.append('<!DOCTYPE html>')
    html.append('<html lang="de">')
    html.append('<head>')
    html.append('  <meta charset="utf-8">')
    html.append('  <meta name="viewport" content="width=device-width, initial-scale=1.0">')
    html.append('  <title>Ö1 Archiv – {}</title>'.format(escape(month_label)))
    html.append('  <link rel="icon" type="image/png" sizes="32x32" href="../favicon-32x32.png">')
    html.append('  <link rel="icon" type="image/png" sizes="192x192" href="../icon-192.png">')
    html.append('  <link rel="apple-touch-icon" sizes="180x180" href="../apple-touch-icon.png">')
    html.append('  <link rel="manifest" href="../manifest.json">')
    html.append('  <meta name="apple-mobile-web-app-capable" content="yes">')
    html.append('  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">')
    html.append('  <meta name="apple-mobile-web-app-title" content="Ö1 Monitor">')
    html.append('  <meta name="theme-color" content="#c62828">')
    html.append('  <link rel="alternate" type="application/rss+xml" title="Ö1 Themen RSS" href="../feed.xml">')
    html.append('  <style>')
    html.append(_shared_archive_styles())
    html.append('  </style>')
    html.append('</head>')
    html.append('<body>')

    # Header
    html.append('  <header>')
    html.append('    <div class="header-content">')
    html.append('      <a href="../archiv.html" class="header-brand">')
    html.append('        <img src="../apple-touch-icon.png" class="brand-icon" alt="Ö1 Logo">')
    html.append('        <div>')
    html.append('          <h1>Ö1 Archiv: {}</h1>'.format(escape(month_label)))
    html.append('          <div class="header-sub">{} gespeicherte Sendungsbeiträge</div>'.format(len(month_records)))
    html.append('        </div>')
    html.append('      </a>')
    html.append('      <div class="header-actions">')
    html.append('        <input type="text" id="searchInput" class="search-box" placeholder="🔍 Im Monat suchen..." oninput="applyFilters()">')
    html.append('        <a href="../archiv.html" class="nav-badge" title="Zur Archiv-Übersicht">← Archiv</a>')
    html.append('        <a href="../index.html" class="rss-badge" style="background:#c62828;" title="Zu den aktuellen 30 Tagen">Aktuell</a>')
    html.append('      </div>')
    html.append('    </div>')

    # Controls Bar
    html.append('    <div class="controls-bar">')
    html.append('      <div class="filter-group show-filter-group">')
    html.append('        <span class="group-label">Sendung:</span>')
    html.append('        <div class="show-pills">')
    html.append('          <button type="button" class="pill show-pill active" data-show="all" onclick="setShowFilter(this.dataset.show)">Alle Sendungen</button>')
    for s in sorted_shows:
        html.append('          <button type="button" class="pill show-pill" data-show="{}" onclick="setShowFilter(this.dataset.show)">{}</button>'.format(
            escape(s), escape(s)
        ))
    html.append('        </div>')
    html.append('        <div class="show-select-wrapper">')
    html.append('          <select id="showSelect" class="filter-select show-select" onchange="setShowFilter(this.value)" aria-label="Sendung auswählen">')
    html.append('            <option value="all">📻 Alle Sendungen ({})</option>'.format(len(month_records)))
    for s in sorted_shows:
        count = sum(1 for r in month_records if r.get("show_name") == s)
        html.append('            <option value="{}">{} ({})</option>'.format(escape(s), escape(s), count))
    html.append('          </select>')
    html.append('        </div>')
    html.append('      </div>')
    html.append('    </div>')

    html.append('    <div class="stats-bar">')
    html.append('      <span id="counterText">Lade Beiträge...</span>')
    html.append('      <div class="expand-actions">')
    html.append('        <button type="button" class="text-btn" onclick="toggleAllDetails(true)">Alle aufklappen</button>')
    html.append('        <span class="sep">•</span>')
    html.append('        <button type="button" class="text-btn" onclick="toggleAllDetails(false)">Alle zuklappen</button>')
    html.append('      </div>')
    html.append('    </div>')
    html.append('  </header>')

    html.append('  <main>')
    # Prev/Next Month Navigation + Direct Month Jump Dropdown
    html.append('    <nav class="month-nav" aria-label="Monatsnavigation">')
    if older_meta:
        html.append('      <a class="month-nav-link" href="{}.html">← {}</a>'.format(
            escape(older_meta["month"]), escape(older_meta["label"])
        ))
    else:
        html.append('      <span class="month-nav-disabled">← Ältester Monat</span>')

    html.append('      <select class="filter-select" aria-label="Anderen Monat öffnen" onchange="if(this.value) location.href=this.value;">')
    for m in all_months_meta:
        selected = ' selected' if m["month"] == month_key else ''
        html.append('        <option value="{}.html"{}>{} ({})</option>'.format(
            escape(m["month"]), selected, escape(m["label"]), m["count"]
        ))
    html.append('      </select>')

    if newer_meta:
        html.append('      <a class="month-nav-link" href="{}.html">{} →</a>'.format(
            escape(newer_meta["month"]), escape(newer_meta["label"])
        ))
    else:
        html.append('      <span class="month-nav-disabled">Neuester Monat →</span>')
    html.append('    </nav>')

    html.append('    <div id="noResults" class="no-results">Keine passenden Sendungen für diese Auswahl gefunden.</div>')

    for date_key in sorted_dates:
        day_data = days_dict[date_key]
        dt = day_data["date"]
        date_title = format_german_date(dt) if dt else date_key

        html.append('    <section class="day-section" data-date="{}">'.format(escape(date_key)))
        html.append('      <h2 class="day-title">📅 {}</h2>'.format(escape(date_title)))

        for rec in day_data["items"]:
            show_name = rec.get("show_name", "")
            search_corpus = " ".join([
                rec.get("title", ""),
                " ".join(rec.get("topics") or []),
                " ".join(rec.get("meta_info") or []),
                rec.get("description", ""),
            ]).lower()

            html.append('      <article class="broadcast-card" data-show="{}" data-search="{}">'.format(
                escape(show_name), escape(search_corpus)
            ))
            html.append('        <div class="card-meta">')
            html.append('          <span class="show-badge">{}</span>'.format(escape(show_name)))
            if rec.get("time_str"):
                html.append('          <span class="broadcast-time">🕒 {}</span>'.format(escape(rec["time_str"])))
            if date_key < cutoff_date_str:
                html.append('          <span class="status-tag status-archived">Archiv</span>')
            html.append('        </div>')

            html.append('        <h3 class="broadcast-title">{}</h3>'.format(escape(rec.get("title", ""))))

            has_details = bool(rec.get("topics") or rec.get("meta_info") or rec.get("description") or rec.get("link"))
            if has_details:
                html.append('        <details class="broadcast-details">')
                html.append('          <summary class="details-toggle">')
                html.append('            <span class="toggle-label-closed">')
                html.append('              <svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>')
                html.append('              Details &amp; Themen anzeigen')
                html.append('            </span>')
                html.append('            <span class="toggle-label-open">')
                html.append('              <svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor"><path d="M7.41 8.59L12 13.17l4.59-4.58L18 10l-6 6-6-6 1.41-1.41z"/></svg>')
                html.append('              Details verbergen')
                html.append('            </span>')
                html.append('          </summary>')
                html.append('          <div class="details-body">')

                if rec.get("topics"):
                    html.append('            <div class="topics-list">')
                    if len(rec["topics"]) > 1:
                        html.append('              <strong>Themen dieser Sendung:</strong>')
                        html.append('              <ul>')
                        for t in rec["topics"]:
                            html.append('                <li>{}</li>'.format(escape(t)))
                        html.append('              </ul>')
                    else:
                        html.append('              <strong>Thema:</strong>')
                        html.append('              <div>{}</div>'.format(escape(rec["topics"][0])))
                    html.append('            </div>')

                if rec.get("meta_info"):
                    for m in rec["meta_info"]:
                        html.append('            <div class="contributors">👥 {}</div>'.format(escape(m)))

                if rec.get("description"):
                    html.append('            <div class="description-text">{}</div>'.format(escape(rec["description"])))

                if rec.get("link"):
                    html.append('            <div class="card-footer">')
                    html.append('              <a href="{}" target="_blank" rel="noopener" class="oe1-link">Zur Sendung auf oe1.ORF.at ↗</a>'.format(escape(rec["link"])))
                    html.append('            </div>')

                html.append('          </div>')
                html.append('        </details>')

            html.append('      </article>')

        html.append('    </section>')

    html.append('  </main>')

    html.append('  <footer>')
    html.append('    <p>Aktualisiert: {} Uhr (UTC)</p>'.format(datetime.now(timezone.utc).strftime("%d.%m.%Y um %H:%M")))
    html.append('    <p><a href="../archiv.html">Zur Archiv-Übersicht</a> • <a href="../index.html">Aktuelle 30-Tage-Übersicht</a> • <a href="https://oe1.orf.at" target="_blank">oe1.ORF.at</a></p>')
    html.append('  </footer>')

    js_code = """
  <script>
    let currentShow = 'all';
    let previousSearch = '';
    const monthLabel = __MONTH_LABEL__;

    function toggleAllDetails(open) {
      document.querySelectorAll('.broadcast-card').forEach(card => {
        if (card.style.display !== 'none') {
          const details = card.querySelector('.broadcast-details');
          if (details) details.open = open;
        }
      });
    }

    function setShowFilter(showName) {
      currentShow = showName;
      document.querySelectorAll('.show-pill').forEach(btn => {
        btn.classList.toggle('active', btn.getAttribute('data-show') === showName);
      });
      const select = document.getElementById('showSelect');
      if (select && select.value !== showName) {
        select.value = showName;
      }
      applyFilters();
    }

    function applyFilters() {
      const searchQuery = (document.getElementById('searchInput').value || '').trim().toLowerCase();
      const cards = document.querySelectorAll('.broadcast-card');
      const sections = document.querySelectorAll('.day-section');
      let visibleCount = 0;

      cards.forEach(card => {
        const cardShow = card.getAttribute('data-show');
        const cardSearch = card.getAttribute('data-search') || '';
        const matchShow = (currentShow === 'all' || cardShow === currentShow);
        const matchSearch = (!searchQuery || cardSearch.includes(searchQuery));
        if (matchShow && matchSearch) {
          card.style.display = 'block';
          visibleCount++;
        } else {
          card.style.display = 'none';
        }
      });

      if (searchQuery) {
        cards.forEach(card => {
          if (card.style.display !== 'none') {
            const d = card.querySelector('.broadcast-details');
            if (d) d.open = true;
          }
        });
      } else if (previousSearch && !searchQuery) {
        cards.forEach(card => {
          const d = card.querySelector('.broadcast-details');
          if (d) d.open = false;
        });
      }
      previousSearch = searchQuery;

      sections.forEach(sec => {
        let hasVisible = false;
        sec.querySelectorAll('.broadcast-card').forEach(c => {
          if (c.style.display !== 'none') hasVisible = true;
        });
        sec.style.display = hasVisible ? 'block' : 'none';
      });

      const counter = document.getElementById('counterText');
      if (counter) {
        const showLabel = (currentShow === 'all') ? '' : ` • ${currentShow}`;
        counter.innerText = `${visibleCount} Beiträge${showLabel} (${monthLabel})`;
      }

      const noRes = document.getElementById('noResults');
      if (noRes) {
        noRes.style.display = (visibleCount === 0) ? 'block' : 'none';
      }
    }

    applyFilters();
  </script>
    """.replace("__MONTH_LABEL__", json.dumps(month_label, ensure_ascii=False))
    html.append(js_code)
    html.append('</body>')
    html.append('</html>')
    return "\n".join(html)


def generate_archive_overview_html(index_meta, feed_config):
    """Build archiv.html: fast archive overview with monthly subpage links + live month/show/search filtering."""
    months_meta = index_meta.get("months", [])
    years_dict = {}
    for m in months_meta:
        y = m.get("year", 0)
        years_dict.setdefault(y, []).append(m)
    sorted_years = sorted(years_dict.keys(), reverse=True)

    html = []
    html.append('<!DOCTYPE html>')
    html.append('<html lang="de">')
    html.append('<head>')
    html.append('  <meta charset="utf-8">')
    html.append('  <meta name="viewport" content="width=device-width, initial-scale=1.0">')
    html.append('  <title>Ö1 Themen-Archiv</title>')
    html.append('  <link rel="icon" type="image/png" sizes="32x32" href="favicon-32x32.png">')
    html.append('  <link rel="icon" type="image/png" sizes="192x192" href="icon-192.png">')
    html.append('  <link rel="apple-touch-icon" sizes="180x180" href="apple-touch-icon.png">')
    html.append('  <link rel="manifest" href="manifest.json">')
    html.append('  <meta name="apple-mobile-web-app-capable" content="yes">')
    html.append('  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">')
    html.append('  <meta name="apple-mobile-web-app-title" content="Ö1 Monitor">')
    html.append('  <meta name="theme-color" content="#c62828">')
    html.append('  <link rel="alternate" type="application/rss+xml" title="Ö1 Themen RSS" href="feed.xml">')
    html.append('  <style>')
    html.append(_shared_archive_styles())
    html.append('  </style>')
    html.append('</head>')
    html.append('<body>')

    # Header
    html.append('  <header>')
    html.append('    <div class="header-content">')
    html.append('      <a href="index.html" class="header-brand">')
    html.append('        <img src="apple-touch-icon.png" class="brand-icon" alt="Ö1 Logo">')
    html.append('        <div>')
    html.append('          <h1>Ö1 Themen-Archiv</h1>')
    html.append('          <div class="header-sub">Dauerhaft gesicherte Sendungsbeiträge ({} Einträge in {} Monaten)</div>'.format(
        index_meta["total_items"], len(months_meta)
    ))
    html.append('        </div>')
    html.append('      </a>')
    html.append('      <div class="header-actions">')
    html.append('        <input type="text" id="searchInput" class="search-box" placeholder="🔍 Im Archiv suchen..." oninput="onSearchInput()">')
    html.append('        <a href="index.html" class="nav-badge" title="Zur aktuellen 30-Tage-Übersicht">← Aktuell</a>')
    html.append('        <a href="feed.xml" class="rss-badge" target="_blank" title="In RSS-Reader abonnieren">RSS-Feed</a>')
    html.append('      </div>')
    html.append('    </div>')

    # Controls Bar: Month Filter + Show Filter
    html.append('    <div class="controls-bar">')
    html.append('      <div class="filter-group">')
    html.append('        <span class="group-label">Monat:</span>')
    html.append('        <select id="monthSelect" class="filter-select" onchange="setMonthFilter(this.value)" aria-label="Monat filtern">')
    html.append('          <option value="all">📅 Alle Monate ({})</option>'.format(index_meta["total_items"]))
    for m in months_meta:
        html.append('          <option value="{}">{} ({})</option>'.format(
            escape(m["month"]), escape(m["label"]), m["count"]
        ))
    html.append('        </select>')
    html.append('        <button type="button" id="olderOnlyBtn" class="pill toggle-older-pill" onclick="toggleOlderOnly()" title="Nur Sendungen anzeigen, die älter als 30 Tage sind">Nur &gt; 30 Tage ({})</button>'.format(
        index_meta["total_archived"]
    ))
    html.append('        <div class="month-pills">')
    for m in months_meta[:6]:
        html.append('          <button type="button" class="pill month-pill" data-month="{}" onclick="setMonthFilter(this.dataset.month)">{}</button>'.format(
            escape(m["month"]), escape(m["label"])
        ))
    html.append('        </div>')
    html.append('      </div>')

    html.append('      <div class="filter-group show-filter-group">')
    html.append('        <span class="group-label">Sendung:</span>')
    html.append('        <div id="showPills" class="show-pills">')
    html.append('          <button type="button" class="pill show-pill active" data-show="all">Alle Sendungen</button>')
    html.append('        </div>')
    html.append('        <div class="show-select-wrapper">')
    html.append('          <select id="showSelect" class="filter-select show-select" onchange="setShowFilter(this.value)" aria-label="Sendung auswählen">')
    html.append('            <option value="all">📻 Alle Sendungen</option>')
    html.append('          </select>')
    html.append('        </div>')
    html.append('      </div>')
    html.append('    </div>')

    html.append('    <div class="stats-bar">')
    html.append('      <span id="counterText">Lade Archiv...</span>')
    html.append('      <div class="expand-actions">')
    html.append('        <button type="button" class="text-btn" onclick="toggleAllDetails(true)">Alle aufklappen</button>')
    html.append('        <span class="sep">•</span>')
    html.append('        <button type="button" class="text-btn" onclick="toggleAllDetails(false)">Alle zuklappen</button>')
    html.append('      </div>')
    html.append('    </div>')
    html.append('  </header>')

    html.append('  <main>')
    # Static Monthly Subpages Overview (works even without JS / fetch)
    html.append('    <section class="archive-overview" aria-label="Monats-Unterseiten">')
    html.append('      <h2 class="archive-overview-title">📚 Monats-Unterseiten</h2>')
    html.append('      <p class="archive-overview-sub">Jeder Monat hat zusätzlich eine eigene, direkt verlinkbare Seite. Darunter kannst du das gesamte Archiv durchsuchen und filtern.</p>')
    for y in sorted_years:
        html.append('      <div class="year-heading">{}</div>'.format(y))
        html.append('      <div class="months-grid">')
        for m in years_dict[y]:
            if m["is_fully_archived"]:
                badge_cls, badge_txt = "status-archived", "Archiviert"
            elif m["is_current_only"]:
                badge_cls, badge_txt = "status-current", "≤ 30 Tage"
            else:
                badge_cls, badge_txt = "status-mixed", "Teils > 30 T."
            html.append('        <a class="month-card" href="{}">'.format(escape(m["page"])))
            html.append('          <span class="month-card-title">{}</span>'.format(escape(m["label"])))
            html.append('          <span class="month-card-meta"><span>{} Beiträge</span><span class="status-tag {}">{}</span></span>'.format(
                m["count"], badge_cls, badge_txt
            ))
            html.append('        </a>')
        html.append('      </div>')
    html.append('    </section>')

    html.append('    <div id="loadingState" class="loading-state">Lade Archiv-Einträge...</div>')
    html.append('    <div id="noResults" class="no-results">Keine passenden Sendungen für diese Auswahl gefunden.</div>')
    html.append('    <div id="resultsContainer"></div>')
    html.append('  </main>')

    html.append('  <footer>')
    html.append('    <p>Aktualisiert: {} Uhr (UTC)</p>'.format(index_meta["updated_utc"]))
    html.append('    <p><a href="index.html">Aktuelle 30-Tage-Übersicht</a> • Datenquelle: <a href="https://oe1.orf.at" target="_blank">Österreich 1 / ORF Audio-API</a></p>')
    html.append('  </footer>')

    index_json_str = json.dumps(index_meta, ensure_ascii=False).replace("</", "<\\/")
    js_code = """
  <script>
    const ARCHIVE_INDEX = __ARCHIVE_INDEX__;
    const GERMAN_DAYS = ['Sonntag', 'Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag'];
    const GERMAN_MONTHS = ['', 'Jänner', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember'];

    const monthCache = {};
    let currentMonth = 'all';
    let currentShow = 'all';
    let olderOnly = false;
    let searchTimer = null;
    let renderToken = 0;

    function escapeHtml(str) {
      return String(str || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }

    function formatGermanDateKey(dateKey) {
      if (!/^\\d{4}-\\d{2}-\\d{2}$/.test(dateKey || '')) return dateKey || 'Unbekannt';
      const parts = dateKey.split('-').map(Number);
      const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
      const dayName = GERMAN_DAYS[dt.getUTCDay()];
      const dayStr = String(parts[2]).padStart(2, '0');
      const monthName = GERMAN_MONTHS[parts[1]];
      return `${dayName}, ${dayStr}. ${monthName} ${parts[0]}`;
    }

    async function fetchMonthData(monthKey) {
      if (monthCache[monthKey]) return monthCache[monthKey];
      const meta = ARCHIVE_INDEX.months.find(m => m.month === monthKey);
      if (!meta) return [];
      const resp = await fetch(meta.file);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      monthCache[monthKey] = data;
      return data;
    }

    async function loadMonthsForCurrentFilter() {
      const targetMonths = (currentMonth === 'all')
        ? ARCHIVE_INDEX.months.map(m => m.month)
        : [currentMonth];
      const results = await Promise.all(targetMonths.map(mk => fetchMonthData(mk)));
      return results.flat();
    }

    function updateShowControls(records) {
      const counts = {};
      records.forEach(r => {
        if (r.show_name) counts[r.show_name] = (counts[r.show_name] || 0) + 1;
      });
      const shows = Object.keys(counts).sort((a, b) => a.localeCompare(b, 'de'));

      if (currentShow !== 'all' && !counts[currentShow]) {
        currentShow = 'all';
      }

      const pillsEl = document.getElementById('showPills');
      pillsEl.innerHTML = '';
      const allBtn = document.createElement('button');
      allBtn.type = 'button';
      allBtn.className = 'pill show-pill' + (currentShow === 'all' ? ' active' : '');
      allBtn.textContent = 'Alle Sendungen';
      allBtn.addEventListener('click', () => setShowFilter('all'));
      pillsEl.appendChild(allBtn);

      shows.forEach(s => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'pill show-pill' + (currentShow === s ? ' active' : '');
        btn.textContent = s;
        btn.addEventListener('click', () => setShowFilter(s));
        pillsEl.appendChild(btn);
      });

      const selectEl = document.getElementById('showSelect');
      selectEl.innerHTML = '';
      const allOpt = document.createElement('option');
      allOpt.value = 'all';
      allOpt.textContent = `📻 Alle Sendungen (${records.length})`;
      selectEl.appendChild(allOpt);
      shows.forEach(s => {
        const opt = document.createElement('option');
        opt.value = s;
        opt.textContent = `${s} (${counts[s]})`;
        selectEl.appendChild(opt);
      });
      selectEl.value = currentShow;
    }

    function syncMonthControls() {
      const sel = document.getElementById('monthSelect');
      if (sel && sel.value !== currentMonth) sel.value = currentMonth;
      document.querySelectorAll('.month-pill').forEach(btn => {
        btn.classList.toggle('active', btn.getAttribute('data-month') === currentMonth);
      });
      const olderBtn = document.getElementById('olderOnlyBtn');
      if (olderBtn) olderBtn.classList.toggle('active', olderOnly);

      try {
        const url = new URL(window.location.href);
        if (currentMonth === 'all') {
          url.searchParams.delete('monat');
        } else {
          url.searchParams.set('monat', currentMonth);
        }
        window.history.replaceState({}, '', url);
      } catch (e) {}
    }

    function setMonthFilter(monthKey) {
      currentMonth = monthKey || 'all';
      syncMonthControls();
      renderArchive();
    }

    function toggleOlderOnly() {
      olderOnly = !olderOnly;
      syncMonthControls();
      renderArchive();
    }

    function setShowFilter(showName) {
      currentShow = showName || 'all';
      renderArchive(true);
    }

    function onSearchInput() {
      if (searchTimer) clearTimeout(searchTimer);
      searchTimer = setTimeout(() => renderArchive(true), 120);
    }

    function toggleAllDetails(open) {
      document.querySelectorAll('#resultsContainer .broadcast-details').forEach(d => {
        d.open = open;
      });
    }

    function buildCardHtml(rec, autoOpen) {
      const showName = rec.show_name || '';
      const timeStr = rec.time_str || '';
      const isArchived = rec.date_key && rec.date_key < ARCHIVE_INDEX.cutoff_date;
      const topics = Array.isArray(rec.topics) ? rec.topics : [];
      const metaInfo = Array.isArray(rec.meta_info) ? rec.meta_info : [];
      const desc = rec.description || '';
      const link = rec.link || '';
      const hasDetails = Boolean(topics.length || metaInfo.length || desc || link);

      let out = '<article class="broadcast-card">';
      out += '<div class="card-meta">';
      out += `<span class="show-badge">${escapeHtml(showName)}</span>`;
      if (timeStr) out += `<span class="broadcast-time">🕒 ${escapeHtml(timeStr)}</span>`;
      if (isArchived) out += '<span class="status-tag status-archived">Archiv</span>';
      out += '</div>';
      out += `<h3 class="broadcast-title">${escapeHtml(rec.title || '')}</h3>`;

      if (hasDetails) {
        out += `<details class="broadcast-details"${autoOpen ? ' open' : ''}>`;
        out += '<summary class="details-toggle">';
        out += '<span class="toggle-label-closed"><svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>Details &amp; Themen anzeigen</span>';
        out += '<span class="toggle-label-open"><svg width="11" height="11" viewBox="0 0 24 24" fill="currentColor"><path d="M7.41 8.59L12 13.17l4.59-4.58L18 10l-6 6-6-6 1.41-1.41z"/></svg>Details verbergen</span>';
        out += '</summary><div class="details-body">';

        if (topics.length > 1) {
          out += '<div class="topics-list"><strong>Themen dieser Sendung:</strong><ul>';
          topics.forEach(t => { out += `<li>${escapeHtml(t)}</li>`; });
          out += '</ul></div>';
        } else if (topics.length === 1) {
          out += `<div class="topics-list"><strong>Thema:</strong><div>${escapeHtml(topics[0])}</div></div>`;
        }

        metaInfo.forEach(m => {
          out += `<div class="contributors">👥 ${escapeHtml(m)}</div>`;
        });

        if (desc) out += `<div class="description-text">${escapeHtml(desc)}</div>`;
        if (link) {
          out += `<div class="card-footer"><a href="${escapeHtml(link)}" target="_blank" rel="noopener" class="oe1-link">Zur Sendung auf oe1.ORF.at ↗</a></div>`;
        }
        out += '</div></details>';
      }
      out += '</article>';
      return out;
    }

    async function renderArchive(skipShowRebuild) {
      const token = ++renderToken;
      const loadingEl = document.getElementById('loadingState');
      const noResEl = document.getElementById('noResults');
      const container = document.getElementById('resultsContainer');
      const counterEl = document.getElementById('counterText');

      loadingEl.style.display = 'block';
      noResEl.style.display = 'none';

      try {
        const allRecords = await loadMonthsForCurrentFilter();
        if (token !== renderToken) return;

        const baseRecords = olderOnly
          ? allRecords.filter(r => r.date_key && r.date_key < ARCHIVE_INDEX.cutoff_date)
          : allRecords;

        if (!skipShowRebuild) {
          updateShowControls(baseRecords);
        }

        const searchQuery = (document.getElementById('searchInput').value || '').trim().toLowerCase();
        const filtered = baseRecords.filter(rec => {
          if (currentShow !== 'all' && rec.show_name !== currentShow) return false;
          if (!searchQuery) return true;
          const haystack = [
            rec.title || '',
            (rec.topics || []).join(' '),
            (rec.meta_info || []).join(' '),
            rec.description || '',
          ].join(' ').toLowerCase();
          return haystack.includes(searchQuery);
        });

        // Sort newest first across months
        filtered.sort((a, b) => {
          const ka = a.pub_date_iso || a.date_key || '';
          const kb = b.pub_date_iso || b.date_key || '';
          return kb.localeCompare(ka);
        });

        loadingEl.style.display = 'none';

        const monthInfo = (currentMonth === 'all')
          ? 'Alle Monate'
          : ((ARCHIVE_INDEX.months.find(m => m.month === currentMonth) || {}).label || currentMonth);
        const showLabel = (currentShow === 'all') ? '' : ` • ${currentShow}`;
        const ageLabel = olderOnly ? ' • > 30 Tage' : '';
        counterEl.textContent = `${filtered.length} Beiträge${showLabel}${ageLabel} (${monthInfo})`;

        if (filtered.length === 0) {
          container.innerHTML = '';
          noResEl.style.display = 'block';
          return;
        }

        // Group by date_key
        const byDate = {};
        filtered.forEach(rec => {
          const dk = rec.date_key || 'Unbekannt';
          if (!byDate[dk]) byDate[dk] = [];
          byDate[dk].push(rec);
        });

        const sortedDates = Object.keys(byDate).sort((a, b) => b.localeCompare(a));
        const autoOpen = Boolean(searchQuery);
        let htmlOut = '';
        sortedDates.forEach(dk => {
          htmlOut += `<section class="day-section" data-date="${escapeHtml(dk)}">`;
          htmlOut += `<h2 class="day-title">📅 ${escapeHtml(formatGermanDateKey(dk))}</h2>`;
          byDate[dk].forEach(rec => { htmlOut += buildCardHtml(rec, autoOpen); });
          htmlOut += '</section>';
        });
        container.innerHTML = htmlOut;
      } catch (err) {
        if (token !== renderToken) return;
        loadingEl.style.display = 'none';
        container.innerHTML = '<div class="no-results" style="display:block;">Die Archiv-Suche konnte hier nicht direkt geladen werden. Bitte wähle oben eine der Monats-Unterseiten aus.</div>';
        counterEl.textContent = 'Monats-Unterseiten direkt oben verfügbar';
      }
    }

    (function init() {
      const params = new URLSearchParams(window.location.search);
      const qMonth = params.get('monat');
      if (qMonth && ARCHIVE_INDEX.months.some(m => m.month === qMonth)) {
        currentMonth = qMonth;
      } else if (ARCHIVE_INDEX.months.length > 12) {
        // Keep initial load super fast once archive grows past a year
        currentMonth = ARCHIVE_INDEX.months[0].month;
      }
      syncMonthControls();
      renderArchive();
    })();
  </script>
    """.replace("__ARCHIVE_INDEX__", index_json_str)
    html.append(js_code)
    html.append('</body>')
    html.append('</html>')
    return "\n".join(html)


def write_archive_outputs(script_dir, months_data, feed_config, today_date_str, cutoff_days=30):
    """Write archive/index.json, archiv.html, and all archiv/YYYY-MM.html subpages."""
    archive_data_dir = script_dir / "archive"
    archive_pages_dir = script_dir / "archiv"
    archive_data_dir.mkdir(parents=True, exist_ok=True)
    archive_pages_dir.mkdir(parents=True, exist_ok=True)

    index_meta = build_archive_index_meta(months_data, today_date_str, cutoff_days=cutoff_days)

    index_json_path = archive_data_dir / "index.json"
    with open(index_json_path, "w", encoding="utf-8") as f:
        json.dump(index_meta, f, ensure_ascii=False, indent=2)

    for m in index_meta["months"]:
        mk = m["month"]
        month_html = generate_archive_month_html(
            mk, months_data.get(mk, []), index_meta["months"], feed_config, index_meta["cutoff_date"]
        )
        month_page_path = archive_pages_dir / "{}.html".format(mk)
        with open(month_page_path, "w", encoding="utf-8") as f:
            f.write(month_html)

    overview_html = generate_archive_overview_html(index_meta, feed_config)
    overview_path = script_dir / "archiv.html"
    with open(overview_path, "w", encoding="utf-8") as f:
        f.write(overview_html)

    return index_meta


# ---------------------------------------------------------------------------
# Main Execution
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Ö1 Themen-Monitor & RSS-Generator")
    parser.add_argument("-c", "--config", default=None, help="Pfad zur config.yaml")
    parser.add_argument("-d", "--days", type=int, default=None, help="Anzahl Tage rückwirkend")
    parser.add_argument("-o", "--output-feed", default=None, help="Pfad für feed.xml")
    parser.add_argument("--output-html", default=None, help="Pfad für index.html")
    parser.add_argument("--archive-only", action="store_true", help="Nur Archiv-Seiten aus bestehenden archive/*.json neu generieren")
    args = parser.parse_args()

    script_dir = Path(__file__).parent.resolve()
    config_path = Path(args.config) if args.config else script_dir / "config.yaml"

    if not config_path.exists():
        print("❌ Config nicht gefunden: {}".format(config_path), file=sys.stderr)
        sys.exit(1)

    config = parse_yaml_config(str(config_path))

    days_back = args.days if args.days is not None else config["days_back"]
    output_feed = args.output_feed if args.output_feed else config["output_feed"]
    output_html = args.output_html if args.output_html else config["output_html"]
    show_patterns = config["shows"]

    if not show_patterns:
        print("❌ Keine Sendungen in der Config definiert!", file=sys.stderr)
        sys.exit(1)

    if not os.path.isabs(output_feed):
        output_feed = str(script_dir / output_feed)
    if not os.path.isabs(output_html):
        output_html = str(script_dir / output_html)

    today = datetime.now(timezone(timedelta(hours=1)))  # CET
    today_date_str = today.strftime("%Y-%m-%d")
    archive_data_dir = script_dir / "archive"

    if args.archive_only:
        months_data = load_archive_months(str(archive_data_dir))
        index_meta = write_archive_outputs(script_dir, months_data, config["feed"], today_date_str, cutoff_days=days_back)
        print("🗂  Archiv neu generiert: {} Einträge in {} Monaten".format(
            index_meta["total_items"], len(index_meta["months"])
        ))
        return

    print("📰  Ö1 Themen-Monitor & RSS Generator")
    print("    Überwachte Sendungen: {}".format(len(show_patterns)))
    print("    Zeitraum:             {} Tage rückwirkend".format(days_back))
    print("    Ausgabe RSS:          {}".format(output_feed))
    print("    Ausgabe Webseite:     {}".format(output_html))
    print()

    all_items = []

    for days_ago in range(days_back):
        day = today - timedelta(days=days_ago)
        day_str = day.strftime("%Y%m%d")
        print("📅 Lade {} (-{}d) ...".format(day.strftime('%d.%m.%Y'), days_ago), end=" ", flush=True)

        broadcasts = fetch_broadcasts_for_day(day_str)
        matched = 0

        for bc in broadcasts:
            if not matches_show(bc, show_patterns):
                continue

            raw_program_title = bc.get("programTitle") or ""
            if not raw_program_title and bc.get("link"):
                raw_program_title = bc["link"].get("text", "")

            # Harmonize program titles for display
            clean_program_title = raw_program_title.strip()
            if re.search(r"journal-panorama\s*-\s*klartext", clean_program_title, re.IGNORECASE):
                clean_program_title = "Journal-Panorama - Klartext"
            elif re.search(r"kontext\s*-\s*sachb", clean_program_title, re.IGNORECASE):
                clean_program_title = "Kontext - Sachbücher und Themen"
            elif re.search(r"digital\.?leben", clean_program_title, re.IGNORECASE):
                clean_program_title = "Digital.Leben"

            episode_title = bc.get("title") or ""
            subtitle = bc.get("subtitle") or ""
            raw_desc = bc.get("description") or ""

            pub_date_str = ""
            pub_date_dt = None
            time_str = ""

            start = bc.get("niceTime") or bc.get("scheduledStart") or bc.get("start")
            end = bc.get("scheduledEnd") or bc.get("end")

            if start:
                try:
                    dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
                    pub_date_str = format_datetime(dt)
                    pub_date_dt = dt
                    local_start = dt.astimezone(timezone(timedelta(hours=1)))
                    time_str = local_start.strftime("%H:%M Uhr")
                    if end:
                        dt_end = datetime.fromisoformat(end.replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=1)))
                        time_str = "{} – {} Uhr".format(local_start.strftime("%H:%M"), dt_end.strftime("%H:%M"))
                except (ValueError, AttributeError):
                    pass

            link = ""
            if bc.get("link") and bc["link"].get("url"):
                link = bc["link"]["url"]

            detail_desc = raw_desc
            if bc.get("id"):
                detail = fetch_broadcast_detail(bc["id"])
                if detail:
                    if detail.get("description"):
                        detail_desc = detail["description"]
                    if not subtitle and detail.get("subtitle"):
                        subtitle = detail["subtitle"]

            display_title, topics, meta_info, clean_desc = build_item_content(
                clean_program_title, episode_title, subtitle, detail_desc
            )

            matched += 1

            item = {
                "title": display_title,
                "show_name": normalize_show_name(clean_program_title or episode_title),
                "topics": topics,
                "meta_info": meta_info,
                "description": clean_desc,
                "link": link,
                "guid": "oe1-{}".format(bc.get("id", "")),
                "pub_date": pub_date_str,
                "pub_date_dt": pub_date_dt,
                "time_str": time_str,
                "days_ago": days_ago,
            }
            all_items.append(item)

        print("{} Treffer (von {} Sendungen)".format(matched, len(broadcasts)))

    all_items.sort(key=lambda x: x.get("pub_date_dt") or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    print("\n✅ Gesamt: {} Sendungsbeiträge erfasst".format(len(all_items)))

    # 1. Write RSS Feed
    rss_xml = generate_rss_xml(all_items, config["feed"])
    with open(output_feed, "w", encoding="utf-8") as f:
        f.write(rss_xml)
    print("📄 RSS-Feed geschrieben: {}".format(output_feed))

    # 2. Write Web HTML
    web_html = generate_web_html(all_items, config["feed"], show_patterns)
    with open(output_html, "w", encoding="utf-8") as f:
        f.write(web_html)
    print("🌐 Webseite geschrieben:  {}".format(output_html))

    # 3. Merge into persistent monthly archive & generate archive pages
    months_data, updated_months = merge_items_into_archive(str(archive_data_dir), all_items)
    index_meta = write_archive_outputs(script_dir, months_data, config["feed"], today_date_str, cutoff_days=days_back)
    print("🗂  Archiv aktualisiert:  {} Einträge in {} Monaten (aktualisiert: {})".format(
        index_meta["total_items"],
        len(index_meta["months"]),
        ", ".join(updated_months) if updated_months else "keine",
    ))


if __name__ == "__main__":
    main()
