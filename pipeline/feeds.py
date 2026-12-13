"""Generate the Headlines RSS feed (site/feed.xml) and Daily 3-Minute Weather Podcast (site/podcast/).

Highlights weather headlines, extremes, and climate context from Aimsir (UCD).
Stitches the existing 48 kbps CBR story MP3s in pure Python (zero ffmpeg dependency) and keeps a
rolling 7-day episode archive on the orphan `data` branch so Apple Podcasts / Spotify subscribers
get a fresh morning briefing without cluttering `main`.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape

from .config import SITE_DIR

SITE_BASE_URL = "https://headlines.aimsir.org"
PODCAST_MAX_EPISODES = 7
MP3_BYTES_PER_SEC = 6000.0  # 48 kbps CBR = 6,000 bytes/sec


def _parse_utc(iso_str: str | None) -> datetime:
    if iso_str:
        try:
            dt = datetime.fromisoformat(str(iso_str).strip().replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _format_duration_hms(seconds: float) -> str:
    sec = max(1, int(round(seconds)))
    mins, rem = divmod(sec, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


def build_headlines_rss(bulletin: dict, site_dir: Path = SITE_DIR) -> Path:
    """Write standard RSS 2.0 feed of the latest weather headlines, extremes, and climate context."""
    gen_dt = _parse_utc(bulletin.get("generated_utc"))
    pub_rfc = format_datetime(gen_dt)
    stories = bulletin.get("stories") or []

    items_xml: list[str] = []
    for idx, st in enumerate(stories, start=1):
        if not isinstance(st, dict):
            continue
        slug = str(st.get("id") or f"story-{idx}")
        headline = str(st.get("headline") or f"Weather Story {idx}")
        link = f"{SITE_BASE_URL}/s/{quote(slug)}/"
        guid = f"{bulletin.get('generated_utc', gen_dt.isoformat())}-{slug}"

        stats = st.get("stats") or {}
        metric = str(stats.get("headline_metric") or "").strip()
        rank = str(stats.get("era5_rank") or "").strip()
        spoken = str(st.get("voice_script") or "").strip()
        if not spoken:
            cues = st.get("cues") or []
            spoken = " ".join(str(c.get("spoken") or "").strip() for c in cues if isinstance(c, dict)).strip()

        desc_parts = []
        if metric or rank:
            tag = " · ".join(p for p in (metric, rank) if p)
            desc_parts.append(f"[{tag}]")
        if spoken:
            desc_parts.append(spoken)
        description = " ".join(desc_parts) or headline

        items_xml.append(
            "    <item>\n"
            f"      <title>{xml_escape(headline)}</title>\n"
            f"      <link>{xml_escape(link)}</link>\n"
            f"      <guid isPermaLink=\"false\">{xml_escape(guid)}</guid>\n"
            f"      <pubDate>{xml_escape(pub_rfc)}</pubDate>\n"
            f"      <description>{xml_escape(description)}</description>\n"
            "    </item>"
        )

    rss = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        "    <title>Aimsir Weather Headlines · Extremes &amp; Climate Context</title>\n"
        f"    <link>{SITE_BASE_URL}/</link>\n"
        f'    <atom:link href="{SITE_BASE_URL}/feed.xml" rel="self" type="application/rss+xml"/>\n'
        "    <description>Six-hourly global weather headlines, extremes, and local climate context from Aimsir (UCD), powered by live ECMWF forecasts and ERA5 historical records.</description>\n"
        "    <language>en-gb</language>\n"
        f"    <lastBuildDate>{xml_escape(pub_rfc)}</lastBuildDate>\n"
        + ("\n".join(items_xml) + "\n" if items_xml else "")
        + "  </channel>\n"
        "</rss>\n"
    )
    out_path = site_dir / "feed.xml"
    tmp = out_path.with_suffix(".tmp.xml")
    tmp.write_text(rss, encoding="utf-8")
    tmp.replace(out_path)
    return out_path


def _collect_story_mp3_paths(bulletin: dict, site_dir: Path) -> list[Path]:
    paths: list[Path] = []
    for st in bulletin.get("stories") or []:
        if not isinstance(st, dict):
            continue
        rel = str(st.get("audio_url") or "").strip()
        if not rel:
            continue
        p = site_dir / rel
        if p.exists() and p.stat().st_size > 2_000:
            paths.append(p)
    return paths


def _strip_id3v2(data: bytes) -> bytes:
    """Strip any leading ID3v2 header so concatenated CBR MP3 frames play cleanly on all players."""
    if len(data) >= 10 and data[:3] == b"ID3":
        size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        end = 10 + size
        if end < len(data):
            return data[end:]
    return data


def _synthesise_intro_mp3(day_label: str) -> bytes:
    """Best-effort short British newsreader intro for the daily podcast; returns b'' if offline."""
    try:
        import asyncio
        from .tts import DEFAULT_PITCH, DEFAULT_RATE, DEFAULT_VOICE, _synthesise_raw_mp3_bytes

        text = (
            f"World Weather Headlines from Aimsir for {day_label}: "
            "today's standout global weather extremes and climate context."
        )

        async def _go() -> bytes:
            sem = asyncio.Semaphore(1)
            return await _synthesise_raw_mp3_bytes(text, DEFAULT_VOICE, DEFAULT_RATE, DEFAULT_PITCH, sem)

        return asyncio.run(_go())
    except Exception:
        return b""


def build_daily_podcast(
    bulletin: dict,
    site_dir: Path = SITE_DIR,
    synthesise_intro: bool = True,
    max_episodes: int = PODCAST_MAX_EPISODES,
) -> Path | None:
    """Stitch the bulletin's story MP3s into a daily podcast episode and write site/podcast/feed.xml."""
    mp3_paths = _collect_story_mp3_paths(bulletin, site_dir)
    if not mp3_paths:
        return None

    podcast_dir = site_dir / "podcast"
    podcast_dir.mkdir(parents=True, exist_ok=True)
    episodes_json_path = podcast_dir / "episodes.json"

    gen_dt = _parse_utc(bulletin.get("generated_utc"))
    day_key = gen_dt.strftime("%Y-%m-%d")
    day_label = f"{gen_dt.day} {gen_dt:%B %Y}"

    chunks: list[bytes] = []
    if synthesise_intro:
        intro = _synthesise_intro_mp3(day_label)
        if intro:
            chunks.append(_strip_id3v2(intro))
    for p in mp3_paths:
        chunks.append(_strip_id3v2(p.read_bytes()))

    combined = b"".join(chunks)
    if len(combined) < 8_000:
        return None

    episode_filename = f"episode-{day_key}.mp3"
    episode_path = podcast_dir / episode_filename
    tmp_ep = episode_path.with_suffix(".tmp.mp3")
    tmp_ep.write_bytes(combined)
    tmp_ep.replace(episode_path)

    # Stable latest.mp3 alias for the in-drawer "Listen" button
    latest_path = podcast_dir / "latest.mp3"
    tmp_latest = latest_path.with_suffix(".tmp.mp3")
    tmp_latest.write_bytes(combined)
    tmp_latest.replace(latest_path)

    # Estimate duration from story durations (or 48 kbps byte count)
    sum_dur = sum(float(st.get("duration_sec") or 0) for st in (bulletin.get("stories") or []) if isinstance(st, dict))
    est_dur = max(sum_dur, len(combined) / MP3_BYTES_PER_SEC)

    headlines = [str(st.get("headline") or "").strip() for st in (bulletin.get("stories") or []) if isinstance(st, dict) and st.get("headline")]
    summary = "Today's global weather extremes and climate context: " + "; ".join(headlines[:7]) + "."

    # Merge into rolling 7-day episode catalogue
    episodes: list[dict] = []
    if episodes_json_path.exists():
        try:
            loaded = json.loads(episodes_json_path.read_text())
            if isinstance(loaded, list):
                episodes = [e for e in loaded if isinstance(e, dict) and e.get("day_key") != day_key]
        except Exception:
            episodes = []

    episodes.insert(
        0,
        {
            "day_key": day_key,
            "filename": episode_filename,
            "title": f"World Weather Headlines · {day_label}",
            "pub_utc": gen_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "bytes": len(combined),
            "duration_sec": round(est_dur, 1),
            "summary": summary,
        },
    )

    # Keep only the newest max_episodes whose files exist on disk
    kept: list[dict] = []
    for ep in episodes:
        ep_file = podcast_dir / str(ep.get("filename") or "")
        if ep_file.exists() and len(kept) < max_episodes:
            kept.append(ep)

    # Prune stale episode-*.mp3 files beyond the rolling window
    kept_names = {str(ep["filename"]) for ep in kept}
    for old_mp3 in podcast_dir.glob("episode-*.mp3"):
        if old_mp3.name not in kept_names:
            try:
                old_mp3.unlink()
            except OSError:
                pass

    tmp_cat = episodes_json_path.with_suffix(".tmp.json")
    tmp_cat.write_text(json.dumps(kept, indent=2, ensure_ascii=False))
    tmp_cat.replace(episodes_json_path)

    # Build Apple Podcasts / Spotify / Pocket Casts compliant RSS feed
    items_xml: list[str] = []
    for ep in kept:
        ep_dt = _parse_utc(ep.get("pub_utc"))
        ep_url = f"{SITE_BASE_URL}/podcast/{quote(str(ep['filename']))}"
        dur_str = _format_duration_hms(float(ep.get("duration_sec") or 180.0))
        items_xml.append(
            "    <item>\n"
            f"      <title>{xml_escape(str(ep['title']))}</title>\n"
            f"      <link>{SITE_BASE_URL}/</link>\n"
            f"      <guid isPermaLink=\"false\">aimsir-podcast-{xml_escape(str(ep['day_key']))}</guid>\n"
            f"      <pubDate>{xml_escape(format_datetime(ep_dt))}</pubDate>\n"
            f"      <description>{xml_escape(str(ep.get('summary') or ''))}</description>\n"
            f"      <itunes:summary>{xml_escape(str(ep.get('summary') or ''))}</itunes:summary>\n"
            f"      <itunes:duration>{xml_escape(dur_str)}</itunes:duration>\n"
            f"      <itunes:explicit>false</itunes:explicit>\n"
            f"      <enclosure url=\"{xml_escape(ep_url)}\" length=\"{int(ep.get('bytes') or 0)}\" type=\"audio/mpeg\"/>\n"
            "    </item>"
        )

    pub_rfc = format_datetime(gen_dt)
    feed_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom">\n'
        "  <channel>\n"
        "    <title>Aimsir World Weather Headlines</title>\n"
        f"    <link>{SITE_BASE_URL}/</link>\n"
        f'    <atom:link href="{SITE_BASE_URL}/podcast/feed.xml" rel="self" type="application/rss+xml"/>\n'
        "    <language>en-gb</language>\n"
        "    <description>A concise daily 3-minute audio briefing of the world's standout weather headlines, extremes, and local climate context from Aimsir at University College Dublin.</description>\n"
        "    <itunes:author>Aimsir (UCD)</itunes:author>\n"
        "    <itunes:summary>Daily 3-minute briefing of global weather headlines, extremes, and climate context powered by ECMWF forecasts and ERA5 historical records.</itunes:summary>\n"
        "    <itunes:explicit>false</itunes:explicit>\n"
        '    <itunes:category text="Science"><itunes:category text="Earth Sciences"/></itunes:category>\n'
        f'    <itunes:image href="{SITE_BASE_URL}/icon-512.png"/>\n'
        f"    <lastBuildDate>{xml_escape(pub_rfc)}</lastBuildDate>\n"
        + "\n".join(items_xml)
        + "\n  </channel>\n"
        "</rss>\n"
    )
    feed_path = podcast_dir / "feed.xml"
    tmp_feed = feed_path.with_suffix(".tmp.xml")
    tmp_feed.write_text(feed_xml, encoding="utf-8")
    tmp_feed.replace(feed_path)
    print(
        f"[feeds] Built daily podcast episode {episode_filename} ({len(combined) // 1024} KB, {len(kept)} episodes in feed).",
        file=sys.stderr,
    )
    return feed_path


def build_story_share_pages(bulletin: dict, site_dir: Path = SITE_DIR) -> list[Path]:
    """Write lightweight static Open Graph share stubs at site/s/<slug>/index.html.

    When someone shares a story URL on Slack, WhatsApp, or LinkedIn, social crawlers read that
    story's exact headline, extreme metric, and climate context from Open Graph tags, while human
    visitors are redirected immediately to `/?story=<slug>`.
    """
    share_root = site_dir / "s"
    share_root.mkdir(parents=True, exist_ok=True)
    stories = bulletin.get("stories") or []

    active_slugs: set[str] = set()
    written: list[Path] = []
    for idx, st in enumerate(stories, start=1):
        if not isinstance(st, dict):
            continue
        raw_slug = str(st.get("id") or f"story-{idx}").strip()
        slug = "".join(ch if (ch.isalnum() or ch in "-_") else "-" for ch in raw_slug).strip("-") or f"story-{idx}"
        active_slugs.add(slug)

        headline = str(st.get("headline") or f"Weather Story {idx}").strip()
        stats = st.get("stats") or {}
        metric = str(stats.get("headline_metric") or "").strip()
        rank = str(stats.get("era5_rank") or "").strip()
        cues = st.get("cues") or []
        spoken = str(st.get("voice_script") or "").strip()
        if not spoken and cues:
            spoken = " ".join(str(c.get("spoken") or "").strip() for c in cues if isinstance(c, dict)).strip()
        lead_parts = [p for p in (metric, rank) if p]
        prefix = f"{' · '.join(lead_parts)} | " if lead_parts else ""
        desc = (prefix + (spoken or headline))[:260].strip()

        story_url = f"{SITE_BASE_URL}/s/{quote(slug)}/"
        target_rel = f"../../?story={quote(slug)}"
        html = (
            "<!doctype html>\n"
            '<html lang="en-GB">\n'
            "<head>\n"
            '  <meta charset="utf-8">\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"  <title>{xml_escape(headline)} · Aimsir Weather Headlines</title>\n"
            f'  <meta name="description" content="{xml_escape(desc)}">\n'
            f'  <link rel="canonical" href="{xml_escape(story_url)}">\n'
            '  <meta property="og:type" content="article">\n'
            '  <meta property="og:site_name" content="Aimsir · Weather Headlines">\n'
            f'  <meta property="og:title" content="{xml_escape(headline)}">\n'
            f'  <meta property="og:description" content="{xml_escape(desc)}">\n'
            f'  <meta property="og:url" content="{xml_escape(story_url)}">\n'
            f'  <meta property="og:image" content="{SITE_BASE_URL}/icon-512.png">\n'
            '  <meta name="twitter:card" content="summary">\n'
            f'  <meta name="twitter:title" content="{xml_escape(headline)}">\n'
            f'  <meta name="twitter:description" content="{xml_escape(desc)}">\n'
            f'  <meta name="twitter:image" content="{SITE_BASE_URL}/icon-512.png">\n'
            f'  <meta http-equiv="refresh" content="0; url={xml_escape(target_rel)}">\n'
            "  <style>body{margin:0;background:#061426;color:#f8fafc;font-family:system-ui,sans-serif;padding:32px;}"
            "a{color:#f4d400;}</style>\n"
            f'  <script>window.location.replace({json.dumps(target_rel)});</script>\n'
            "</head>\n"
            "<body>\n"
            f"  <h1>{xml_escape(headline)}</h1>\n"
            f"  <p>{xml_escape(desc)}</p>\n"
            f'  <p><a href="{xml_escape(target_rel)}">Open interactive 3D globe story</a></p>\n'
            "</body>\n"
            "</html>\n"
        )
        out_dir = share_root / slug
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / "index.html"
        tmp = out_file.with_suffix(".tmp.html")
        tmp.write_text(html, encoding="utf-8")
        tmp.replace(out_file)
        written.append(out_file)

    # Prune old story stub directories no longer in the current bulletin
    for child in share_root.iterdir():
        if child.is_dir() and child.name not in active_slugs:
            for sub in child.glob("*"):
                try:
                    sub.unlink()
                except OSError:
                    pass
            try:
                child.rmdir()
            except OSError:
                pass
    return written
