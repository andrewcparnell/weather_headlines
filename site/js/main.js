import { WeatherGlobe, sampleLayerColourAtValue } from './globe.js?v=87cf42dc';
import { BroadcastTour } from './tour.js?v=87cf42dc';
import {
  buildDailyChallenge,
  formatChallengeShareText,
  loadChallengeState,
  recordChallengeAnswer,
} from './challenge.js?v=87cf42dc';

const $ = id => document.getElementById(id);

export const AUTO_CYCLE_LAYERS = ['temperature', 'anomaly', 'wind', 'rain', 'pressure'];
export const AUTO_LAYER_CYCLE_MS = 20_000;

/**
 * Resolve passive TV / kiosk display mode from URL or hostname:
 * - Mode 1 (`?tv=1` or `headlines2.aimsir.org`): 20s per weather variable on rotating globe -> Stories 1..N -> back to globe -> repeat.
 * - Mode 2 (`?tv=2` or `?tv=stories`): Stories 1..N -> back to Story 1 -> repeat continuously.
 * - `null`: standard interactive web app.
 */
export function resolveTvMode(locationObj = window.location) {
  const params = new URLSearchParams(locationObj.search || '');
  const raw = (params.get('tv') || params.get('mode') || '').trim().toLowerCase();
  if (raw === '0' || raw === 'false' || raw === 'off') return null;
  if (raw === '2' || raw === 'stories' || raw === 'headlines') return 2;
  if (raw === '1' || raw === 'true' || raw === 'full' || raw === 'cycle' || raw === 'tv') return 1;
  const host = (locationObj.hostname || '').toLowerCase();
  if (host === 'headlines2.aimsir.org') return 1;
  if (host === 'headlines3.aimsir.org') return 2;
  return null;
}

export function resolveCycleDwellMs(locationObj = window.location) {
  const params = new URLSearchParams(locationObj.search || '');
  const dwellSec = Number(params.get('dwell'));
  if (Number.isFinite(dwellSec) && dwellSec >= 2 && dwellSec <= 120) {
    return Math.round(dwellSec * 1000);
  }
  return AUTO_LAYER_CYCLE_MS;
}

export function resolveLowPowerMode(tvMode = ACTIVE_TV_MODE, locationObj = window.location) {
  const params = new URLSearchParams(locationObj.search || '');
  const perf = (params.get('perf') || '').trim().toLowerCase();
  if (perf === 'high' || perf === 'full' || perf === '0') return false;
  if (perf === 'low' || perf === 'tv' || perf === 'lite' || perf === '1') return true;
  return Boolean(tvMode);
}

/** Resolve `?story=<slug-or-1-based-number>` deep link to a 0-based story index, or null. */
export function resolveInitialStoryIndex(stories, locationObj = window.location) {
  if (!Array.isArray(stories) || !stories.length) return null;
  const params = new URLSearchParams(locationObj.search || '');
  const raw = (params.get('story') || '').trim().toLowerCase();
  if (!raw) return null;
  if (/^\d+$/.test(raw)) {
    const idx = Number(raw) - 1;
    return idx >= 0 && idx < stories.length ? idx : null;
  }
  const exact = stories.findIndex(s => String(s?.id || '').toLowerCase() === raw);
  if (exact !== -1) return exact;
  const partial = stories.findIndex(
    s =>
      String(s?.id || '').toLowerCase().includes(raw) ||
      String(s?.country || '').toLowerCase() === raw
  );
  return partial !== -1 ? partial : null;
}

const ACTIVE_TV_MODE = resolveTvMode();
if (ACTIVE_TV_MODE) {
  window.goatcounter = Object.assign(window.goatcounter || {}, { no_onload: true });
}

/** Count an action in GoatCounter (anonymous, no cookies). Skipped in passive TV kiosk mode. */
function track(name, title = '') {
  if (ACTIVE_TV_MODE) return;
  try {
    window.goatcounter?.count?.({ path: name, title: title || name, event: true });
  } catch {
    // analytics must never break the app
  }
}

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function copyTextWithFeedback(text, btnEl, labelWhenDone = 'Copied!') {
  const prev = btnEl ? btnEl.textContent : '';
  const flash = () => {
    if (!btnEl) return;
    btnEl.textContent = labelWhenDone;
    clearTimeout(btnEl._copyTimer);
    btnEl._copyTimer = setTimeout(() => {
      btnEl.textContent = prev;
    }, 1800);
  };
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(flash).catch(flash);
  } else {
    flash();
  }
}

let manifestData = null;
let reportCreatedIso = null;
let activeForecastStepLabel = '';

function buildStoryShareUrl(slug) {
  const safeSlug = encodeURIComponent(String(slug || '1'));
  return new URL(`s/${safeSlug}/`, `${window.location.origin}/`).toString();
}

function formatStepValidLabel(stepSpec) {
  if (!stepSpec || stepSpec.key === 'now') return '';
  const iso = stepSpec.valid_time_utc || '';
  const dt = iso ? new Date(iso) : null;
  if (dt && !Number.isNaN(dt.getTime())) {
    const dayTime = dt.toLocaleString('en-GB', {
      weekday: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZone: 'UTC',
    });
    return `${dayTime} UTC (${stepSpec.label})`;
  }
  return stepSpec.label || '';
}

function formatUtcTimeShort(dt) {
  return (
    dt.toLocaleString('en-GB', {
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZone: 'UTC',
    }) + ' UTC'
  );
}

function formatUtcStamp(dt) {
  return (
    dt.toLocaleString('en-GB', {
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZone: 'UTC',
    }) + ' UTC'
  );
}

function nextScheduledReportUtc(createdDt) {
  const afterMs = createdDt.getTime() + 20 * 60_000;
  const base = new Date(afterMs);
  const y = base.getUTCFullYear();
  const m = base.getUTCMonth();
  const d = base.getUTCDate();

  for (const dayOffset of [0, 1, 2]) {
    for (const hr of [1, 7, 13, 19]) {
      const slotMs = Date.UTC(y, m, d + dayOffset, hr, 30, 0);
      if (slotMs > afterMs) {
        return new Date(slotMs);
      }
    }
  }
  return new Date(afterMs + 6 * 3600_000);
}

function isNearScheduledReportWindow(nowMs = Date.now()) {
  const dt = new Date(nowMs);
  const minsOfDay = dt.getUTCHours() * 60 + dt.getUTCMinutes();
  // Scheduled cron runs at 01:25, 07:25, 13:25, 19:25 UTC -> live around :30 UTC
  for (const hr of [1, 7, 13, 19]) {
    const targetMins = hr * 60 + 30;
    if (Math.abs(minsOfDay - targetMins) <= 22) {
      return true;
    }
  }
  return false;
}

function formatUtcFull(dt) {
  return (
    dt.toLocaleString('en-GB', {
      weekday: 'short',
      day: 'numeric',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZone: 'UTC',
    }) + ' UTC'
  );
}

function updateReportScheduleUi(isoString) {
  if (isoString) {
    reportCreatedIso = isoString;
  }
  if (!reportCreatedIso) return;
  const createdDt = new Date(reportCreatedIso);
  if (Number.isNaN(createdDt.getTime())) return;

  const createdShort = formatUtcTimeShort(createdDt);
  const createdFull = formatUtcFull(createdDt);
  const nextDt = nextScheduledReportUtc(createdDt);
  const nextFull = formatUtcFull(nextDt);
  const diffMs = nextDt.getTime() - Date.now();
  let nextText;
  let nextTooltipText;
  if (diffMs <= 0) {
    nextText = 'Updating shortly';
    nextTooltipText = `${nextFull} (updating shortly)`;
  } else {
    const minsLeft = Math.max(1, Math.round(diffMs / 60_000));
    const hrs = Math.floor(minsLeft / 60);
    const mins = minsLeft % 60;
    const rel = hrs > 0 ? `${hrs}h ${String(mins).padStart(2, '0')}m` : `${mins}m`;
    nextText = `Next in ${rel}`;
    nextTooltipText = `${nextFull} (in ${rel})`;
  }
  $('liveTimestamp').textContent = `${createdShort} · ${nextText}`;
  if ($('liveTooltipUpdated')) {
    $('liveTooltipUpdated').textContent = createdFull;
  }
  if ($('liveTooltipNext')) {
    $('liveTooltipNext').textContent = nextTooltipText;
  }
  if ($('liveBadge')) {
    $('liveBadge').title = `Last updated: ${createdFull}\nNext update: ${nextTooltipText}`;
  }
  if ($('drawerEditionMeta')) {
    $('drawerEditionMeta').textContent = formatUtcStamp(createdDt);
  }
}

function formatTemp(c, isDiff = false) {
  if (c == null || Number.isNaN(c)) return '--';
  const sign = isDiff && c > 0 ? '+' : '';
  const rounded = Number.isInteger(c) ? String(c) : c.toFixed(1);
  return `${sign}${rounded} °C`;
}

function formatWind(ms) {
  if (ms == null || Number.isNaN(ms)) return '--';
  return `${Math.round(ms * 3.6)} km/h`;
}

export function buildLegendGradientCss(spec) {
  const sampleCount = 16;
  const parts = [];
  for (let i = 0; i <= sampleCount; i++) {
    const p = i / sampleCount;
    const norm = spec.scale === 'sqrt' ? p * p : p;
    const val = spec.lo + norm * (spec.hi - spec.lo);
    const [r, g, b] = sampleLayerColourAtValue(spec, val);
    parts.push(`rgb(${r}, ${g}, ${b}) ${(p * 100).toFixed(1)}%`);
  }
  return `linear-gradient(90deg, ${parts.join(', ')})`;
}

function updateLegend(layerId) {
  if (!manifestData) return;
  const spec = manifestData.layers.find(l => l.id === layerId);
  if (!spec) return;

  $('legendGradient').style.background = buildLegendGradientCss(spec);

  const midNorm = spec.scale === 'sqrt' ? 0.25 : 0.5;
  const midVal = spec.lo + midNorm * (spec.hi - spec.lo);
  const stepSuffix = activeForecastStepLabel ? ` · ${activeForecastStepLabel}` : '';

  if (layerId === 'temperature') {
    $('legendTitle').textContent = `2 m Temperature${stepSuffix}`;
    $('legendMin').textContent = formatTemp(spec.lo);
    $('legendMid').textContent = formatTemp(midVal, true);
    $('legendMax').textContent = formatTemp(spec.hi);
  } else if (layerId === 'anomaly') {
    $('legendTitle').textContent = `Temp Anomaly${stepSuffix}`;
    $('legendMin').textContent = formatTemp(spec.lo, true);
    $('legendMid').textContent = '0 °C';
    $('legendMax').textContent = formatTemp(spec.hi, true);
  } else if (layerId === 'wind') {
    $('legendTitle').textContent = `10 m Wind Speed${stepSuffix}`;
    $('legendMin').textContent = '0 km/h';
    $('legendMid').textContent = formatWind(midVal);
    $('legendMax').textContent = formatWind(spec.hi);
  } else if (layerId === 'rain') {
    $('legendTitle').textContent = `24 h Rainfall${stepSuffix}`;
    $('legendMin').textContent = '0 mm';
    $('legendMid').textContent = `${Math.round(midVal)} mm`;
    $('legendMax').textContent = `${Math.round(spec.hi)} mm`;
  } else {
    $('legendTitle').textContent = `Pressure (hPa)${stepSuffix}`;
    $('legendMin').textContent = `${Math.round(spec.lo)}`;
    $('legendMid').textContent = `${Math.round(midVal)}`;
    $('legendMax').textContent = `${Math.round(spec.hi)} hPa`;
  }
}

function setActiveLayerButtons(layerId) {
  document.querySelectorAll('.layer-btn').forEach(btn => {
    const active = btn.dataset.layer === layerId;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-checked', String(active));
  });
  updateLegend(layerId);
}

function showSpotReadout(globe, { name, sub, lat, lon }) {
  const vals = globe.sampleAllAt(lat, lon);
  if (!vals) return;

  $('spotSub').textContent =
    sub || `${Math.abs(lat).toFixed(1)}°${lat >= 0 ? 'N' : 'S'}, ${Math.abs(lon).toFixed(1)}°${lon >= 0 ? 'E' : 'W'}`;
  $('spotTitle').textContent = name;
  $('spotTemp').textContent = formatTemp(vals.temperature);
  $('spotAnom').textContent = formatTemp(vals.anomaly, true);
  $('spotWind').textContent = formatWind(vals.windSpeed);
  $('spotRain').textContent = vals.rain != null ? `${vals.rain.toFixed(1)} mm` : '--';
  $('spotPressure').textContent = vals.pressure != null ? `${Math.round(vals.pressure)} hPa` : '--';
  $('spotCard').hidden = false;
}

async function init() {
  const tvMode = ACTIVE_TV_MODE;
  const lowPower = resolveLowPowerMode(tvMode);
  const cycleDwellMs = resolveCycleDwellMs();
  let tour = null;
  let tvMode2Started = false;
  let deepLinkConsumed = false;
  let tvMode1LayersShown = 1;
  let wakeLockSentinel = null;
  let currentBulletin = null;
  let currentChallenge = null;

  const requestTvWakeLock = async () => {
    if (!tvMode || !navigator.wakeLock?.request || document.hidden) return;
    try {
      wakeLockSentinel = await navigator.wakeLock.request('screen');
    } catch {
      // Wake lock is best-effort on TV browsers
    }
  };

  if (lowPower) {
    document.body.classList.add('perf-tv');
  }
  if (tvMode) {
    document.body.classList.add('tv-mode', `tv-mode-${tvMode}`);
    $('playLauncher').hidden = true;
    void requestTvWakeLock();
  }

  const layerRail = $('layerRail');
  const mobileLayersToggle = $('mobileLayersToggle');
  const menuBtn = $('menuBtn');
  const menuDrawer = $('menuDrawer');
  const menuBackdrop = $('menuBackdrop');
  const menuClose = $('menuClose');
  const menuBadgeDot = $('menuBadgeDot');
  const challengeCard = $('challengeCard');

  const closeMobileLayersMenu = () => {
    layerRail.classList.remove('layers-open');
    mobileLayersToggle.setAttribute('aria-expanded', 'false');
  };

  const setMenuOpen = open => {
    if (tvMode) return;
    menuDrawer.hidden = !open;
    menuBackdrop.hidden = !open;
    menuBtn.setAttribute('aria-expanded', String(open));
    if (open) {
      closeMobileLayersMenu();
      $('spotCard').hidden = true;
      challengeCard.hidden = true;
      track('open-menu');
      menuClose.focus();
    }
  };

  menuBtn.addEventListener('click', () => setMenuOpen(menuDrawer.hidden));
  menuClose.addEventListener('click', () => {
    setMenuOpen(false);
    menuBtn.focus();
  });
  menuBackdrop.addEventListener('click', () => setMenuOpen(false));

  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (!menuDrawer.hidden) {
        setMenuOpen(false);
        menuBtn.focus();
      } else if (!challengeCard.hidden) {
        challengeCard.hidden = true;
      }
    }
  });

  const podcastPlayBtn = $('podcastPlayBtn');
  const podcastAudio = $('podcastAudio');
  const syncPodcastBtn = () => {
    if (!podcastPlayBtn || !podcastAudio) return;
    podcastPlayBtn.textContent = !podcastAudio.hidden && !podcastAudio.paused ? 'Pause' : 'Play Here';
  };
  podcastPlayBtn?.addEventListener('click', () => {
    if (!podcastAudio) return;
    if (podcastAudio.hidden) {
      podcastAudio.hidden = false;
      podcastAudio.play().catch(() => {});
      track('podcast-play-inline');
    } else if (podcastAudio.paused) {
      podcastAudio.play().catch(() => {});
    } else {
      podcastAudio.pause();
    }
    syncPodcastBtn();
  });
  podcastAudio?.addEventListener('play', syncPodcastBtn);
  podcastAudio?.addEventListener('pause', syncPodcastBtn);
  podcastAudio?.addEventListener('ended', syncPodcastBtn);

  document.querySelectorAll('[data-copy-url]').forEach(btn => {
    btn.addEventListener('click', () => {
      const targetUrl = btn.getAttribute('data-copy-url') || '';
      if (targetUrl) {
        track('copy-feed-or-tv-url', targetUrl);
        copyTextWithFeedback(targetUrl, btn);
      }
    });
  });

  mobileLayersToggle.addEventListener('click', e => {
    e.stopPropagation();
    const isOpen = layerRail.classList.toggle('layers-open');
    mobileLayersToggle.setAttribute('aria-expanded', String(isOpen));
  });

  document.addEventListener('click', e => {
    if (!layerRail.contains(e.target)) {
      closeMobileLayersMenu();
    }
  });

  const globe = new WeatherGlobe($('globeStage'), $('globeOverlay'), {
    lowPower,
    onSpotClick: (lat, lon) => {
      const ns = lat >= 0 ? 'N' : 'S';
      const ew = lon >= 0 ? 'E' : 'W';
      challengeCard.hidden = true;
      globe.clearSearchMarker();
      showSpotReadout(globe, {
        name: `${Math.abs(lat).toFixed(1)}°${ns}, ${Math.abs(lon).toFixed(1)}°${ew}`,
        sub: activeForecastStepLabel ? `Forecast Point · ${activeForecastStepLabel}` : 'Forecast Point Readout',
        lat,
        lon,
      });
    },
    onPinClick: storyIdx => {
      $('spotCard').hidden = true;
      challengeCard.hidden = true;
      closeMobileLayersMenu();
      setMenuOpen(false);
      void resetToCurrentStep();
      tour?.start(storyIdx);
    },
  });

  const forecastStepsBar = $('forecastStepsBar');
  let activeForecastStepKey = 'now';
  let forecastLoopTimer = null;

  const stopForecastLoop = () => {
    if (forecastLoopTimer) {
      clearInterval(forecastLoopTimer);
      forecastLoopTimer = null;
    }
    const playBtn = forecastStepsBar.querySelector('.forecast-play-btn');
    if (playBtn) {
      playBtn.classList.remove('active');
      playBtn.setAttribute('aria-pressed', 'false');
      playBtn.setAttribute('aria-label', 'Animate forecast steps');
      playBtn.innerHTML =
        '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M4.5 3.2l8 4.8-8 4.8V3.2z" fill="currentColor"/></svg>';
    }
  };

  const resetToCurrentStep = async () => {
    stopForecastLoop();
    if (activeForecastStepKey !== 'now' && typeof globe.setForecastStep === 'function') {
      activeForecastStepKey = 'now';
      activeForecastStepLabel = '';
      await globe.setForecastStep('now');
      updateForecastStepButtons();
      updateLegend(globe.currentLayer);
    }
  };

  const updateForecastStepButtons = () => {
    forecastStepsBar.querySelectorAll('.forecast-step-btn').forEach(btn => {
      const active = btn.dataset.step === activeForecastStepKey;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-checked', String(active));
    });
  };

  const renderForecastSteps = manifest => {
    stopForecastLoop();
    const steps = Array.isArray(manifest?.forecast_steps) ? manifest.forecast_steps : [];
    if (steps.length < 2 || tvMode) {
      forecastStepsBar.hidden = true;
      forecastStepsBar.innerHTML = '';
      activeForecastStepKey = 'now';
      activeForecastStepLabel = '';
      return;
    }
    const btnsHtml = steps
      .map(
        st =>
          `<button class="forecast-step-btn${st.key === activeForecastStepKey ? ' active' : ''}" ` +
          `type="button" role="radio" aria-checked="${st.key === activeForecastStepKey}" ` +
          `data-step="${escapeHtml(st.key)}">${escapeHtml(st.label)}</button>`
      )
      .join('');
    const playHtml =
      `<button class="forecast-play-btn" type="button" aria-pressed="false" aria-label="Animate forecast steps" title="Animate forecast steps">` +
      `<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M4.5 3.2l8 4.8-8 4.8V3.2z" fill="currentColor"/></svg>` +
      `</button>`;
    forecastStepsBar.innerHTML = btnsHtml + playHtml;
    forecastStepsBar.hidden = false;

    const activateStep = async stepSpec => {
      if (!stepSpec || stepSpec.key === activeForecastStepKey) return;
      manualLayerSelected = true;
      activeForecastStepKey = stepSpec.key;
      activeForecastStepLabel = formatStepValidLabel(stepSpec);
      updateForecastStepButtons();
      updateLegend(globe.currentLayer);
      if (typeof globe.setForecastStep === 'function') {
        await globe.setForecastStep(stepSpec.key);
      }
    };

    forecastStepsBar.querySelectorAll('.forecast-step-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        stopForecastLoop();
        const key = btn.dataset.step || 'now';
        const stepSpec = steps.find(s => s.key === key);
        track('forecast-step', key);
        await activateStep(stepSpec);
      });
    });

    const playBtn = forecastStepsBar.querySelector('.forecast-play-btn');
    playBtn?.addEventListener('click', () => {
      if (forecastLoopTimer) {
        stopForecastLoop();
        return;
      }
      manualLayerSelected = true;
      playBtn.classList.add('active');
      playBtn.setAttribute('aria-pressed', 'true');
      playBtn.setAttribute('aria-label', 'Pause forecast animation');
      playBtn.innerHTML =
        '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><rect x="4" y="3" width="3" height="10" rx="0.6" fill="currentColor"/><rect x="9" y="3" width="3" height="10" rx="0.6" fill="currentColor"/></svg>';
      track('forecast-step-loop');
      const advance = async () => {
        if (document.hidden || tour?.active) {
          stopForecastLoop();
          return;
        }
        const curIdx = Math.max(0, steps.findIndex(s => s.key === activeForecastStepKey));
        const nextSpec = steps[(curIdx + 1) % steps.length];
        await activateStep(nextSpec);
      };
      void advance();
      forecastLoopTimer = setInterval(() => {
        void advance();
      }, 2600);
    });
  };

  const syncChallengeUiMeta = () => {
    if (!currentChallenge || tvMode) {
      menuBadgeDot.hidden = true;
      return;
    }
    const state = loadChallengeState();
    const playedToday = state.lastPlayedDay === currentChallenge.dayKey;
    menuBadgeDot.hidden = playedToday;
    menuBtn.title = playedToday
      ? 'Open headlines, climate challenge, and feeds'
      : 'New daily weather & climate challenge - click to open';
    if (state.streak >= 1) {
      $('drawerStreak').textContent = `${state.streak}-day streak`;
      $('drawerStreak').hidden = false;
    } else {
      $('drawerStreak').hidden = true;
    }
    $('challengeTeaserText').textContent = playedToday
      ? state.lastCorrect
        ? `Solved today's challenge (${currentChallenge.promptTag.toLowerCase()}). Come back tomorrow for a new one.`
        : `Completed today's challenge (${currentChallenge.promptTag.toLowerCase()}). Come back tomorrow for a new one.`
      : 'Test your eye on today\'s global weather extremes and climate context in 30 seconds.';
    $('openChallengeBtn').textContent = playedToday ? 'View Today\'s Result' : 'Play Today\'s Challenge';
  };

  const renderChallengeResult = (state, chosenIdx) => {
    if (!currentChallenge) return;
    const opts = $('challengeOptions').querySelectorAll('.challenge-option');
    opts.forEach((btn, i) => {
      btn.disabled = true;
      const opt = currentChallenge.options[i];
      if (opt.isCorrect) {
        btn.classList.add('is-correct');
      } else if (i === chosenIdx) {
        btn.classList.add('is-wrong');
      }
      if (opt.metric) {
        const sub = btn.querySelector('.challenge-option-sub');
        if (sub) sub.textContent = opt.metric;
      }
    });

    const streakNote = state.streak > 1 ? ` · ${state.streak}-day streak` : '';
    $('challengeVerdict').textContent = state.lastCorrect
      ? `Spot on!${streakNote}`
      : `Good guess, here is today's standout extreme${streakNote}`;
    $('challengeExplanation').textContent = currentChallenge.explanation;
    if (currentChallenge.climateNote) {
      $('challengeClimateNote').textContent = `Climate context: ${currentChallenge.climateNote}`;
      $('challengeClimateNote').hidden = false;
    } else {
      $('challengeClimateNote').hidden = true;
    }
    $('challengeResult').hidden = false;

    const st = currentChallenge.answerStory;
    if (st?.centre) {
      globe.setLayer(currentChallenge.layer || st.primary_layer || 'anomaly');
      setActiveLayerButtons(currentChallenge.layer || st.primary_layer || 'anomaly');
      globe.setSearchMarker(st.centre.lat, st.centre.lon, st.country || st.region || '');
      globe.flyTo(st.centre.lat, st.centre.lon, 1.72, 1400);
    }
  };

  const openDailyChallenge = () => {
    if (!currentChallenge) return;
    setMenuOpen(false);
    $('spotCard').hidden = true;
    $('challengeDateLabel').textContent = currentChallenge.dateLabel;
    $('challengeQuestion').textContent = currentChallenge.question;
    $('challengeResult').hidden = true;

    const optionsEl = $('challengeOptions');
    optionsEl.innerHTML = currentChallenge.options
      .map(
        (opt, idx) =>
          `<button class="challenge-option" type="button" data-opt-idx="${idx}">` +
          `<span>${escapeHtml(opt.label)}</span>` +
          `<span class="challenge-option-sub"></span>` +
          `</button>`
      )
      .join('');

    const state = loadChallengeState();
    const playedToday = state.lastPlayedDay === currentChallenge.dayKey;

    optionsEl.querySelectorAll('.challenge-option').forEach((btn, idx) => {
      btn.addEventListener('click', () => {
        const opt = currentChallenge.options[idx];
        const nextState = recordChallengeAnswer(currentChallenge.dayKey, idx, opt.isCorrect);
        track('challenge-answer', opt.isCorrect ? 'correct' : 'wrong');
        syncChallengeUiMeta();
        renderChallengeResult(nextState, idx);
      });
    });

    challengeCard.hidden = false;
    if (playedToday) {
      renderChallengeResult(state, state.lastChoiceIdx);
    }
  };

  $('openChallengeBtn').addEventListener('click', openDailyChallenge);
  $('challengeClose').addEventListener('click', () => {
    challengeCard.hidden = true;
    globe.clearSearchMarker();
  });
  $('challengeWatchBtn').addEventListener('click', () => {
    if (!currentChallenge) return;
    challengeCard.hidden = true;
    globe.clearSearchMarker();
    void resetToCurrentStep();
    tour?.start(currentChallenge.answerStoryIdx);
  });
  $('challengeShareBtn').addEventListener('click', () => {
    if (!currentChallenge) return;
    const state = loadChallengeState();
    const shareUrl = buildStoryShareUrl(currentChallenge.answerStory.id || String(currentChallenge.answerStoryIdx + 1));
    const shareText = formatChallengeShareText(currentChallenge, state, shareUrl);
    track('share-challenge');
    copyTextWithFeedback(shareText, $('challengeShareBtn'), 'Copied result!');
  });

  const renderDrawerStories = bulletin => {
    const listEl = $('drawerStoryList');
    const stories = bulletin?.stories || [];
    if (!stories.length) {
      listEl.innerHTML = '<p class="drawer-note">Headlines are loading...</p>';
      return;
    }
    listEl.innerHTML = stories
      .map((st, idx) => {
        const tag = st.stats?.era5_rank || st.stats?.headline_metric || '';
        const kicker = st.kicker || st.country || st.region || 'WORLD WEATHER';
        return (
          `<div class="drawer-story-row">` +
          `<button class="drawer-story-main" type="button" data-story-idx="${idx}">` +
          `<span class="drawer-story-num">${idx + 1}</span>` +
          `<span class="drawer-story-copy">` +
          `<span class="drawer-story-meta"><span>${escapeHtml(kicker)}</span>` +
          (tag ? `<span class="drawer-story-tag">${escapeHtml(tag)}</span>` : '') +
          `</span>` +
          `<span class="drawer-story-headline">${escapeHtml(st.headline || '')}</span>` +
          `</span></button>` +
          `<button class="drawer-share-btn" type="button" data-share-story="${escapeHtml(st.id || String(idx + 1))}" aria-label="Copy link to story ${idx + 1}">Share</button>` +
          `</div>`
        );
      })
      .join('');

    listEl.querySelectorAll('[data-story-idx]').forEach(btn => {
      btn.addEventListener('click', () => {
        const idx = Number(btn.getAttribute('data-story-idx'));
        podcastAudio?.pause();
        setMenuOpen(false);
        challengeCard.hidden = true;
        globe.clearSearchMarker();
        void resetToCurrentStep();
        tour?.start(idx);
      });
    });
    listEl.querySelectorAll('[data-share-story]').forEach(btn => {
      btn.addEventListener('click', e => {
        e.stopPropagation();
        const slug = btn.getAttribute('data-share-story') || '';
        track('share-story', slug);
        copyTextWithFeedback(buildStoryShareUrl(slug), btn, 'Copied');
      });
    });
  };

  tour = new BroadcastTour(
    globe,
    {
      playLauncher: $('playLauncher'),
      playTourBtn: $('playTourBtn'),
      playCaption: $('playTourCaption'),
      statusNotice: $('tourStatusNotice'),
      tourHud: $('tourHud'),
      prevBtn: $('tourPrev'),
      nextBtn: $('tourNext'),
      muteBtn: $('tourMuteBtn'),
      muteLabel: $('tourMuteLabel'),
      iconSoundOff: $('iconSoundOff'),
      iconSoundOn: $('iconSoundOn'),
      shareBtn: $('tourShareBtn'),
      shareLabel: $('tourShareLabel'),
      exitBtn: $('tourExit'),
      counter: $('tourCounter'),
      kicker: $('tourKicker'),
      progressBar: $('tourProgressBar'),
      headline: $('tourHeadline'),
      linksBar: $('linksBar'),
      linksViewport: $('linksViewport'),
      newsLinks: $('tourNewsLinks'),
      scriptOverlay: $('voiceScriptOverlay'),
      scriptText: $('voiceScriptText'),
    },
    {
      tvMode,
      onLayerSync: layerId => setActiveLayerButtons(layerId),
      onBulletinApplied: bulletin => {
        currentBulletin = bulletin;
        globe.setStoryPins(bulletin.stories, tour.active ? tour.storyIndex : -1);
        renderDrawerStories(bulletin);
        currentChallenge = buildDailyChallenge(bulletin);
        syncChallengeUiMeta();
      },
      onTourComplete: () => {
        if (tvMode === 1) {
          tvMode1LayersShown = 1;
          lastAutoCycleReset = performance.now();
        }
      },
    }
  );

  // Reset to current forecast step and pause inline podcast before launching Play Headlines
  $('playTourBtn').addEventListener(
    'click',
    () => {
      podcastAudio?.pause();
      challengeCard.hidden = true;
      globe.clearSearchMarker();
      void resetToCurrentStep();
    },
    { capture: true }
  );

  const maybeStartTvMode2 = () => {
    if (tvMode === 2 && !tvMode2Started && manifestData && tour.stories.length) {
      tvMode2Started = true;
      tour.start(0);
    }
  };

  const maybeOpenDeepLinkedStory = () => {
    if (tvMode || deepLinkConsumed || !manifestData || !tour.stories.length) return;
    const idx = resolveInitialStoryIndex(tour.stories);
    if (idx !== null) {
      deepLinkConsumed = true;
      tour.start(idx);
    }
  };

  let manualLayerSelected = false;
  let lastAutoCycleReset = performance.now();

  document.querySelectorAll('.layer-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      if (tvMode) return;
      const layerId = btn.dataset.layer;
      manualLayerSelected = true;
      lastAutoCycleReset = performance.now();
      track(`layer-${layerId}`);
      globe.setLayer(layerId);
      setActiveLayerButtons(layerId);
      closeMobileLayersMenu();
    });
  });

  const canAutoCycleLayers = () =>
    Boolean(
      manifestData &&
        tvMode !== 2 &&
        !document.hidden &&
        !manualLayerSelected &&
        !tour?.active &&
        !globe.tourControlled &&
        globe.autoSpin &&
        !globe.reducedMotion &&
        menuDrawer.hidden &&
        challengeCard.hidden &&
        !layerRail.classList.contains('layers-open')
    );

  setInterval(() => {
    const now = performance.now();
    if (!canAutoCycleLayers()) {
      lastAutoCycleReset = now;
      return;
    }
    if (now - lastAutoCycleReset >= cycleDwellMs) {
      lastAutoCycleReset = now;
      const available = AUTO_CYCLE_LAYERS.filter(id => globe.layerTextures.has(id));
      if (available.length < 2) return;

      // TV Mode 1: after showing all 5 weather variables for 20s each, launch Stories 1..N
      if (tvMode === 1 && tvMode1LayersShown >= available.length && tour.stories.length > 0) {
        tvMode1LayersShown = 1;
        tour.start(0);
        return;
      }

      const idx = available.indexOf(globe.currentLayer);
      const nextLayer = available[(idx + 1) % available.length];
      globe.setLayer(nextLayer);
      setActiveLayerButtons(nextLayer);
      if (tvMode === 1) {
        tvMode1LayersShown += 1;
      }
    }
  }, 250);

  $('spotClose').addEventListener('click', () => {
    $('spotCard').hidden = true;
    globe.clearSearchMarker();
  });

  void globe.loadBasemap();

  const fetchLatestBulletin = async (isPoll = false) => {
    if (isPoll && document.hidden) return;
    try {
      const r = await fetch('data/headlines.json', { cache: 'no-cache' });
      if (!r.ok) {
        if (!isPoll) tour.setBulletinError();
        return;
      }
      const bulletin = await r.json();
      if (!bulletin || !Array.isArray(bulletin.stories)) {
        if (!isPoll) tour.setBulletinError();
        return;
      }
      const changed = Boolean(bulletin.generated_utc && bulletin.generated_utc !== reportCreatedIso);
      if (!isPoll || changed) {
        tour.setBulletin(bulletin);
        if (!tour.active) {
          globe.setStoryPins(bulletin.stories, -1);
        }
        if (bulletin.generated_utc) {
          updateReportScheduleUi(bulletin.generated_utc);
        }
        maybeStartTvMode2();
        maybeOpenDeepLinkedStory();
        if (isPoll && changed) {
          const manifest = await globe.loadWeatherManifest('data/manifest.json');
          manifestData = manifest;
          renderForecastSteps(manifest);
          updateLegend(globe.currentLayer);
        }
      }
    } catch (err) {
      console.error('Failed loading headlines:', err);
      if (!isPoll) tour.setBulletinError();
    }
  };

  void fetchLatestBulletin(false);
  setInterval(() => {
    if (!document.hidden) updateReportScheduleUi();
  }, 30_000);

  // Poll every 60s around scheduled [1, 7, 13, 19]:30 UTC update windows, and every 5 min otherwise
  let pollTimerId = null;
  const scheduleNextPoll = () => {
    const delayMs = isNearScheduledReportWindow() ? 60_000 : 300_000;
    pollTimerId = setTimeout(async () => {
      await fetchLatestBulletin(true);
      scheduleNextPoll();
    }, delayMs);
  };
  scheduleNextPoll();

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
      updateReportScheduleUi();
      if (tvMode && (!wakeLockSentinel || wakeLockSentinel.released)) {
        void requestTvWakeLock();
      }
      if (isNearScheduledReportWindow()) {
        void fetchLatestBulletin(true);
      }
    }
  });

  try {
    const manifest = await globe.loadWeatherManifest('data/manifest.json');
    manifestData = manifest;
    renderForecastSteps(manifest);
    updateLegend(globe.currentLayer);
    lastAutoCycleReset = performance.now();
    tvMode1LayersShown = 1;
    maybeStartTvMode2();
    maybeOpenDeepLinkedStory();
    if (!reportCreatedIso && manifest.generated_utc) {
      updateReportScheduleUi(manifest.generated_utc);
    }
    if (currentBulletin && !currentChallenge) {
      currentChallenge = buildDailyChallenge(currentBulletin);
      syncChallengeUiMeta();
    }
  } catch (err) {
    console.error(err);
    $('liveTimestamp').textContent = 'Weather data unavailable';
  }
}

init();
