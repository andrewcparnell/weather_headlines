/**
 * Daily Weather & Climate Challenge: one 30-second question generated deterministically
 * from today's bulletin (zero extra LLM calls, zero cookies: uses localStorage only).
 * Highlights global weather extremes, historical rarity, and local climate context.
 */

const STORAGE_KEY = 'aimsir_daily_challenge_v1';
const CLIMATE_RE = /\b(warm(?:ed|ing|er)|climate|since 2000|since 1940|mid-twentieth|last century|moisture|wettest|hottest|warmest|coldest|windiest|strongest)\b/i;

function utcDayKey(isoString = '') {
  if (isoString && /^\d{4}-\d{2}-\d{2}/.test(isoString)) {
    return isoString.slice(0, 10);
  }
  return new Date().toISOString().slice(0, 10);
}

function formatShortDate(dayKey) {
  const dt = new Date(`${dayKey}T12:00:00Z`);
  if (Number.isNaN(dt.getTime())) return dayKey;
  return dt.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
}

function placeLabel(story) {
  const country = String(story?.country || '').trim();
  const region = String(story?.region || '').trim();
  if (region && country && region.toLowerCase() !== country.toLowerCase() && !region.toLowerCase().includes(country.toLowerCase())) {
    return `${region}, ${country}`;
  }
  return region || country || story?.kicker || 'Global Hotspot';
}

function extractClimateSentence(story) {
  const cues = Array.isArray(story?.cues) ? story.cues : [];
  for (let i = cues.length - 1; i >= 0; i--) {
    const spoken = String(cues[i]?.spoken || '').trim();
    if (spoken && CLIMATE_RE.test(spoken)) {
      return spoken;
    }
  }
  const rank = String(story?.stats?.era5_rank || '').trim();
  return rank ? `Historical context: ${rank}.` : '';
}

function hashDay(dayKey) {
  let h = 0;
  for (let i = 0; i < dayKey.length; i++) {
    h = (h * 31 + dayKey.charCodeAt(i)) >>> 0;
  }
  return h;
}

function daysBetween(dayA, dayB) {
  const a = Date.parse(`${dayA}T00:00:00Z`);
  const b = Date.parse(`${dayB}T00:00:00Z`);
  if (!Number.isFinite(a) || !Number.isFinite(b)) return 999;
  return Math.round((b - a) / 86_400_000);
}

export function loadChallengeState() {
  try {
    const raw = window.localStorage?.getItem(STORAGE_KEY);
    if (!raw) return { lastPlayedDay: '', streak: 0, lastChoiceIdx: -1, lastCorrect: false };
    const parsed = JSON.parse(raw);
    return {
      lastPlayedDay: String(parsed.lastPlayedDay || ''),
      streak: Math.max(0, Number(parsed.streak) || 0),
      lastChoiceIdx: Number.isInteger(parsed.lastChoiceIdx) ? parsed.lastChoiceIdx : -1,
      lastCorrect: Boolean(parsed.lastCorrect),
    };
  } catch {
    return { lastPlayedDay: '', streak: 0, lastChoiceIdx: -1, lastCorrect: false };
  }
}

export function recordChallengeAnswer(dayKey, choiceIdx, isCorrect) {
  const prev = loadChallengeState();
  let streak = prev.streak;
  if (prev.lastPlayedDay !== dayKey) {
    const gap = prev.lastPlayedDay ? daysBetween(prev.lastPlayedDay, dayKey) : 999;
    streak = gap === 1 ? prev.streak + 1 : 1;
  }
  const next = { lastPlayedDay: dayKey, streak, lastChoiceIdx: choiceIdx, lastCorrect: isCorrect };
  try {
    window.localStorage?.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Private browsing or disabled storage: silently continue
  }
  return next;
}

/**
 * Build today's single Weather & Climate Challenge from the active bulletin.
 * Returns null if fewer than 3 stories are available.
 */
export function buildDailyChallenge(bulletin) {
  const stories = Array.isArray(bulletin?.stories) ? bulletin.stories : [];
  if (stories.length < 3) return null;

  const dayKey = utcDayKey(bulletin?.generated_utc || '');
  const seed = hashDay(dayKey);

  // Build candidate question templates from the stories actually present today
  const candidates = [];

  const rainStoryIdx = stories.findIndex(s => s.hazard === 'rain');
  if (rainStoryIdx !== -1) {
    candidates.push({
      storyIdx: rainStoryIdx,
      layer: 'rain',
      question: 'Which of these regions faces today\'s standout 24-hour downpour extreme?',
      promptTag: 'Rainfall extreme',
    });
  }

  const heatStoryIdx = stories.findIndex(s => s.hazard === 'heat');
  if (heatStoryIdx !== -1) {
    candidates.push({
      storyIdx: heatStoryIdx,
      layer: 'anomaly',
      question: 'Which of these places is forecast to see today\'s headline unusual warmth or heat?',
      promptTag: 'Heat & anomaly extreme',
    });
  }

  const stormStoryIdx = stories.findIndex(s => s.hazard === 'cyclone' || s.hazard === 'wind');
  if (stormStoryIdx !== -1) {
    candidates.push({
      storyIdx: stormStoryIdx,
      layer: 'wind',
      question: 'Where are today\'s headline severe winds and storm gusts centred?',
      promptTag: 'Wind & storm extreme',
    });
  }

  const coldStoryIdx = stories.findIndex(s => s.hazard === 'cold');
  if (coldStoryIdx !== -1) {
    candidates.push({
      storyIdx: coldStoryIdx,
      layer: 'anomaly',
      question: 'Which of these regions is locked in today\'s standout cold snap?',
      promptTag: 'Cold extreme',
    });
  }

  const rankedIdx = stories.findIndex(s => String(s?.stats?.era5_rank || '').trim().length >= 4);
  if (rankedIdx !== -1) {
    candidates.push({
      storyIdx: rankedIdx,
      layer: stories[rankedIdx].primary_layer || 'anomaly',
      question: 'Which of today\'s headline spots stands out as one of the rarest days for this time of year since 1940?',
      promptTag: 'Historical rarity',
    });
  }

  if (!candidates.length) {
    candidates.push({
      storyIdx: 0,
      layer: stories[0].primary_layer || 'temperature',
      question: 'Which region leads today\'s global weather headlines?',
      promptTag: 'Top extreme',
    });
  }

  const chosen = candidates[seed % candidates.length];
  const answerStory = stories[chosen.storyIdx];

  // Pick up to 3 distinct distractor stories (preferring different hazards so the answer is unambiguous)
  const distractors = [];
  for (let i = 0; i < stories.length; i++) {
    if (i === chosen.storyIdx) continue;
    if (stories[i].hazard !== answerStory.hazard) {
      distractors.push(i);
    }
  }
  for (let i = 0; i < stories.length && distractors.length < 3; i++) {
    if (i !== chosen.storyIdx && !distractors.includes(i)) {
      distractors.push(i);
    }
  }

  const optionIndices = [chosen.storyIdx, ...distractors.slice(0, 3)];
  // Deterministic shuffle per day so the correct answer is not always first
  for (let i = optionIndices.length - 1; i > 0; i--) {
    const j = (seed + i * 7) % (i + 1);
    [optionIndices[i], optionIndices[j]] = [optionIndices[j], optionIndices[i]];
  }

  const options = optionIndices.map(sIdx => {
    const st = stories[sIdx];
    return {
      storyIdx: sIdx,
      label: placeLabel(st),
      metric: String(st?.stats?.headline_metric || '').trim(),
      isCorrect: sIdx === chosen.storyIdx,
    };
  });

  const metric = String(answerStory?.stats?.headline_metric || '').trim();
  const rank = String(answerStory?.stats?.era5_rank || '').trim();
  const explanationParts = [answerStory.headline || placeLabel(answerStory)];
  if (metric && !explanationParts[0].includes(metric)) {
    explanationParts.push(`Forecast extreme: ${metric}.`);
  }
  if (rank) {
    explanationParts.push(`Historical rank: ${rank}.`);
  }

  return {
    dayKey,
    dateLabel: formatShortDate(dayKey),
    promptTag: chosen.promptTag,
    question: chosen.question,
    answerStoryIdx: chosen.storyIdx,
    answerStory,
    layer: chosen.layer,
    options,
    explanation: explanationParts.join(' '),
    climateNote: extractClimateSentence(answerStory),
  };
}

export function formatChallengeShareText(challenge, state, shareUrl) {
  const mark = state.lastCorrect ? '🟩 Solved' : '🟨 Learned something new';
  const streakPart = state.streak > 1 ? ` · ${state.streak}-day streak` : '';
  const metric = String(challenge.answerStory?.stats?.headline_metric || '').trim();
  const detail = metric ? `${placeLabel(challenge.answerStory)} (${metric})` : placeLabel(challenge.answerStory);
  return [
    `Aimsir Weather & Climate Challenge (${challenge.dateLabel})`,
    `${mark}${streakPart}`,
    `Today's extreme: ${detail}`,
    shareUrl,
  ].join('\n');
}
