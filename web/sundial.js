"use strict";
/* Sundial Protocol — in-browser simulation.
   Mirrors the model in CONTRACT.md (same policies and scenarios, identical
   seeded environment trace across policies) so the mechanisms are visible.
   Illustrative only: bench/results.json from the Python core is authoritative.
   Zero external resources; everything below is local and deterministic. */

const SCENARIOS = {
  clear:                { doy: 172, sunrise: 360, sunset: 1200, cloudBase: 0.08, cloudVar: 0.10, driftPerHour: 0.4, outageStart: null, seed: 1101 },
  cloudy:               { doy: 200, sunrise: 360, sunset: 1200, cloudBase: 0.55, cloudVar: 0.38, driftPerHour: 0.4, outageStart: null, seed: 2202 },
  overcast_week:        { doy: 300, sunrise: 420, sunset: 1080, cloudBase: 0.92, cloudVar: 0.26, driftPerHour: 0.4, outageStart: null, seed: 3303 },
  clock_drift:          { doy: 172, sunrise: 360, sunset: 1200, cloudBase: 0.15, cloudVar: 0.15, driftPerHour: 2.5, outageStart: null, seed: 4404 },
  ntp_outage:           { doy: 172, sunrise: 360, sunset: 1200, cloudBase: 0.15, cloudVar: 0.15, driftPerHour: 0.4, outageStart: 600,  seed: 5505 },
  high_latitude_winter: { doy: 355, sunrise: 540, sunset: 900,  cloudBase: 0.35, cloudVar: 0.30, driftPerHour: 0.4, outageStart: null, seed: 6606 },
  equation_of_time_peak:{ doy: 307, sunrise: 420, sunset: 1080, cloudBase: 0.10, cloudVar: 0.12, driftPerHour: 0.4, outageStart: null, seed: 7707 }
};
const POLICIES = ["sundial", "raw", "ntp", "clock"];
const GAP_DRIFT_PER_HOUR = 1.8;   // interpolation rate error across a cloudy/night gap, minutes per hour
const CLEAR_CLOUD_MAX = 0.7;      // above this cover the shadow is unreadable
const MISS_THRESHOLD_MIN = 5;     // contract: a job fired >5 min off target is missed

/* ---------- deterministic helpers (seeded, scrub-stable) ---------- */
function hash01(n) { // integer hash -> [0,1)
  let x = (n | 0) ^ 0x9e3779b9;
  x = Math.imul(x ^ (x >>> 16), 0x21f0aaad);
  x = Math.imul(x ^ (x >>> 15), 0x735a2d97);
  return ((x ^ (x >>> 15)) >>> 0) / 4294967296;
}
/* Equation of time, minutes: apparent solar time minus mean time.
   Standard approximation: B = 360/365 * (doy - 81) degrees;
   EoT = 9.87 sin 2B - 7.53 cos B - 1.5 sin B. */
function equationOfTime(doy) {
  const B = (360 / 365) * (doy - 81) * Math.PI / 180;
  return 9.87 * Math.sin(2 * B) - 7.53 * Math.cos(B) - 1.5 * Math.sin(B);
}
function cloudCover(scn, minute) {
  // Seeded value noise on 30-minute slots, cosine-interpolated. Depends only
  // on the scenario, so every policy faces the identical trace.
  const slot = Math.floor(minute / 30), frac = (minute - slot * 30) / 30;
  const v = (s) => {
    const r = hash01(scn.seed * 100003 + ((s % 48) + 48) % 48 * 7919);
    return Math.min(1, Math.max(0, scn.cloudBase + (r - 0.5) * 2 * scn.cloudVar));
  };
  const a = v(slot), b = v(slot + 1);
  const t = (1 - Math.cos(frac * Math.PI)) / 2;
  return a + (b - a) * t;
}
function gnomonNoise(scn, minute, elevation) {
  // Approx. normal noise, sigma ~1.2 min with a high sun, worse when low.
  const m = Math.floor(minute);
  const r = hash01(scn.seed * 31337 + m * 104729) +
            hash01(scn.seed * 17 + m * 1299709) +
            hash01(scn.seed * 101 + m * 15485863);
  const sigma = 1.2 / Math.max(0.35, elevation);
  return (r - 1.5) * sigma;
}

/* ---------- number words for the counters ---------- */
const ONES = ["zero","one","two","three","four","five","six","seven","eight","nine",
  "ten","eleven","twelve","thirteen","fourteen","fifteen","sixteen","seventeen",
  "eighteen","nineteen"];
const TENS = ["","","twenty","thirty","forty","fifty","sixty","seventy","eighty","ninety"];
function intWords(n) {
  n = Math.round(Math.abs(n));
  if (n < 20) return ONES[n];
  if (n < 100) return TENS[Math.floor(n / 10)] + (n % 10 ? "-" + ONES[n % 10] : "");
  if (n < 1000) return ONES[Math.floor(n / 100)] + " hundred" +
    (n % 100 ? " and " + intWords(n % 100) : "");
  return intWords(Math.floor(n / 1000)) + " thousand" +
    (n % 1000 ? " " + intWords(n % 1000) : "");
}
function decimalWords(v, places) {
  const fixed = Math.abs(v).toFixed(places);
  const [whole, frac] = fixed.split(".");
  let out = intWords(parseInt(whole, 10));
  if (places > 0) out += " point " + frac.split("").map((d) => ONES[Number(d)]).join(" ");
  return (v < 0 ? "minus " : "") + out;
}
function minutesWords(v) {
  const rounded = Math.round(Math.abs(v) * 10) / 10;
  return decimalWords(v, 1) + (rounded === 1 ? " minute" : " minutes");
}
function fmtTime(minute) {
  const m = ((Math.round(minute) % 1440) + 1440) % 1440;
  return String(Math.floor(m / 60)).padStart(2, "0") + ":" + String(m % 60).padStart(2, "0");
}
const ROMAN = ["XII","I","II","III","IV","V","VI","VII","VIII","IX","X","XI"];

/* ---------- state ---------- */
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const state = {
  policy: "sundial",
  scenario: "clear",
  trueMin: 480,               // 08:00
  playing: !reducedMotion,
  speed: 1,
  anchorMin: 480,             // last clear reading (sundial policies)
  anchorError: 0,             // error at that reading
  inGap: false,
  stats: null
};
function freshStats() {
  return { ticks: 0, errSum: 0, errMax: 0, availTicks: 0,
           jobsFired: 0, jobsMissed: 0, corrections: 0 };
}
state.stats = freshStats();
const scn = () => SCENARIOS[state.scenario];

function sunState(minute) {
  const s = scn();
  const dayFrac = (minute - s.sunrise) / (s.sunset - s.sunrise);
  const up = dayFrac >= 0 && dayFrac <= 1;
  const elevation = up ? Math.sin(dayFrac * Math.PI) : 0; // 0 horizon, 1 noon
  return { up, dayFrac, elevation };
}
function readingAt(minute) {
  const s = scn(), sun = sunState(minute), cloud = cloudCover(s, minute);
  const clear = sun.up && cloud < CLEAR_CLOUD_MAX;
  const eot = equationOfTime(s.doy);
  let error, available, label;
  if (state.policy === "sundial" || state.policy === "raw") {
    const base = state.policy === "raw" ? eot : 0;
    if (clear) {
      error = base + gnomonNoise(s, minute, sun.elevation);
      label = "clear shadow";
    } else {
      const gapHours = Math.max(0, minute - state.anchorMin) / 60;
      error = state.anchorError + GAP_DRIFT_PER_HOUR * gapHours;
      label = sun.up ? "cloud — interpolating" : "night — interpolating";
    }
    available = clear;
  } else if (state.policy === "ntp") {
    if (s.outageStart !== null && minute >= s.outageStart) {
      error = 0.03 + 1.2 * ((minute - s.outageStart) / 60);
      available = false; label = "outage — free-running";
    } else {
      error = 0.03 * Math.sin(minute / 47);
      available = true; label = "synced";
    }
  } else { // clock: synced at midnight, then drifts, never corrected
    error = s.driftPerHour * (minute / 60);
    available = true; label = "free-running";
  }
  return { error, available, clear, cloud, sun, eot, label };
}
function reanchor() {
  const r = readingAt(state.trueMin);
  state.anchorMin = state.trueMin;
  if (state.policy === "raw") state.anchorError = r.eot;
  else if (state.policy === "sundial") state.anchorError = 0;
  else state.anchorError = r.error;
  state.inGap = !r.clear;
}
/* Advance simulated time minute by minute so counters and jobs are honest. */
function advance(minutes) {
  let remaining = minutes;
  while (remaining > 0) {
    const step = Math.min(1, remaining);
    const before = state.trueMin;
    state.trueMin = (state.trueMin + step) % 1440;
    remaining -= step;
    if (step < 1) break; // fractional tail: move the sun, don't count a tick
    const r = readingAt(state.trueMin);
    const st = state.stats;
    st.ticks += 1;
    st.errSum += Math.abs(r.error);
    st.errMax = Math.max(st.errMax, Math.abs(r.error));
    if (r.available) st.availTicks += 1;
    // Corrections: a fresh clear reading ending a gap; hourly NTP sync.
    if ((state.policy === "sundial" || state.policy === "raw")) {
      if (r.clear && state.inGap) st.corrections += 1;
      if (r.clear) { state.anchorMin = state.trueMin; state.anchorError = r.error; }
      state.inGap = !r.clear;
    } else if (state.policy === "ntp" && r.available &&
               Math.floor(state.trueMin) % 60 === 0) {
      st.corrections += 1;
    }
    // Hourly jobs: missed when fired more than five minutes off target.
    const crossedHour = Math.floor(state.trueMin / 60) !== Math.floor(before / 60) ||
                        state.trueMin < before;
    if (crossedHour) {
      st.jobsFired += 1;
      if (Math.abs(r.error) > MISS_THRESHOLD_MIN) st.jobsMissed += 1;
    }
  }
}

/* ---------- drawing ---------- */
const canvas = document.getElementById("scene");
const ctx = canvas.getContext("2d");
function lerpColor(a, b, t) {
  return "rgb(" + a.map((v, i) => Math.round(v + (b[i] - v) * t)).join(",") + ")";
}
function draw() {
  const W = canvas.width, H = canvas.height;
  const s = scn(), r = readingAt(state.trueMin), sun = r.sun;
  const horizon = 400, cx = W / 2;
  // Sky: night -> dawn -> day by sun elevation.
  const dayness = sun.up ? Math.min(1, sun.elevation * 2.2) : 0;
  const grad = ctx.createLinearGradient(0, 0, 0, horizon);
  grad.addColorStop(0, lerpColor([18, 24, 48], [110, 165, 205], dayness));
  grad.addColorStop(1, lerpColor([40, 38, 60], [205, 228, 240], dayness));
  ctx.fillStyle = grad; ctx.fillRect(0, 0, W, horizon);
  if (dayness < 0.4) { // stars
    ctx.fillStyle = "rgba(255,255,240," + (0.85 * (1 - dayness / 0.4)) + ")";
    for (let i = 0; i < 90; i++) {
      ctx.fillRect(hash01(i * 31 + 7) * W, hash01(i * 57 + 3) * (horizon - 60), 2, 2);
    }
  }
  // Sun arc (dashed) from sunrise to sunset point.
  const arcRx = 400, arcRy = 300;
  ctx.strokeStyle = "rgba(255,240,200,0.55)"; ctx.setLineDash([6, 8]); ctx.lineWidth = 2;
  ctx.beginPath(); ctx.ellipse(cx, horizon, arcRx, arcRy, 0, Math.PI, 2 * Math.PI); ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = "rgba(255,250,235,0.9)"; ctx.font = "14px Georgia, serif"; ctx.textAlign = "center";
  ctx.fillText("sunrise " + fmtTime(s.sunrise), cx - arcRx, horizon - 10);
  ctx.fillText("sunset " + fmtTime(s.sunset), cx + arcRx, horizon - 10);
  // Sun / moon on the arc.
  const ang = Math.PI * (1 - Math.min(1, Math.max(0, sun.dayFrac)));
  if (sun.up) {
    const sx = cx + Math.cos(ang) * arcRx, sy = horizon - Math.sin(ang) * arcRy;
    const glow = ctx.createRadialGradient(sx, sy, 4, sx, sy, 70);
    glow.addColorStop(0, "rgba(255,214,90,0.95)"); glow.addColorStop(1, "rgba(255,214,90,0)");
    ctx.fillStyle = glow; ctx.beginPath(); ctx.arc(sx, sy, 70, 0, 2 * Math.PI); ctx.fill();
    ctx.fillStyle = "#ffd65a"; ctx.beginPath(); ctx.arc(sx, sy, 24, 0, 2 * Math.PI); ctx.fill();
    ctx.strokeStyle = "#c19a3d"; ctx.lineWidth = 3; ctx.stroke();
  } else {
    const nightFrac = state.trueMin > s.sunset
      ? (state.trueMin - s.sunset) / (1440 - (s.sunset - s.sunrise))
      : (state.trueMin + 1440 - s.sunset) / (1440 - (s.sunset - s.sunrise));
    const ma = Math.PI * (1 - nightFrac);
    const mx = cx + Math.cos(ma) * arcRx, my = horizon - Math.sin(ma) * arcRy * 0.8;
    ctx.fillStyle = "#e8e4d2"; ctx.beginPath(); ctx.arc(mx, my, 17, 0, 2 * Math.PI); ctx.fill();
    ctx.fillStyle = lerpColor([18, 24, 48], [110, 165, 205], dayness);
    ctx.beginPath(); ctx.arc(mx + 8, my - 5, 14, 0, 2 * Math.PI); ctx.fill();
  }
  // Clouds: puffs whose opacity and greyness follow the cover process.
  const cloud = r.cloud;
  for (let i = 0; i < 8; i++) {
    const drift = (state.trueMin * 0.6 + i * 170) % (W + 260) - 130;
    const cy = 46 + hash01(i * 91 + s.seed) * 130;
    const grey = Math.round(255 - cloud * 95);
    ctx.fillStyle = "rgba(" + grey + "," + grey + "," + (grey + 4) + "," +
      (0.12 + cloud * 0.82).toFixed(3) + ")";
    for (let p = 0; p < 5; p++) {
      ctx.beginPath();
      ctx.ellipse(drift + (p - 2) * 34, cy + Math.abs(p - 2) * 7,
        46 - Math.abs(p - 2) * 8, 24 - Math.abs(p - 2) * 4, 0, 0, 2 * Math.PI);
      ctx.fill();
    }
  }
  // Ground and dial.
  ctx.fillStyle = lerpColor([46, 52, 40], [122, 140, 92], dayness);
  ctx.fillRect(0, horizon, W, H - horizon);
  const dialY = 468, dialRx = 310, dialRy = 82;
  ctx.fillStyle = "#e9dcbc"; ctx.strokeStyle = "#8a6d2f"; ctx.lineWidth = 3;
  ctx.beginPath(); ctx.ellipse(cx, dialY, dialRx, dialRy, 0, 0, 2 * Math.PI);
  ctx.fill(); ctx.stroke();
  ctx.beginPath(); ctx.ellipse(cx, dialY, dialRx - 26, dialRy - 16, 0, 0, 2 * Math.PI);
  ctx.strokeStyle = "rgba(138,109,47,0.5)"; ctx.lineWidth = 1.5; ctx.stroke();
  // Hour lines + roman numerals across the daylight span.
  ctx.font = "15px Georgia, serif"; ctx.fillStyle = "#5d4a22";
  const firstHour = Math.ceil(s.sunrise / 60), lastHour = Math.floor(s.sunset / 60);
  for (let h = firstHour; h <= lastHour; h++) {
    const f = (h * 60 - s.sunrise) / (s.sunset - s.sunrise);
    const a = Math.PI * (1 - f);
    const x2 = cx + Math.cos(a) * (dialRx - 30), y2 = dialY - Math.sin(a) * (dialRy - 18);
    ctx.strokeStyle = "rgba(93,74,34,0.55)"; ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(cx, dialY); ctx.lineTo(x2, y2); ctx.stroke();
    ctx.fillText(ROMAN[h % 12], cx + Math.cos(a) * (dialRx - 12),
      dialY - Math.sin(a) * (dialRy - 4) + 5);
  }
  // Shadow of the gnomon: west in the morning, north at noon, east by evening.
  if (sun.up) {
    const shadowAlpha = r.clear ? 0.72 : Math.max(0, 0.72 * (1 - cloud / CLEAR_CLOUD_MAX));
    const len = dialRx * (0.52 + 0.42 * (1 - sun.elevation));
    const drawShadow = (angle, alpha, dashed) => {
      const ex = cx + Math.cos(angle) * len, ey = dialY - Math.sin(angle) * len * 0.30;
      ctx.strokeStyle = "rgba(43,33,24," + alpha + ")";
      ctx.lineWidth = 13; ctx.lineCap = "round";
      ctx.setLineDash(dashed ? [7, 7] : []);
      ctx.beginPath(); ctx.moveTo(cx, dialY); ctx.lineTo(ex, ey); ctx.stroke();
      ctx.setLineDash([]);
    };
    // Ghost: where the uncorrected (raw) shadow reading points, offset by EoT.
    const halfDayMin = (s.sunset - s.sunrise) / 2;
    if (Math.abs(r.eot) > 2 && shadowAlpha > 0.08) {
      drawShadow(ang - (r.eot / halfDayMin) * (Math.PI / 2), shadowAlpha * 0.45, true);
      ctx.fillStyle = "rgba(93,74,34,0.95)"; ctx.font = "13px Georgia, serif";
      ctx.fillText("dashed: raw shadow, equation of time uncorrected", cx, H - 12);
    }
    if (shadowAlpha > 0.02) drawShadow(ang, shadowAlpha, false);
  }
  // Gnomon: brass triangle standing at the dial centre.
  ctx.fillStyle = "#a8832f"; ctx.strokeStyle = "#6e5518"; ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(cx - 6, dialY + 6); ctx.lineTo(cx + 6, dialY + 6); ctx.lineTo(cx, dialY - 74);
  ctx.closePath(); ctx.fill(); ctx.stroke();
  // No-reading stamp.
  if (!r.clear && (state.policy === "sundial" || state.policy === "raw")) {
    ctx.save();
    ctx.translate(cx, 210); ctx.rotate(-0.06);
    ctx.font = "bold 30px Georgia, serif"; ctx.textAlign = "center";
    ctx.fillStyle = "rgba(156,61,46,0.92)";
    ctx.fillText(sun.up ? "NO READING — CLOUD" : "NO READING — NIGHT", 0, 0);
    ctx.restore();
  }
}

/* ---------- DOM readouts and counters ---------- */
const el = (id) => document.getElementById(id);
const HONEST = {
  sundial: "Honest note: even corrected, the shadow is a minutes-grade clock — gnomon noise and cloudy gaps see to that. It never beats a working network sync; it keeps working when the network does not.",
  raw: "Honest note: sundial_raw carries the whole equation of time as built-in error. Near its peak that alone misses every hourly job, under a perfectly clear sky.",
  ntp: "Honest note: ntp is the accuracy winner while the network lives. Its failure is binary — in the outage scenario it becomes a free-running clock with no warning.",
  clock: "Honest note: the free-running clock is always available and steadily wrong. Availability without accuracy is how jobs fire on time to the wrong hour."
};
function updateDom() {
  const r = readingAt(state.trueMin), st = state.stats;
  el("true-time").textContent = fmtTime(state.trueMin);
  el("inferred-label").textContent = state.policy + " believes";
  el("inferred-time").textContent = fmtTime(state.trueMin + r.error);
  const reading = el("reading-state");
  reading.textContent = r.label;
  reading.className = "readout-value " + (r.available ? "good" : "bad");
  el("cloud-state").textContent =
    intWords(Math.round(r.cloud * 100)) + " percent";
  el("scrub").value = Math.floor(state.trueMin);
  // Equation-of-time bar: marker and gap between solar and mean time.
  const pct = (v) => ((v + 17) / 34 * 100).toFixed(2) + "%";
  el("eot-marker").style.left = pct(r.eot);
  const gap = el("eot-gap");
  gap.style.left = pct(Math.min(0, r.eot));
  gap.style.width = (Math.abs(r.eot) / 34 * 100).toFixed(2) + "%";
  el("eot-track").setAttribute("aria-label",
    "Equation of time offset: apparent solar time is " + minutesWords(Math.abs(r.eot)) +
    (r.eot >= 0 ? " ahead of" : " behind") + " mean clock time");
  el("eot-value").textContent =
    "In this scenario apparent solar time runs " + minutesWords(Math.abs(r.eot)) + " " +
    (r.eot >= 0 ? "ahead of" : "behind") + " the clock. " +
    (state.policy === "raw"
      ? "sundial_raw does not correct for it — that whole gap is error."
      : state.policy === "sundial"
        ? "The sundial policy corrects for it before scheduling."
        : "Shadow policies must correct for it; " + state.policy + " never sees it.");
  // Counters, in words.
  if (st.ticks === 0) {
    el("counter-error").textContent = "no time elapsed yet — press play or step";
    el("counter-worst").textContent = "—";
    el("counter-availability").textContent = "—";
    el("counter-missed").textContent = "no jobs have fired yet";
    el("counter-corrections").textContent = "none yet";
  } else {
    el("counter-error").textContent = minutesWords(st.errSum / st.ticks);
    el("counter-worst").textContent = minutesWords(st.errMax);
    el("counter-availability").textContent =
      intWords(Math.round(100 * st.availTicks / st.ticks)) + " percent of elapsed time";
    el("counter-missed").textContent = st.jobsFired === 0
      ? "no jobs have fired yet"
      : intWords(st.jobsMissed) + " of " + intWords(st.jobsFired) +
        (st.jobsFired === 1 ? " job" : " jobs") + " missed";
    el("counter-corrections").textContent =
      intWords(st.corrections) + (st.corrections === 1 ? " correction" : " corrections");
  }
  el("honest-note").textContent = HONEST[state.policy];
}
function render() { draw(); updateDom(); }

/* ---------- controls ---------- */
const playBtn = el("play");
function setPlaying(p) {
  state.playing = p;
  playBtn.textContent = p ? "Pause" : "Play";
  playBtn.setAttribute("aria-pressed", String(p));
}
playBtn.addEventListener("click", () => setPlaying(!state.playing));
el("step").addEventListener("click", () => { advance(10); render(); });
el("reset").addEventListener("click", () => {
  state.stats = freshStats(); reanchor(); render();
});
el("speed").addEventListener("change", (e) => { state.speed = Number(e.target.value); });
el("scrub").addEventListener("input", (e) => {
  state.trueMin = Number(e.target.value); reanchor(); render();
});
document.querySelectorAll("input[name=policy]").forEach((radio) => {
  radio.addEventListener("change", () => {
    state.policy = radio.value; reanchor(); render();
  });
});
el("scenario").addEventListener("change", (e) => {
  state.scenario = e.target.value;
  state.stats = freshStats(); reanchor(); render();
});
document.addEventListener("keydown", (e) => {
  const tag = (e.target && e.target.tagName) || "";
  const inField = tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA";
  if (e.key === " " && !inField && tag !== "BUTTON") {
    e.preventDefault(); setPlaying(!state.playing);
  } else if ((e.key === "ArrowRight" || e.key === "ArrowLeft") && !inField) {
    e.preventDefault();
    const delta = (e.shiftKey ? 60 : 10) * (e.key === "ArrowRight" ? 1 : -1);
    state.trueMin = ((state.trueMin + delta) % 1440 + 1440) % 1440;
    reanchor(); render();
  } else if (!inField && ["1", "2", "3", "4"].includes(e.key)) {
    const policy = POLICIES[Number(e.key) - 1];
    document.querySelector("input[name=policy][value=" + policy + "]").checked = true;
    state.policy = policy; reanchor(); render();
  } else if (!inField && (e.key === "r" || e.key === "R")) {
    state.stats = freshStats(); reanchor(); render();
  }
});

/* ---------- main loop ---------- */
let lastTs = null, carry = 0;
function frame(ts) {
  if (lastTs === null) lastTs = ts;
  const dtSec = Math.min(0.25, (ts - lastTs) / 1000);
  lastTs = ts;
  if (state.playing) {
    carry += dtSec * 30 * state.speed; // 30 sim-minutes/sec: one day ≈ 48 s
    const whole = Math.floor(carry);
    if (whole > 0) { carry -= whole; advance(Math.min(whole, 720)); }
    render();
  }
  requestAnimationFrame(frame);
}
setPlaying(state.playing);
reanchor();
render();
requestAnimationFrame((ts) => {
  frame(ts);
  document.getElementById("loading").classList.add("done");
});
/* Small handle for headless verification; not part of the model. */
window.SundialDemo = {
  getState: () => ({ policy: state.policy, scenario: state.scenario,
    trueMin: state.trueMin, playing: state.playing, reducedMotion,
    stats: Object.assign({}, state.stats), reading: readingAt(state.trueMin) }),
  advance: (m) => { advance(m); render(); }
};
