"""Rolling 7-day story memory for journalistic continuity and repetition damping.

Persisted as a compact JSON file alongside headlines.json on the orphan `data` branch.
Zero extra LLM calls: summaries are distilled from published cues and matched to incoming
hotspots by hazard type and distance so developing stories progress across bulletins while
quiet, unchanging anomalies rotate out.
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .scanner import haversine_km

HISTORY_MAX_AGE_DAYS = 7
HISTORY_MAX_EVENTS = 40
MATCH_RADIUS_KM = 600.0
COUNTRY_MATCH_RADIUS_KM = 950.0


def _parse_utc(iso_str: str | None) -> datetime | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str).strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _compatible_kinds(kind_a: str, kind_b: str) -> bool:
    a = (kind_a or "").strip().lower()
    b = (kind_b or "").strip().lower()
    if a == b:
        return True
    return {a, b} == {"wind", "cyclone"}


def candidate_primary_metric(cand: dict) -> tuple[float | None, str, bool]:
    """Return (value, units, higher_is_stronger) for comparing intensity across runs."""
    kind = str(cand.get("kind") or "").strip().lower()

    def _flt(key: str) -> float | None:
        v = cand.get(key)
        if v is None:
            return None
        try:
            f = float(v)
            return f if math.isfinite(f) else None
        except (TypeError, ValueError):
            return None

    if kind == "heat":
        v = _flt("t2m_max_24h_c")
        if v is None:
            v = _flt("anomaly_c")
        return (v, "°C", True)
    if kind == "cold":
        v = _flt("t2m_min_24h_c")
        if v is None:
            v = _flt("anomaly_c")
        return (v, "°C", False)
    if kind == "rain":
        return (_flt("rain_24h_mm"), "mm", True)
    if kind in ("cyclone", "wind"):
        v = _flt("gust_kmh")
        if v is None:
            ms = _flt("gust_ms") or _flt("wind_ms")
            v = ms * 3.6 if ms is not None else None
        return (v, "km/h", True)
    if kind == "pressure":
        v = _flt("mslp_hpa")
        higher_is_stronger = bool(v is not None and v >= 1015.0)
        return (v, "hPa", higher_is_stronger)
    return (None, "", True)


def _is_stronger(new_val: float, old_val: float, higher_is_stronger: bool) -> bool:
    return new_val > old_val if higher_is_stronger else new_val < old_val


def _classify_trajectory(
    kind: str,
    cur_val: float | None,
    last_val: float | None,
    peak_val: float | None,
) -> str:
    if cur_val is None or last_val is None:
        return "continuing"
    peak = peak_val if peak_val is not None else last_val
    k = (kind or "").strip().lower()
    if k == "heat":
        if cur_val >= last_val + 2.0 or cur_val >= peak + 1.5:
            return "intensifying"
        if cur_val <= peak - 3.0 and cur_val <= last_val - 1.5:
            return "easing"
        return "continuing"
    if k == "cold":
        if cur_val <= last_val - 2.0 or cur_val <= peak - 1.5:
            return "intensifying"
        if cur_val >= peak + 3.0 and cur_val >= last_val + 1.5:
            return "easing"
        return "continuing"
    if k == "rain":
        if cur_val >= max(last_val * 1.25, last_val + 15.0):
            return "intensifying"
        if peak > 0 and cur_val <= peak * 0.72 and cur_val < last_val:
            return "easing"
        return "continuing"
    if k in ("cyclone", "wind"):
        if cur_val >= last_val + 12.0 or cur_val >= peak + 10.0:
            return "intensifying"
        if cur_val <= peak - 15.0 and cur_val < last_val:
            return "easing"
        return "continuing"
    if k == "pressure":
        if peak < 1015.0:
            if cur_val <= last_val - 5.0:
                return "intensifying"
            if cur_val >= peak + 8.0 and cur_val > last_val:
                return "easing"
        else:
            if cur_val >= last_val + 5.0:
                return "intensifying"
            if cur_val <= peak - 8.0 and cur_val < last_val:
                return "easing"
    return "continuing"


def _distill_summary(story: dict) -> str:
    """Extract a concise 1-sentence summary from a published story without calling an LLM."""
    cues = story.get("cues") or []
    text = ""
    if cues and isinstance(cues[0], dict):
        text = str(cues[0].get("spoken") or "").strip()
    if not text:
        text = str(story.get("headline") or "").strip()
    # Strip the leading "Country/Region: " prefix if present so summaries stay crisp
    text = re.sub(r"^[^:]{2,42}:\s+", "", text)
    if len(text) > 170:
        text = text[:167].rstrip(" ,;:") + "..."
    return text


def seed_history_from_bulletin(bulletin: dict | None) -> dict:
    """Seed a starter history from the previous bulletin when story_history.json does not exist yet."""
    if not isinstance(bulletin, dict):
        return {"version": 1, "updated_utc": "", "events": []}
    gen_iso = str(bulletin.get("generated_utc") or "").strip()
    dt = _parse_utc(gen_iso) or datetime.now(timezone.utc)
    iso = _iso_utc(dt)
    events: list[dict] = []
    for st in bulletin.get("stories") or []:
        if not isinstance(st, dict):
            continue
        centre = st.get("centre") or {}
        try:
            lat, lon = float(centre["lat"]), float(centre["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        kind = str(st.get("hazard") or "wind").strip().lower()
        country = str(st.get("country") or "").strip()
        region = str(st.get("region") or "").strip()
        urls = [str(lk["url"]).strip() for lk in (st.get("news_links") or []) if isinstance(lk, dict) and lk.get("url")]
        events.append(
            {
                "event_id": str(st.get("id") or f"{dt:%Y-%m-%d}-{kind}-{len(events) + 1}"),
                "kind": kind,
                "country": country,
                "region": region,
                "lat": round(lat, 2),
                "lon": round(lon, 2),
                "first_seen_utc": iso,
                "last_seen_utc": iso,
                "appearances": 1,
                "consecutive_runs": 1,
                "peak_value": None,
                "last_value": None,
                "metric_units": "",
                "last_headline": str(st.get("headline") or "")[:140],
                "last_summary": _distill_summary(st),
                "cited_urls": urls[:12],
            }
        )
    return {"version": 1, "updated_utc": iso, "events": events}


def load_story_history(path: Path, fallback_bulletin: dict | None = None) -> dict:
    """Load story_history.json if present and valid; otherwise seed from the previous bulletin."""
    if path.exists():
        try:
            data = json.loads(path.read_text())
            if isinstance(data, dict) and isinstance(data.get("events"), list):
                return data
        except Exception:
            pass
    return seed_history_from_bulletin(fallback_bulletin)


def save_story_history(path: Path, history: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.json")
    tmp.write_text(json.dumps(history, indent=2, ensure_ascii=False))
    tmp.replace(path)


def match_candidate_to_event(
    cand: dict,
    events: list[dict],
    now_utc: datetime | None = None,
) -> dict | None:
    """Match an incoming candidate hotspot to a tracked event within the rolling window."""
    now = now_utc or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=HISTORY_MAX_AGE_DAYS)
    kind = str(cand.get("kind") or "").strip().lower()
    loc = cand.get("location") or {}
    country = str(loc.get("country") or cand.get("country") or "").strip().lower()
    try:
        lat, lon = float(cand["lat"]), float(cand["lon"])
    except (KeyError, TypeError, ValueError):
        return None

    best_ev: dict | None = None
    best_dist = float("inf")
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if not _compatible_kinds(kind, str(ev.get("kind") or "")):
            continue
        last_dt = _parse_utc(ev.get("last_seen_utc"))
        if last_dt is not None and last_dt < cutoff:
            continue
        try:
            ev_lat, ev_lon = float(ev["lat"]), float(ev["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        dist = haversine_km(lat, lon, ev_lat, ev_lon)
        ev_country = str(ev.get("country") or "").strip().lower()
        same_country = bool(country and ev_country and country == ev_country)
        limit = COUNTRY_MATCH_RADIUS_KM if same_country else MATCH_RADIUS_KM
        if dist <= limit and dist < best_dist:
            best_dist = dist
            best_ev = ev
    return best_ev


def compute_arc_and_fatigue(
    cand: dict,
    story_history: dict | None,
    now_utc: datetime | None = None,
) -> tuple[dict | None, float]:
    """Return (story_arc_dict_or_None, repetition_fatigue_penalty) for a candidate hotspot.

    Developing or intensifying events receive zero fatigue penalty so they remain in the
    bulletin as an ongoing story arc. Quiet, unchanging anomalies that have already run in
    two or more recent bulletins receive a gentle score penalty so fresher regions rotate in.
    """
    if not isinstance(story_history, dict):
        return (None, 0.0)
    events = story_history.get("events") or []
    if not events:
        return (None, 0.0)

    now = now_utc or datetime.now(timezone.utc)
    ev = match_candidate_to_event(cand, events, now_utc=now)
    if ev is None:
        return (None, 0.0)

    first_dt = _parse_utc(ev.get("first_seen_utc")) or now
    last_dt = _parse_utc(ev.get("last_seen_utc")) or now
    days_running = max(1, int(max(0.0, (now - first_dt).total_seconds()) // 86400) + 1)
    hours_since_last = max(0.0, (now - last_dt).total_seconds() / 3600.0)
    appearances = max(1, int(ev.get("appearances") or 1))
    consecutive = max(0, int(ev.get("consecutive_runs") or 0))

    cur_val, _, _ = candidate_primary_metric(cand)
    trajectory = _classify_trajectory(
        str(cand.get("kind") or ""),
        cur_val,
        ev.get("last_value"),
        ev.get("peak_value"),
    )

    prev_urls = {str(u).strip() for u in (ev.get("cited_urls") or []) if u}
    lead_urls = {
        str(n["url"]).strip()
        for n in (cand.get("news_leads") or [])
        if isinstance(n, dict) and n.get("url")
    }
    fresh_news_count = len(lead_urls - prev_urls)

    # Fatigue applies only when a story was already covered recently (within 30 h) for 2+ runs
    # and is NOT intensifying. Fresh breaking news softens the penalty.
    fatigue = 0.0
    if trajectory != "intensifying" and hours_since_last <= 30.0 and consecutive >= 2:
        if consecutive == 2:
            fatigue = 1.0 if fresh_news_count >= 2 else 2.8
        elif consecutive == 3:
            fatigue = 2.0 if fresh_news_count >= 2 else 4.8
        else:
            fatigue = 3.0 if fresh_news_count >= 2 else 6.5

    arc = {
        "status": f"day_{days_running}_{trajectory}",
        "days_running": days_running,
        "bulletins_covered": appearances,
        "trajectory": trajectory,
        "previous_headline": str(ev.get("last_headline") or ""),
        "previous_summary": str(ev.get("last_summary") or ""),
    }
    return (arc, fatigue)


def attach_story_arcs(
    candidates: list[dict],
    story_history: dict | None,
    now_utc: datetime | None = None,
) -> list[dict]:
    """Annotate each candidate with its matched `story_arc` (if any) and `_arc_fatigue` score."""
    for c in candidates:
        arc, fatigue = compute_arc_and_fatigue(c, story_history, now_utc=now_utc)
        if arc is not None:
            c["story_arc"] = arc
        else:
            c.pop("story_arc", None)
        c["_arc_fatigue"] = fatigue
    return candidates


def update_story_history(
    story_history: dict | None,
    bulletin: dict,
    candidates: list[dict] | None = None,
    now_utc: datetime | None = None,
) -> dict:
    """Update rolling 7-day story memory from a freshly published bulletin."""
    now = now_utc or _parse_utc(bulletin.get("generated_utc")) or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=HISTORY_MAX_AGE_DAYS)
    iso = _iso_utc(now)

    existing_events = list((story_history or {}).get("events") or [])
    kept_events: list[dict] = []
    for ev in existing_events:
        if not isinstance(ev, dict):
            continue
        last_dt = _parse_utc(ev.get("last_seen_utc"))
        if last_dt is not None and last_dt < cutoff:
            continue
        kept_events.append(dict(ev))

    matched_ids: set[int] = set()
    cands = candidates or []

    for st in bulletin.get("stories") or []:
        if not isinstance(st, dict):
            continue
        centre = st.get("centre") or {}
        try:
            lat, lon = float(centre["lat"]), float(centre["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        kind = str(st.get("hazard") or "wind").strip().lower()
        country = str(st.get("country") or "").strip()
        region = str(st.get("region") or "").strip()
        urls = [str(lk["url"]).strip() for lk in (st.get("news_links") or []) if isinstance(lk, dict) and lk.get("url")]

        # Pull the numeric forecast metric from the matching candidate (if available)
        cur_val: float | None = None
        units = ""
        higher_is_stronger = True
        if cands:
            nearest_cand = min(
                cands,
                key=lambda c: haversine_km(lat, lon, float(c["lat"]), float(c["lon"])),
                default=None,
            )
            if nearest_cand is not None and haversine_km(lat, lon, float(nearest_cand["lat"]), float(nearest_cand["lon"])) <= 450.0:
                cur_val, units, higher_is_stronger = candidate_primary_metric(nearest_cand)

        probe = {"kind": kind, "lat": lat, "lon": lon, "country": country}
        matched = match_candidate_to_event(probe, kept_events, now_utc=now)
        summary = _distill_summary(st)
        headline = str(st.get("headline") or "")[:140]

        if matched is not None:
            idx = kept_events.index(matched)
            matched_ids.add(idx)
            matched["lat"] = round(lat, 2)
            matched["lon"] = round(lon, 2)
            matched["last_seen_utc"] = iso
            matched["appearances"] = int(matched.get("appearances") or 1) + 1
            matched["consecutive_runs"] = int(matched.get("consecutive_runs") or 0) + 1
            if country:
                matched["country"] = country
            if region:
                matched["region"] = region
            if cur_val is not None:
                prev_peak = matched.get("peak_value")
                if prev_peak is None or _is_stronger(cur_val, float(prev_peak), higher_is_stronger):
                    matched["peak_value"] = round(cur_val, 1)
                matched["last_value"] = round(cur_val, 1)
                if units:
                    matched["metric_units"] = units
            matched["last_headline"] = headline
            matched["last_summary"] = summary
            prev_urls = [str(u).strip() for u in (matched.get("cited_urls") or []) if u]
            merged_urls = list(dict.fromkeys(urls + prev_urls))[:12]
            matched["cited_urls"] = merged_urls
        else:
            slug = re.sub(r"[^a-z0-9-]+", "-", f"{now:%Y-%m-%d}-{kind}-{country or region or 'event'}".lower()).strip("-")
            kept_events.append(
                {
                    "event_id": str(st.get("id") or slug),
                    "kind": kind,
                    "country": country,
                    "region": region,
                    "lat": round(lat, 2),
                    "lon": round(lon, 2),
                    "first_seen_utc": iso,
                    "last_seen_utc": iso,
                    "appearances": 1,
                    "consecutive_runs": 1,
                    "peak_value": round(cur_val, 1) if cur_val is not None else None,
                    "last_value": round(cur_val, 1) if cur_val is not None else None,
                    "metric_units": units,
                    "last_headline": headline,
                    "last_summary": summary,
                    "cited_urls": urls[:12],
                }
            )
            matched_ids.add(len(kept_events) - 1)

    # Reset consecutive streak on events that rotated out of this bulletin
    for idx, ev in enumerate(kept_events):
        if idx not in matched_ids:
            ev["consecutive_runs"] = 0

    kept_events.sort(key=lambda e: str(e.get("last_seen_utc") or ""), reverse=True)
    return {
        "version": 1,
        "updated_utc": iso,
        "events": kept_events[:HISTORY_MAX_EVENTS],
    }
