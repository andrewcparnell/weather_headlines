"""Tests for place naming, the template fallback writer, and the Claude writer brief."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import numpy as np

from pipeline.opendata import LiveWeatherFields


def _weather(now: datetime, mslp: np.ndarray | None = None) -> LiveWeatherFields:
    zeros = np.zeros((721, 1440), dtype=np.float32)
    return LiveWeatherFields(
        run_time=now - timedelta(hours=9),
        valid_time=now,
        step_hours=9,
        rain_window_hours=(0, 24),
        lats=np.linspace(90.0, -90.0, 721, dtype=np.float32),
        lons=(np.arange(1440, dtype=np.float32) * 0.25) - 180.0,
        t2m_c=zeros,
        u10=zeros,
        v10=zeros,
        wind_speed=zeros,
        gust_max=zeros,
        rain_24h_mm=zeros,
        mslp_hpa=zeros + 1013.0 if mslp is None else mslp,
        rain_window_start_utc=now - timedelta(hours=9),
        rain_window_end_utc=now + timedelta(hours=15),
    )


def _cand(i: int, kind: str, lat: float, lon: float, **era_over) -> dict:
    era = {
        "rank_since_1940": None,
        "rank_available": False,
        "wmo_tmax_normal_c": 20.0,
        "wmo_tmin_normal_c": 8.0,
        "persistence": {
            "warm_days_above_p90_tmax_last_14": 6,
            "cold_days_below_p10_tmin_last_14": 1,
            "wet_days_ge_10mm_last_28": 7,
            "days_gust_over_65kmh_last_28": 8,
            "rain_28d_pct_of_normal": 170.0,
            "daily_rain_normal_mm": 4.0,
            "expected_rain_28d_mm": 112.0,
            "local_gust_p90_kmh": 60.0,
        },
        "climate_shift": {"local_seasonal_warming_c_since_1940_1979": None},
    }
    era.update(era_over)
    return {
        "id": f"cand-{i}",
        "kind": kind,
        "lat": lat,
        "lon": lon,
        "peak_value": 1.0,
        "units": "",
        "t2m_c": 31.0 if kind == "heat" else (-12.0 if kind == "cold" else 15.0),
        "t2m_max_24h_c": 33.0 if kind == "heat" else 5.0,
        "t2m_min_24h_c": -14.0 if kind == "cold" else 10.0,
        "anom_c": 9.0 if kind != "cold" else -9.0,
        "rain_24h_mm": 130.0 if kind == "rain" else 5.0,
        "wind_ms": 15.0,
        "gust_ms": 33.0,
        "mslp_hpa": 1004.0,
        "era5": era,
    }


def test_describe_location_names_states_for_large_countries_and_handles_offshore():
    from pipeline.places import describe_location

    ok = describe_location(35.5, -97.5)
    assert ok["headline_prefix"] == "Oklahoma, USA"
    assert ok["country"] == "United States" and not ok["offshore"]

    vn = describe_location(15.5, 108.5)
    assert vn["headline_prefix"] == "Vietnam"

    # 82 km off Peru must be Peru (the old nearest-centroid lookup said Ecuador)
    pe = describe_location(-5.0, -82.0)
    assert pe["country"] == "Peru" and pe["offshore"]

    ru = describe_location(65.0, 87.0)
    assert ru["headline_prefix"] == "Krasnoyarsk Krai, Russia"
    assert ru["nearest_town"] == "Turukhansk"

    # Open ocean: no country at all rather than a guess
    assert describe_location(0.0, -140.0)["country"] == ""


def test_writer_payload_is_json_serialisable_with_datetime_rain_window():
    """Regression: datetime fields crashed json.dumps, so every run fell back to template text."""
    from pipeline.news_agent import build_writer_payload

    now = datetime(2026, 11, 28, 3, tzinfo=timezone.utc)
    payload = build_writer_payload(_weather(now), [_cand(1, "rain", 15.5, 108.5)], [], [], fetch_news=False)
    text = json.dumps(payload)
    assert payload["rain_window_start_utc"] == "2026-11-27T18:00:00Z"
    assert "2026-11-28T18:00:00Z" in text


def test_fallback_writer_uses_state_prefix_varied_wording_and_no_invented_rank():
    from pipeline.news_agent import build_deterministic_bulletin
    from pipeline.places import attach_location_context

    now = datetime(2026, 11, 28, 3, tzinfo=timezone.utc)
    weather = _weather(now)
    cands = attach_location_context(
        [
            _cand(1, "heat", 35.5, -97.5),  # Oklahoma
            _cand(2, "heat", -25.0, 135.0),  # Northern Territory
            _cand(3, "rain", 15.5, 108.5),  # Vietnam
            _cand(4, "rain", 14.0, 121.0),  # Philippines
            _cand(5, "cold", 61.0, 95.0),  # Krasnoyarsk Krai
        ],
        weather,
    )
    bulletin = build_deterministic_bulletin(weather, cands, warnings=[], fetch_live_rss=False)
    stories = bulletin["stories"]
    heads = [st["headline"] for st in stories]
    assert any(h.startswith("Oklahoma, USA:") for h in heads)
    assert any(h.startswith("Krasnoyarsk Krai, Russia:") for h in heads)

    # Two stories of the same hazard must not share a headline or opening line template
    by_kind: dict[str, list[dict]] = {}
    for st in stories:
        by_kind.setdefault(st["hazard"], []).append(st)
    for group in by_kind.values():
        if len(group) == 2:
            a, b = group
            assert a["headline"].split(":", 1)[1][:25] != b["headline"].split(":", 1)[1][:25]
            assert a["cues"][0]["spoken"].split(":", 1)[1][:25] != b["cues"][0]["spoken"].split(":", 1)[1][:25]

    blob = json.dumps(stories).lower()
    # No rank or percentile was available, so none may be claimed
    assert "since 1940" not in blob and "top 1%" not in blob and "wettest 1%" not in blob
    # And no invented long-term warming figure either
    assert "mid-twentieth century" not in blob


def test_storm_story_uses_nearby_low_centre_pressure():
    from pipeline.news_agent import build_deterministic_bulletin
    from pipeline.places import attach_location_context

    now = datetime(2026, 11, 28, 3, tzinfo=timezone.utc)
    lat = np.linspace(90, -90, 721)[:, None]
    lon = (np.arange(1440) * 0.25 - 180)[None, :]
    mslp = (1013.0 - 45.0 * np.exp(-((lat - 64.0) ** 2 + ((lon + 22.0) * 0.45) ** 2) / 8.0)).astype(np.float32)
    weather = _weather(now, mslp=mslp)
    cands = attach_location_context(
        [
            _cand(1, "cyclone", 62.5, -15.5),
            _cand(2, "rain", 15.5, 108.5),
            _cand(3, "heat", -25.0, 135.0),
            _cand(4, "cold", 61.0, 95.0),
            _cand(5, "heat", 35.5, -97.5),
        ],
        weather,
    )
    assert cands[0]["low_centre"]["mslp_hpa"] < 975
    bulletin = build_deterministic_bulletin(weather, cands, warnings=[], fetch_live_rss=False)
    storm = next(st for st in bulletin["stories"] if st["hazard"] == "cyclone")
    assert "968 hPa" in storm["cues"][0]["spoken"] and "deep" in storm["cues"][0]["spoken"]


def test_era5_seasonal_windows_cost_one_call_per_location_per_year(monkeypatch, tmp_path):
    """The ranking history is fetched as 14-day windows (1 API call per location per year), all years 1940-2025."""
    from datetime import date

    import pipeline.climatology as clim

    monkeypatch.setattr(clim, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(clim, "OPEN_METEO_BUDGET_PER_MIN", 1e9)
    calls: list[str] = []

    def fake_get(url, deadline, stop):
        calls.append(url)
        from urllib.parse import parse_qs, urlparse

        q = parse_qs(urlparse(url).query)
        start, end = date.fromisoformat(q["start_date"][0]), date.fromisoformat(q["end_date"][0])
        assert (end - start).days == 13  # 14 days -> one call per location
        n = len(q["latitude"][0].split(","))
        days = [(start + timedelta(days=i)).isoformat() for i in range(14)]
        year = start.year if start.month == 11 else end.year
        return [
            {
                "daily": {
                    "time": days,
                    "temperature_2m_max": [20.0 + (year - 1940) * 0.01] * 14,
                    "temperature_2m_min": [10.0] * 14,
                    "precipitation_sum": [1.0] * 14,
                    "wind_gusts_10m_max": [12.0] * 14,
                }
            }
            for _ in range(n)
        ]

    monkeypatch.setattr(clim, "_get_json_with_rate_limit", fake_get)
    cands = [_cand(1, "heat", 11.0, 18.5), _cand(2, "rain", 15.5, 108.5)]
    vt = datetime(2026, 11, 28, 9, tzinfo=timezone.utc)
    hist = clim.fetch_era5_seasonal_windows(cands, vt)
    assert len(calls) == 86  # one request per year, both locations in each request
    for h in hist:
        assert h is not None and len(np.unique(h["years"])) == 86 and len(h["tmax"]) == 86 * 14

    # Second run is served from the cache without any requests
    calls.clear()
    assert all(h is not None for h in clim.fetch_era5_seasonal_windows(cands, vt)) and calls == []


def test_fact_check_accepts_spelled_out_units_and_supported_hedges():
    from pipeline.validator import _speed_to_ms, extract_numbers_by_unit, remove_supported_hedged_figures

    # "kilometres per hour" written out must not be read as metres per second
    assert abs(_speed_to_ms(139.0, "kilometres per hour") - 38.6) < 0.1
    (v, _), = extract_numbers_by_unit("gusts near 139 kilometres per hour")["speed_ms"]
    assert abs(v - 38.6) < 0.1

    pools = {"temp": [12.4, 0.9], "rain": [320.0], "speed": [38.7]}
    assert remove_supported_hedged_figures("more than 10 °C above normal", pools).strip() == "above normal"
    assert remove_supported_hedged_figures("10 mm or more", pools).strip() == ""
    assert remove_supported_hedged_figures("nearly 140 km/h", pools).strip() == ""
    # Unsupported claims stay in the text and are still checked
    assert "400 mm" in remove_supported_hedged_figures("more than 400 mm", pools)
    assert "15 °C" in remove_supported_hedged_figures("15 °C warmer", pools)


def test_claude_retry_keeps_same_tools_and_has_room_to_finish(monkeypatch):
    """A truncated first reply is retried in the same conversation with an identical tool list
    (newer models reject thinking blocks replayed under a different tool list) and a large max_tokens."""
    import types

    import anthropic

    from pipeline import news_agent
    from pipeline.places import attach_location_context

    now = datetime(2026, 11, 28, 3, tzinfo=timezone.utc)
    weather = _weather(now)
    cands = attach_location_context(
        [
            _cand(1, "heat", 35.5, -97.5),
            _cand(2, "heat", -25.0, 135.0),
            _cand(3, "rain", 15.5, 108.5),
            _cand(4, "rain", 14.0, 121.0),
            _cand(5, "cold", 61.0, 95.0),
        ],
        weather,
    )
    good = news_agent.build_deterministic_bulletin(weather, cands, warnings=[], fetch_live_rss=False)
    for st in good["stories"]:
        st["news_links"] = [{"source": "Example", "title": "x", "url": "https://example.org/news/2026/11/28/weather-story"}]
    replies = [
        ("max_tokens", '{"stories": [{"id": "trunc'),
        ("end_turn", json.dumps({"stories": good["stories"]})),
    ]
    calls: list[dict] = []

    class FakeStream:
        def __init__(self, kw):
            self.kw = kw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            stop, text = replies[len(calls) - 1]
            return types.SimpleNamespace(stop_reason=stop, content=[types.SimpleNamespace(type="text", text=text)])

    class FakeMessages:
        def stream(self, **kw):
            calls.append(kw)
            return FakeStream(kw)

    monkeypatch.setattr(anthropic, "Anthropic", lambda api_key=None, **kw: types.SimpleNamespace(messages=FakeMessages()))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(news_agent, "_safe_news", lambda c: [])
    monkeypatch.setattr("pipeline.validator.check_url_resolves", lambda u, timeout=8: True)

    monkeypatch.setattr(news_agent, "WEB_SEARCHES_PER_REQUEST", 2)
    bulletin = news_agent.generate_headlines_with_claude(weather, cands, [], None)
    assert len(calls) == 2
    assert calls[0]["tools"] == calls[1]["tools"]
    assert calls[0]["max_tokens"] >= 32000
    assert calls[0]["output_config"] == {"effort": "low"}
    assert calls[0]["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert bulletin["generator"].startswith("anthropic:")

    # Default: no web search at all (the cheap mode), so no tools are sent
    calls.clear()
    monkeypatch.setattr(news_agent, "WEB_SEARCHES_PER_REQUEST", 0)
    news_agent.generate_headlines_with_claude(weather, cands, [], None)
    assert "tools" not in calls[0]
    assert calls[0]["max_tokens"] >= 32000


def test_cheap_mode_brief_is_small_and_news_is_limited_to_leads():
    from pipeline import news_agent
    from pipeline.places import attach_location_context

    now = datetime(2026, 11, 28, 3, tzinfo=timezone.utc)
    weather = _weather(now)
    cands = attach_location_context([_cand(i, k, la, lo) for i, (k, la, lo) in enumerate(
        [("heat", 35.5, -97.5), ("heat", -25.0, 135.0), ("rain", 15.5, 108.5), ("rain", 14.0, 121.0),
         ("cold", 61.0, 95.0), ("rain", 45.0, 10.0), ("cyclone", 62.5, -15.5), ("heat", 11.0, 18.5)])], weather)
    from pipeline.config import STORIES_PER_BULLETIN

    payload = news_agent.build_writer_payload(weather, cands[:STORIES_PER_BULLETIN], [], [], fetch_news=False)
    text = json.dumps(payload, separators=(",", ":"))
    assert len(payload["stories_to_write"]) == STORIES_PER_BULLETIN == 7
    assert len(text) < 1200 * STORIES_PER_BULLETIN  # roughly 300-400 tokens per story without news
    first = payload["stories_to_write"][0]
    assert first["location"]["headline_prefix"] == "Oklahoma, USA"
    assert "anomaly_c" not in json.dumps(first)  # the one-hour anomaly is never offered for comparisons
    assert first["needs_more_news"] == 3

    draft = {"stories": [{
        "cues": [{"spoken": f"Sentence {i}.", "ticker": f"**{i}**", "layer": "rain"} for i in range(5)],
        "news_links": [{"url": "https://ok.example/a-1"}, {"url": "https://made-up.example/b-2"}],
        "news_facts": [{"claim": "x", "source_url": "https://made-up.example/b-2"}],
    }]}
    news_agent.complete_story_fields(draft)
    st = draft["stories"][0]
    assert len(st["beats"]) == 4 and "**0**" in st["ticker"]
    news_agent._restrict_news_to_leads(draft, {"https://ok.example/a-1"})
    assert [lk["url"] for lk in st["news_links"]] == ["https://ok.example/a-1"] and st["news_facts"] == []


def test_usage_meter_estimates_cost():
    import types

    from pipeline.news_agent import UsageMeter

    m = UsageMeter()
    usage = types.SimpleNamespace(input_tokens=1000, output_tokens=6000, cache_creation_input_tokens=4000,
                                  cache_read_input_tokens=0, server_tool_use=None)
    m.add("claude-sonnet-5-5", types.SimpleNamespace(usage=usage))
    # 1k x $2 + 6k x $10 + 4k x $2.5 per million = $0.072
    assert abs(m.cost_usd() - 0.072) < 1e-9
    assert "about $0.072" in m.summary()


def test_negative_temperatures_may_be_written_as_magnitudes():
    """'8 °C below freezing' for a typical high of -8.2 °C must pass (seen in a live run)."""
    from pipeline.validator import validate_story_numbers_against_candidates

    cand = _cand(1, "heat", 53.5, -94.5)
    cand["era5"]["wmo_tmax_normal_c"] = -8.2
    story = {
        "centre": {"lat": 53.5, "lon": -94.5},
        "headline": "Manitoba, Canada: winter on hold",
        "stats": {},
        "cues": [{"spoken": "Normally, afternoons here barely climb past 8 °C below freezing at this time of year."}],
        "beats": [],
        "news_facts": [],
    }
    assert validate_story_numbers_against_candidates("stories[0]", story, [cand]) == []


def _fake_claude(monkeypatch, replies):
    import types

    import anthropic

    from pipeline import news_agent

    calls: list[dict] = []

    class FakeStream:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            text = replies[min(len(calls), len(replies)) - 1]
            return types.SimpleNamespace(stop_reason="end_turn", content=[types.SimpleNamespace(type="text", text=text)])

    class FakeMessages:
        def stream(self, **kw):
            calls.append(kw)
            return FakeStream()

    monkeypatch.setattr(anthropic, "Anthropic", lambda api_key=None, **kw: types.SimpleNamespace(messages=FakeMessages()))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(news_agent, "_safe_news", lambda c: [])
    monkeypatch.setattr("pipeline.validator.check_url_resolves", lambda u, timeout=8: True)
    return calls


def _five_cands():
    from pipeline.places import attach_location_context

    now = datetime(2026, 11, 28, 3, tzinfo=timezone.utc)
    weather = _weather(now)
    cands = attach_location_context(
        [
            _cand(1, "heat", 35.5, -97.5),
            _cand(2, "heat", -25.0, 135.0),
            _cand(3, "rain", 15.5, 108.5),
            _cand(4, "rain", 14.0, 121.0),
            _cand(5, "cold", 61.0, 95.0),
            _cand(6, "rain", 45.0, 10.0),
        ],
        weather,
    )
    return weather, cands


def test_failing_story_is_fixed_by_a_targeted_retry_not_template_text(monkeypatch):
    from pipeline import news_agent

    weather, cands = _five_cands()
    stories = news_agent.build_deterministic_bulletin(weather, cands[:5], warnings=[], fetch_live_rss=False)["stories"]
    for i, st in enumerate(stories):
        st["id"] = f"claude-{i}"
        st["news_links"] = []
    good_story_4 = json.loads(json.dumps(stories[4]))
    stories[4]["headline"] = stories[4]["headline"] + " and 999 mm of rain"
    calls = _fake_claude(
        monkeypatch,
        [json.dumps({"stories": stories}), json.dumps({"stories": {"4": good_story_4}})],
    )
    bulletin = news_agent.generate_headlines_with_claude(weather, cands[:5], [], None)
    assert len(calls) == 2 and {c["model"] for c in calls} == {"claude-sonnet-5-5"}
    retry_request = calls[1]["messages"][-1]["content"]
    assert "Include just these stories: 4" in retry_request and "999 mm" in retry_request
    assert [st["id"] for st in bulletin["stories"]] == [f"claude-{i}" for i in range(5)]
    assert "999" not in bulletin["stories"][4]["headline"]

def test_unusable_bulletin_falls_back_to_template_without_trying_another_model(monkeypatch):
    import pytest

    from pipeline import news_agent

    weather, cands = _five_cands()
    calls = _fake_claude(monkeypatch, [json.dumps({"stories": []})])
    with pytest.raises(news_agent.WriterValidationError):
        news_agent.generate_headlines_with_claude(weather, cands, [], None)
    assert {c["model"] for c in calls} == {"claude-sonnet-5-5"}


def test_temperature_comparisons_use_daily_highs_not_the_hourly_anomaly():
    """Live bug: Chad 40 °C vs typical high 36 °C was described as 'around seven degrees warmer'."""
    from pipeline.validator import validate_story_numbers_against_candidates

    cand = _cand(1, "heat", 11.0, 18.5)
    cand.update({"t2m_max_24h_c": 39.9, "anom_c": 7.9})
    cand["era5"]["wmo_tmax_normal_c"] = 36.2
    story = lambda text: {  # noqa: E731
        "centre": {"lat": 11.0, "lon": 18.5}, "headline": "Chad: hot", "stats": {}, "beats": [], "news_facts": [],
        "cues": [{"spoken": text}],
    }
    bad = validate_story_numbers_against_candidates("s", story("That is around seven degrees warmer than usual for the date."), [cand])
    assert bad and "+3.7" in bad[0]
    assert validate_story_numbers_against_candidates("s", story("Highs near 40 °C, about 4 degrees above the usual high."), [cand]) == []


def test_choose_stories_prefers_news_land_and_variety():
    from pipeline.news_leads import choose_stories

    def c(i, kind, lat, lon, leads, country="X", offshore_km=0):
        return {"id": f"c{i}", "kind": kind, "lat": lat, "lon": lon, "news_leads": [{}] * leads,
                "location": {"country": country, "offshore_km": offshore_km}}

    cands = [
        c(1, "heat", 11.0, 18.5, 0, "Chad"),
        c(2, "heat", 12.0, 36.0, 0, "Ethiopia"),  # near-duplicate of Chad
        c(3, "rain", 17.5, -104.0, 0, "Mexico", offshore_km=174),  # rain far out at sea
        c(4, "rain", 15.5, 108.5, 3, "Vietnam"),
        c(5, "cyclone", 62.5, -15.5, 3, "Iceland", offshore_km=60),
        c(6, "cold", 50.5, 2.5, 2, "France"),
        c(7, "heat", 53.5, -94.5, 1, "Canada"),
        c(8, "rain", -30.0, 150.0, 0, ""),  # open ocean
    ]
    assert len(choose_stories(cands)) == 7  # the configured bulletin length
    names = [x["location"]["country"] for x in choose_stories(cands, n=5)]
    assert names[:2] == ["Vietnam", "Iceland"] and "France" in names
    assert not {"Chad", "Ethiopia"} <= set(names)  # no near-identical heat stories side by side
    assert "Mexico" not in names and "" not in names  # rain far out at sea, open ocean


def test_gather_news_keeps_recent_relevant_reputable_local_articles(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from pipeline import news_leads

    now = datetime.now(timezone.utc)
    articles = [
        {"title": "Heavy rain floods homes in central Vietnam", "url": "https://news.tuoitre.vn/heavy-rain-floods-homes-123.htm",
         "summary": "Heavy rain has isolated nearly 1,000 households in Quang Ngai.", "source": "news.tuoitre", "published": now},
        {"title": "Vietnam floods leave 90 dead", "url": "https://www.theguardian.com/world/2025/nov/20/vietnam-floods-90",
         "summary": "", "source": "The Guardian", "published": now - timedelta(days=370)},  # too old
        {"title": "Vietnam floods: what we know", "url": "https://uk.news.yahoo.com/vietnam-floods-what-we-know-1.html",
         "summary": "", "source": "Yahoo News UK", "published": now},  # unreliable aggregator
        {"title": "Viettel launches satellite internet in Vietnam", "url": "https://e.vnexpress.net/news/viettel-starlink-1.html",
         "summary": "", "source": "VnExpress", "published": now},  # not about the weather
    ]
    monkeypatch.setattr(news_leads, "search_bing_news", lambda q: articles)
    monkeypatch.setattr(news_leads, "search_google_news", lambda q: [])
    monkeypatch.setattr("pipeline.validator.check_url_resolves", lambda u, timeout=8: True)
    cand = {"kind": "rain", "location": {"country": "Vietnam", "country_domain": "vn"}}
    leads = news_leads.gather_news(cand)
    assert [n["source"] for n in leads] == ["news.tuoitre"]
    assert leads[0]["summary"].startswith("Heavy rain has isolated")


def test_build_fails_instead_of_publishing_template_text(monkeypatch, tmp_path):
    from pipeline import build

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert not build._is_recent_valid_bulletin({"generator": "era5-deterministic", "stories": []})
    # Writer failure must surface as a build failure, never as template text
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")

    def boom(*a, **k):
        raise RuntimeError("writer exploded")

    monkeypatch.setattr(build, "generate_headlines_with_claude", boom)
    monkeypatch.setattr(build, "build_deterministic_bulletin", lambda *a, **k: (_ for _ in ()).throw(AssertionError("template used")))
    now = datetime(2026, 11, 28, 3, tzinfo=timezone.utc)
    monkeypatch.setattr(build, "fetch_live_weather", lambda: _weather(now))
    monkeypatch.setattr(build, "load_era5_historical_context", lambda *a, **k: (None, None, "x", None))
    monkeypatch.setattr(build, "detect_global_candidates", lambda *a, **k: ([], None, None))
    monkeypatch.setattr(build, "package_globe_layers", lambda *a, **k: {"isobars": [], "pressure_centres": []})
    monkeypatch.setattr(build, "attach_location_context", lambda c, *a, **k: c)
    monkeypatch.setattr(build, "attach_news", lambda c: c)
    monkeypatch.setattr(build, "choose_stories", lambda c, n=5: c)
    monkeypatch.setattr(build, "enrich_all_candidates", lambda *a, **k: [])
    monkeypatch.setattr(build, "fetch_global_warnings", lambda **k: [])
    import pytest

    with pytest.raises(build.BulletinError):
        build.run_pipeline(out_dir=tmp_path)
    assert not (tmp_path / "headlines.json").exists()


def test_news_citation_rule_needs_three_working_links_not_every_lead():
    """Live failure: the writer rightly skipped a lead whose link did not load, and the old rule
    ('cite every lead') rejected the whole bulletin three times."""
    from pipeline.news_agent import check_story_news

    payload = {"stories_to_write": [
        {"news_leads": [{"url": f"https://a.example/news/{i}"} for i in range(4)]},
        {"news_leads": [{"url": "https://b.example/news/1"}]},
    ]}
    three = [{"url": f"https://a.example/news/{i}"} for i in (0, 1, 3)]
    assert check_story_news([{"news_links": three}, {"news_links": [{"url": "https://b.example/news/1"}]}], payload) == []
    errs = check_story_news([{"news_links": three[:2]}, {"news_links": []}], payload)
    assert len(errs) == 2 and "at least 3" in errs[0] and "at least 1" in errs[1]


def test_rain_brief_gives_the_record_year_but_not_the_incomparable_record_total():
    from pipeline.news_agent import slim_candidate

    cand = _cand(1, "rain", 15.5, 108.5, rank_since_1940=1, rank_available=True, clear_record=False,
                 previous_record_value=190.0, previous_record_year=1971, units="mm")
    hist = slim_candidate(cand)["history"]
    assert hist["previous_record_year"] == 1971 and "previous_record_value" not in hist


def test_hourly_freshness_check_only_runs_when_a_new_forecast_is_out():
    from pipeline.check_fresh import bulletin_due

    now = datetime(2026, 11, 28, 14, 25, tzinfo=timezone.utc)
    run06, run12 = datetime(2026, 11, 28, 6, tzinfo=timezone.utc), datetime(2026, 11, 28, 12, tzinfo=timezone.utc)
    fresh = {"stories": [{}], "generator": "anthropic:x", "generated_utc": "2026-11-28T13:30:00Z",
             "stories_model_run_utc": "2026-11-28T06:00:00Z"}
    assert bulletin_due(fresh, run06, now)[0] is False  # nothing new yet: skip, no cost
    assert bulletin_due(fresh, run12, now)[0] is True  # new ECMWF run: write a new bulletin
    assert bulletin_due(dict(fresh, generated_utc="2026-11-28T05:00:00Z"), run06, now)[0] is True  # too old
    assert bulletin_due(None, run06, now)[0] is True
    assert bulletin_due(dict(fresh, generator="era5-deterministic"), run06, now)[0] is True


def test_surface_fields_never_pick_a_pressure_level():
    """Live bug: the index lists `z` on pressure levels and at the surface, in varying order. Taking the
    first `z` returned the 300 hPa height (~9 km) as terrain and turned the whole anomaly map red."""
    from pipeline.opendata import select_index_row

    rows = [
        {"param": "z", "levtype": "pl", "levelist": "300", "_offset": 1},
        {"param": "z", "levtype": "pl", "levelist": "500", "_offset": 2},
        {"param": "z", "levtype": "sfc", "_offset": 3},
    ]
    assert select_index_row(rows, "z")["_offset"] == 3
    assert select_index_row(rows, "z", levelist=500)["_offset"] == 2
    assert select_index_row(rows[:2], "z") is None


def test_implausible_elevation_field_is_never_used_for_the_lapse_rate():
    from pipeline.climatology import orography_is_plausible

    era5 = np.zeros((10, 10), dtype=np.float32)
    era5[2:4, 2:4] = 3000.0
    good = era5 + np.random.default_rng(0).normal(0, 80, era5.shape).astype(np.float32)
    assert orography_is_plausible(good, era5)
    assert not orography_is_plausible(era5 + 9100.0, era5)  # a 300 hPa height field


def test_ranking_years_must_come_from_the_data():
    from pipeline.validator import validate_history_years

    cand = {"era5": {"previous_record_year": 1978, "last_exceeded_year": 1976,
                     "top_years": [{"year": 1950, "value": 38.4}, {"year": 1976, "value": 38.0}]}}
    ok = "The windiest late-November day here since 1976; only 1950 has been windier. Records go back to 1940."
    assert validate_history_years("s", ok, cand, "") == []
    errs = validate_history_years("s", "The strongest since 1962.", cand, "")
    assert errs and "1962" in errs[0] and "1976" in errs[0]
    # A year quoted from a cited news fact is fine
    assert validate_history_years("s", "The worst floods since 1999.", cand, "Worst floods since 1999, officials say") == []


def test_nearby_cities_for_map_labels():
    from pipeline.places import attach_nearby_cities, nearby_cities

    names = [c["name"] for c in nearby_cities([(39.3, 22.9)])]  # Volos, Greece
    assert names[0] == "Volos"  # the nearest sizeable town always comes first
    assert "Athens" in names and len(names) <= 6
    b = attach_nearby_cities({"stories": [{"centre": {"lat": 39.3, "lon": 22.9}, "cues": [{"lat": 38.0, "lon": 23.7}]}]})
    assert b["stories"][0]["nearby_cities"][0]["name"] == "Volos"
    assert nearby_cities([(0.0, -140.0)]) == []  # open ocean: nothing to label


def test_rate_limited_history_download_gives_up_fast_instead_of_hanging(monkeypatch, tmp_path):
    """Live incident: Open-Meteo refused GitHub's shared IPs and the retry logic kept the build running
    for over two hours. Now the first 429 stops every request and the run goes on without ranks."""
    import time
    import urllib.error

    import pipeline.climatology as clim

    monkeypatch.setattr(clim, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(clim, "OPEN_METEO_BUDGET_PER_MIN", 1e9)
    calls = []

    def refuse(req, timeout=30):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    t0 = time.monotonic()
    hist = clim.fetch_era5_seasonal_windows([_cand(1, "heat", 11.0, 18.5)], datetime(2026, 11, 28, 9, tzinfo=timezone.utc))
    assert hist == [None]
    assert time.monotonic() - t0 < 5
    assert len(calls) <= 8  # the first refusals stop everything else


def test_climate_sentence_is_required_for_heat_and_rain_and_its_figures_are_checked():
    from pipeline.news_agent import SYSTEM_PROMPT, check_climate_sentences, slim_candidate
    from pipeline.validator import validate_top10_claims

    assert "CLIMATE SENTENCE" in SYSTEM_PROMPT
    rain = _cand(1, "rain", 15.5, 108.5, climate_shift={"local_seasonal_warming_c_since_1940_1979": 1.2},
                 top10_years_since_2000=4)
    wind = _cand(2, "cyclone", 62.5, -15.5, climate_shift={"local_seasonal_warming_c_since_1940_1979": 0.6})
    brief = slim_candidate(rain)["history"]["climate"]
    assert brief["warming_since_mid_century_c"] == 1.2 and brief["top10_extreme_years_since_2000"] == 4

    def story(lat, lon, last):
        return {"centre": {"lat": lat, "lon": lon}, "cues": [{"spoken": "Heavy rain is forecast."}, {"spoken": last}]}

    plain = "Rivers may rise quickly overnight."
    errs = check_climate_sentences([story(15.5, 108.5, plain), story(62.5, -15.5, plain)], [rain, wind])
    assert len(errs) == 1 and errs[0].startswith("stories[0]")  # rain needs one; a wind storm does not
    ok = "Four of the ten wettest late-November days here have come since 2000."
    assert check_climate_sentences([story(15.5, 108.5, ok)], [rain]) == []
    # No clear local signal (cooling, recent years not over-represented): the sentence is not forced
    cool = _cand(3, "heat", -25.0, 120.0, climate_shift={"local_seasonal_warming_c_since_1940_1979": -0.77},
                 top10_years_since_2000=1)
    assert check_climate_sentences([story(-25.0, 120.0, plain)], [cool]) == []

    assert validate_top10_claims("s", ok, rain) == []
    assert validate_top10_claims("s", "Seven of the ten wettest days came since 2000.", rain)


def test_concurrent_request_429_is_retried_not_treated_as_exhausted(monkeypatch, tmp_path):
    """A 'Too many concurrent requests' 429 means slow down, not stop: seen when the fail-fast rule
    abandoned a whole history download in a test run."""
    import io
    import json as _json
    import urllib.error

    import pipeline.climatology as clim

    monkeypatch.setattr(clim, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(clim, "OPEN_METEO_BUDGET_PER_MIN", 1e9)
    monkeypatch.setattr("time.sleep", lambda s: None)
    seen: set[str] = set()

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def flaky(req, timeout=30):
        from urllib.parse import parse_qs, urlparse

        if req.full_url not in seen:  # first try of every URL: "too many concurrent requests"
            seen.add(req.full_url)
            body = io.BytesIO(b'{"reason":"Too many concurrent requests","error":true}')
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, body)
        q = parse_qs(urlparse(req.full_url).query)
        start = datetime.fromisoformat(q["start_date"][0])
        days = [(start + timedelta(days=i)).date().isoformat() for i in range(14)]
        daily = {"time": days, **{v: [1.0] * 14 for v in clim.ERA5_DAILY_VARS.split(",")}}
        return Resp(_json.dumps([{"daily": daily}]).encode())

    monkeypatch.setattr("urllib.request.urlopen", flaky)
    hist = clim.fetch_era5_seasonal_windows([_cand(1, "heat", 11.0, 18.5)], datetime(2026, 11, 28, 9, tzinfo=timezone.utc))
    assert hist[0] is not None and len(np.unique(hist[0]["years"])) == 86


def test_writer_must_return_one_story_per_chosen_story(monkeypatch):
    import pytest

    from pipeline import news_agent

    weather, cands = _five_cands()
    six = cands + [_cand(7, "heat", -25.0, 135.0)]
    from pipeline.places import attach_location_context

    six = attach_location_context(six, weather)
    stories = news_agent.build_deterministic_bulletin(weather, six[:5], warnings=[], fetch_live_rss=False)["stories"]
    calls = _fake_claude(monkeypatch, [json.dumps({"stories": stories})] * 3)  # always 5 when 6 were asked for
    with pytest.raises(news_agent.WriterValidationError, match="Expected exactly 6 stories"):
        news_agent.generate_headlines_with_claude(weather, six[:6], [], None)
    assert len(calls) == news_agent.MAX_ATTEMPTS


def test_climate_rule_matches_the_brief_and_never_fails_a_run(monkeypatch):
    """Live failure: a mild-air storm story was required to have a climate sentence (the brief said storms
    don't need one), a fix dropped its news links, and the run failed over an optional sentence."""
    from pipeline import news_agent
    from pipeline.places import attach_location_context

    now = datetime(2026, 11, 28, 3, tzinfo=timezone.utc)
    weather = _weather(now)
    warm = {"local_seasonal_warming_c_since_1940_1979": 1.2}
    cands = attach_location_context(
        [
            _cand(1, "heat", 35.5, -97.5, climate_shift=warm),
            _cand(2, "heat", -25.0, 135.0),
            _cand(3, "rain", 15.5, 108.5, climate_shift=warm),
            _cand(4, "rain", 14.0, 121.0),
            _cand(5, "cyclone", 45.0, -63.0, climate_shift=warm, high_vs_typical_c=5.0),  # mild-air storm
        ],
        weather,
    )
    # 1. Storms are not required to carry a climate sentence, even when the air is unusually mild
    storm = {"centre": {"lat": 45.0, "lon": -63.0}, "cues": [{"spoken": "Gusts could reach 110 km/h."}]}
    assert news_agent.check_climate_sentences([storm], [cands[4]]) == []

    # 2. A corrected story that comes back without its news links keeps the old ones
    draft = {"stories": [{"id": "a", "headline": "old", "news_links": [{"url": "https://x.example/news/1"}]}]}
    news_agent._merge_fixed_stories(draft, {"stories": {"0": {"id": "a", "headline": "new"}}})
    assert draft["stories"][0]["headline"] == "new" and draft["stories"][0]["news_links"][0]["url"].endswith("/1")

    # 3. If the writer never adds a requested climate sentence, the run still succeeds (accuracy is all that blocks)
    stories = news_agent.build_deterministic_bulletin(weather, cands, warnings=[], fetch_live_rss=False)["stories"]
    for st in stories:
        st["id"] = "claude-" + st["id"]
        st["cues"][-1]["spoken"] = "Local forecasts will have the latest detail."  # no climate sentence anywhere
    calls = _fake_claude(monkeypatch, [json.dumps({"stories": stories})] * 3)
    bulletin = news_agent.generate_headlines_with_claude(weather, cands, [], None)
    assert len(bulletin["stories"]) == 5 and len(calls) == news_agent.MAX_ATTEMPTS
    assert "climate sentence" in calls[1]["messages"][-1]["content"]  # it was asked for


def test_google_news_lead_typos_repaired_trusted_and_shortfall_never_crashes_run(monkeypatch):
    """Live failure (Run #248): a ~235-char base64 Google News lead URL either suffered a 1-char slip
    or was throttled on the second HTTP check, leaving 2 working links instead of 3 and failing the run."""
    from pipeline import news_agent
    from pipeline.validator import validate_and_clean_bulletin

    gnews_url = (
        "https://news.google.com/rss/articles/"
        "CBMingFBVV95cUxOaVdLOTZzdktLUV9DUVQ3Rm1kNGVzRmkyZHNfaExaVDJZakhQenRaeGVGQ2ZLX0xpZVRHNkNJ"
        "bm4ya1ZBVW54VnFiYkd6dWFTaldMcXNsSk9MOTVBdmhZNUF5WGFoREVPaFBvZXJZQ0ZyblBCa200MU5uTVFMX0hH"
        "UjZaMjVObG9USjBxRk51Y3F3bG9HZm0wb19IRWNvQQ?oc=5"
    )
    gnews_typo = gnews_url.replace("aVdLOTZz", "aVdMOTZz")
    cbc_url = "https://www.cbc.ca/news/canada/nova-scotia/storm-warning-atlantic-coast-1.7394821"
    cbc_typo = "https://www.cbc.ca/news/canada/nova-scotia/storm-warning-atlantic-coast-1.7394829"
    cbc_title = "Storm warning issued along Nova Scotia Atlantic coast"

    # 1. _repair_lead_urls snaps a 1-char base64 typo and a title-matched lead path back to exact lead URLs
    payload = {
        "stories_to_write": [
            {
                "news_leads": [
                    {"source": "Google News", "title": "Heavy rain and flooding alert", "url": gnews_url},
                    {"source": "CBC", "title": cbc_title, "url": cbc_url},
                ]
            }
        ]
    }
    draft = {
        "stories": [
            {
                "news_links": [
                    {"source": "Google News", "title": "Flooding alert", "url": gnews_typo},
                    {"source": "CBC", "title": cbc_title, "url": cbc_typo},
                ],
                "news_facts": [
                    {"claim": "Officials issued a storm warning.", "source_url": gnews_typo},
                    {"claim": "Coastal roads face flooding.", "source_url": cbc_typo},
                ],
            }
        ]
    }
    news_agent._repair_lead_urls(draft, payload)
    news_agent._restrict_news_to_leads(draft, {gnews_url, cbc_url})
    assert [lk["url"] for lk in draft["stories"][0]["news_links"]] == [gnews_url, cbc_url]
    assert [nf["source_url"] for nf in draft["stories"][0]["news_facts"]] == [gnews_url, cbc_url]

    # 2. Pre-verified trusted_urls are kept without re-hammering HTTP, while untrusted dead URLs are still dropped
    weather, cands = _five_cands()
    cands = cands[:5]
    det = news_agent.build_deterministic_bulletin(weather, cands, warnings=[], fetch_live_rss=False)
    for i, st in enumerate(det["stories"]):
        st["id"] = f"claude-{i}"
    dead_untrusted = "https://example.org/news/2026/12/06/dead-article-404"
    det["stories"][0]["news_links"] = [
        {"source": "Google News", "title": "Pre-checked lead", "url": gnews_url},
        {"source": "Example", "title": "Dead link", "url": dead_untrusted},
    ]
    checked: list[str] = []

    def fail_all_http(u, timeout=8):
        checked.append(u)
        return False

    monkeypatch.setattr("pipeline.validator.check_url_resolves", fail_all_http)
    cleaned, errs = validate_and_clean_bulletin(
        det, candidates=cands, verify_urls=True, require_links=False, trusted_urls={gnews_url}
    )
    assert errs == []
    assert gnews_url not in checked and dead_untrusted in checked
    assert [lk["url"] for lk in cleaned["stories"][0]["news_links"]] == [gnews_url]

    # 3. Missing a 3rd news link triggers a retry, but never fails the whole bulletin on the final attempt
    three_leads = [
        {"source": "BBC", "title": "First verified report on weather system", "url": "https://www.bbc.com/news/articles/c1111111111a"},
        {"source": "CBC", "title": cbc_title, "url": cbc_url},
        {"source": "Google News", "title": "Third verified report via Google News", "url": gnews_url},
    ]
    stories = news_agent.build_deterministic_bulletin(weather, cands, warnings=[], fetch_live_rss=False)["stories"]
    for i, st in enumerate(stories):
        st["id"] = f"claude-{i}"
        st["news_links"] = three_leads[:2]  # only 2 of the 3 leads cited across all attempts
    calls = _fake_claude(monkeypatch, [json.dumps({"stories": stories})] * 3)
    monkeypatch.setattr(news_agent, "_safe_news", lambda c: three_leads)
    monkeypatch.setattr("pipeline.validator.check_url_resolves", fail_all_http)  # trusted_urls keeps the 2 leads alive
    bulletin = news_agent.generate_headlines_with_claude(weather, cands, [], None)
    assert len(bulletin["stories"]) == 5 and len(calls) == news_agent.MAX_ATTEMPTS
    assert "cite at least 3 news articles" in calls[1]["messages"][-1]["content"]
    assert len(bulletin["stories"][0]["news_links"]) == 2


def test_story_history_rotates_stale_anomalies_keeps_intensifying_events_and_attaches_arcs(tmp_path):
    """Rolling 7-day story memory: unchanging anomalies fatigue out after 2 runs so fresh
    regions rotate in, while escalating events stay in the bulletin with a compact story_arc."""
    from pipeline.news_agent import SYSTEM_PROMPT, slim_candidate
    from pipeline.news_leads import choose_stories
    from pipeline.story_history import (
        attach_story_arcs,
        load_story_history,
        save_story_history,
        update_story_history,
    )

    assert "STORY ARCS & CONTINUITY" in SYSTEM_PROMPT

    day1 = datetime(2026, 12, 10, 6, tzinfo=timezone.utc)
    day2 = datetime(2026, 12, 11, 6, tzinfo=timezone.utc)
    day3 = datetime(2026, 12, 12, 0, tzinfo=timezone.utc)

    def _mk(i, kind, lat, lon, country, val_key, val, urls):
        c = _cand(i, kind, lat, lon)
        c[val_key] = val
        c["location"] = {"country": country, "headline_prefix": country, "offshore_km": 0}
        c["news_leads"] = [{"source": "News", "title": f"{country} weather report {j}", "url": u} for j, u in enumerate(urls)]
        return c

    stale_urls = [f"https://example.org/news/2026/12/10/siberia-{i}" for i in range(3)]
    storm_urls = [f"https://example.org/news/2026/12/10/vietnam-{i}" for i in range(3)]
    fresh_urls = [f"https://example.org/news/2026/12/12/chile-{i}" for i in range(3)]

    # Simulate two consecutive bulletins covering a stationary Siberia cold anomaly and Vietnam rain
    b1 = {
        "generated_utc": "2026-12-10T06:00:00Z",
        "stories": [
            {
                "id": "siberia-cold",
                "hazard": "cold",
                "country": "Russia",
                "region": "Siberia",
                "headline": "Russia: bitter cold holds across central Siberia",
                "centre": {"lat": 61.0, "lon": 95.0},
                "cues": [{"spoken": "Russia: bitter cold keeps temperatures near minus 38 degrees across central Siberia."}],
                "news_links": [{"url": u} for u in stale_urls],
            },
            {
                "id": "vietnam-rain",
                "hazard": "rain",
                "country": "Vietnam",
                "region": "Central Vietnam",
                "headline": "Vietnam: heavy downpours swell rivers on central coast",
                "centre": {"lat": 15.5, "lon": 108.5},
                "cues": [{"spoken": "Vietnam: heavy rain brings flooding along the central coast around Quang Ngai."}],
                "news_links": [{"url": u} for u in storm_urls],
            },
        ],
    }
    cands_day1 = [
        _mk(1, "cold", 61.0, 95.0, "Russia", "t2m_min_24h_c", -38.0, stale_urls),
        _mk(2, "rain", 15.5, 108.5, "Vietnam", "rain_24h_mm", 90.0, storm_urls),
    ]
    hist = update_story_history(None, b1, candidates=cands_day1, now_utc=day1)
    hist = update_story_history(hist, dict(b1, generated_utc="2026-12-11T06:00:00Z"), candidates=cands_day1, now_utc=day2)
    hist_path = tmp_path / "story_history.json"
    save_story_history(hist_path, hist)
    loaded = load_story_history(hist_path)
    assert len(loaded["events"]) == 2 and loaded["events"][0]["consecutive_runs"] == 2

    # On Day 3: Russia is unchanged with the same old articles (should fatigue out),
    # Vietnam rainfall jumped from 90 mm to 165 mm (intensifying -> zero fatigue, stays #1),
    # and Chile is a brand-new heat story (should rotate in ahead of unchanging Russia).
    cands_day3 = [
        _mk(1, "cold", 61.2, 95.3, "Russia", "t2m_min_24h_c", -37.5, stale_urls),
        _mk(2, "rain", 15.4, 108.6, "Vietnam", "rain_24h_mm", 165.0, storm_urls),
        _mk(3, "heat", -33.4, -70.6, "Chile", "t2m_max_24h_c", 38.0, fresh_urls),
    ]
    attach_story_arcs(cands_day3, loaded, now_utc=day3)
    assert cands_day3[0]["_arc_fatigue"] >= 2.5 and cands_day3[0]["story_arc"]["trajectory"] == "continuing"
    assert cands_day3[1]["_arc_fatigue"] == 0.0 and cands_day3[1]["story_arc"]["trajectory"] == "intensifying"
    assert "story_arc" not in cands_day3[2] and cands_day3[2]["_arc_fatigue"] == 0.0

    picked = choose_stories(cands_day3, n=2)
    picked_countries = [c["location"]["country"] for c in picked]
    assert picked_countries == ["Vietnam", "Chile"]

    # Slim candidate forwards the compact story_arc only when matched (low token overhead)
    vietnam_slim = slim_candidate(picked[0])
    chile_slim = slim_candidate(picked[1])
    assert vietnam_slim["story_arc"]["status"] == "day_2_intensifying"
    assert vietnam_slim["story_arc"]["bulletins_covered"] == 2
    assert "Quang Ngai" in vietnam_slim["story_arc"]["previous_summary"]
    assert "story_arc" not in chile_slim


def test_feeds_podcast_and_multi_step_forecast_packaging(tmp_path):
    """Verify RSS feed, 3-minute stitched podcast archive, and multi-day forecast outlook WebP packing."""
    import xml.etree.ElementTree as ET

    from pipeline.feeds import build_daily_podcast, build_headlines_rss, build_story_share_pages
    from pipeline.pack_globe import package_globe_layers

    site = tmp_path / "site"
    audio_dir = site / "data" / "audio"
    audio_dir.mkdir(parents=True)
    # Create two synthetic MP3 payloads (> 2 KB each, with ID3 header on first)
    mp3_1 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + (b"\xff\xf3\x64\xc4" + b"\x00" * 140) * 30
    mp3_2 = (b"\xff\xf3\x64\xc4" + b"\x00" * 140) * 35
    (audio_dir / "story-1.mp3").write_bytes(mp3_1)
    (audio_dir / "story-2.mp3").write_bytes(mp3_2)

    bulletin = {
        "generated_utc": "2026-12-13T07:30:00Z",
        "stories": [
            {
                "id": "vietnam-floods",
                "headline": "Vietnam: heavy rain brings flooding along central coast",
                "voice_script": "Vietnam: heavy rain is forecast with climate warming adding moisture.",
                "stats": {"headline_metric": "220 mm", "era5_rank": "Top 3 since 1940"},
                "audio_url": "data/audio/story-1.mp3",
                "duration_sec": 42.0,
            },
            {
                "id": "chile-heat",
                "headline": "Chile: unusually high afternoon temperatures build inland",
                "voice_script": "Chile: unusually warm air persists across central valleys.",
                "stats": {"headline_metric": "38 °C", "era5_rank": ""},
                "audio_url": "data/audio/story-2.mp3",
                "duration_sec": 38.0,
            },
        ],
    }

    rss_path = build_headlines_rss(bulletin, site_dir=site)
    rss_root = ET.fromstring(rss_path.read_text())
    items = rss_root.findall("./channel/item")
    assert len(items) == 2
    assert "https://headlines.aimsir.org/s/vietnam-floods/" == items[0].findtext("link")
    assert "Top 3 since 1940" in (items[0].findtext("description") or "")

    share_pages = build_story_share_pages(bulletin, site_dir=site)
    assert len(share_pages) == 2
    vn_stub = (site / "s" / "vietnam-floods" / "index.html").read_text()
    assert 'property="og:title" content="Vietnam: heavy rain brings flooding along central coast"' in vn_stub
    assert "Top 3 since 1940" in vn_stub and "../../?story=vietnam-floods" in vn_stub

    pod_feed = build_daily_podcast(bulletin, site_dir=site, synthesise_intro=False, max_episodes=7)
    assert pod_feed is not None and pod_feed.exists()
    assert (site / "podcast" / "latest.mp3").exists()
    assert (site / "podcast" / "episode-2026-12-13.mp3").exists()
    pod_root = ET.fromstring(pod_feed.read_text())
    enclosure = pod_root.find("./channel/item/enclosure")
    assert enclosure is not None and enclosure.attrib["type"] == "audio/mpeg"
    assert enclosure.attrib["url"].endswith("/podcast/episode-2026-12-13.mp3")

    # Multi-step forecast outlook packaging (+24h step)
    now = datetime(2026, 12, 13, 6, tzinfo=timezone.utc)
    weather = _weather(now)
    anom = np.zeros((721, 1440), dtype=np.float32)
    climo = np.full((721, 1440), 10.0, dtype=np.float32)
    outlook = [
        {
            "key": "f24",
            "label": "+24h",
            "offset_hours": 24,
            "step_hours": 30,
            "valid_time": now + timedelta(hours=30),
            "t2m_c": np.full((721, 1440), 14.0, dtype=np.float32),
            "u10": np.full((721, 1440), 5.0, dtype=np.float32),
            "v10": np.full((721, 1440), -3.0, dtype=np.float32),
            "rain_24h_mm": np.full((721, 1440), 12.0, dtype=np.float32),
            "mslp_hpa": np.full((721, 1440), 1008.0, dtype=np.float32),
        }
    ]
    out_data = tmp_path / "data_out"
    manifest = package_globe_layers(weather, anom, "test-climo", out_data, outlook_steps=outlook, climo_mean_c=climo)
    assert [s["key"] for s in manifest["forecast_steps"]] == ["now", "f24"]
    assert (out_data / "layers" / "f24" / "temperature.webp").exists()
    assert (out_data / "layers" / "f24" / "pressure.json").exists()



