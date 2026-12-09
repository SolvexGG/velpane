// ==UserScript==
// @name         Velpane — Study Focus & YouTube Lock
// @namespace    https://github.com/SolvexGG/velpane
// @version      1.0.0
// @description  Syncs with Velpane Study (127.0.0.1:17420) to block all non-YouTube sites and distracting YouTube content (Shorts, Community Posts, unrelated searches & videos) according to your daily timetable.
// @match        *://*/*
// @run-at       document-start
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @connect      127.0.0.1
// @connect      localhost
// ==/UserScript==

(function () {
  'use strict';

  const SYNC_URL = 'http://127.0.0.1:17420/study-status';
  const STORAGE_KEY = 'desktop_dashboard_study_cfg_v1';
  const DAY_KEYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'];

  const DEFAULT_WHITELIST = [
    'study', 'lecture', 'tutorial', 'course', 'revision', 'syllabus',
    'math', 'mathematics', 'calculus', 'algebra', 'linear algebra', 'geometry',
    'physics', 'chemistry', 'biology', 'science',
    'programming', 'computer science', 'algorithms', 'data structures',
    'engineering', 'economics', 'history', 'documentation'
  ];

  let cachedState = loadCachedState();
  let lastUrl = location.href;
  let videoCheckTimer = null;

  function loadCachedState() {
    try {
      const raw = GM_getValue(STORAGE_KEY, '');
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') return parsed;
      }
    } catch (_) {}
    return {
      focus_active: false,
      reason: 'Waiting for Study Widget sync',
      ends_at: '',
      schedule_enabled: true,
      focus_manual_active: false,
      timetable: {},
      youtube_whitelist: DEFAULT_WHITELIST,
    };
  }

  function saveCachedState(state) {
    cachedState = state;
    try {
      GM_setValue(STORAGE_KEY, JSON.stringify(state));
    } catch (_) {}
  }

  function toMinutes(hhmm) {
    const m = /^(\d{1,2}):(\d{2})$/.exec(String(hhmm || '').trim());
    if (!m) return null;
    return parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
  }

  function evaluateLocalSchedule(cfg) {
    if (!cfg || typeof cfg !== 'object') return { active: false, reason: 'Off-schedule', endsAt: '' };
    const now = new Date();
    const curMin = now.getHours() * 60 + now.getMinutes();

    // Check active study break first
    const breaks = Array.isArray(cfg.breaks_today) ? cfg.breaks_today : [];
    for (const br of breaks) {
      const bs = toMinutes(br && br.start);
      const be = toMinutes(br && br.end);
      if (bs !== null && be !== null && curMin >= bs && curMin < be) {
        return { active: false, reason: `On Break (until ${br.end})`, endsAt: br.end };
      }
    }

    if (cfg.focus_manual_active) {
      return { active: true, reason: 'Manual Focus Active', endsAt: 'Manual' };
    }
    if (cfg.schedule_enabled === false) {
      return { active: false, reason: 'Schedule Paused', endsAt: '' };
    }
    const tt = cfg.timetable || {};
    const earlyDone = new Set(Array.isArray(cfg.early_finished_slots) ? cfg.early_finished_slots : []);
    const dayIdx = now.getDay();
    const todayKey = DAY_KEYS[dayIdx];
    const prevKey = DAY_KEYS[(dayIdx + 6) % 7];

    const todaySlots = Array.isArray(tt[todayKey]) ? tt[todayKey] : [];
    for (const slot of todaySlots) {
      const s = toMinutes(slot && slot.start);
      const e = toMinutes(slot && slot.end);
      if (s === null || e === null || s === e) continue;
      if (s < e ? (curMin >= s && curMin < e) : (curMin >= s)) {
        const slotKey = `${todayKey}:${slot.start}-${slot.end}`;
        if (earlyDone.has(slotKey)) return { active: false, reason: 'Finished Early', endsAt: '' };
        return { active: true, reason: `Scheduled (${todayKey.toUpperCase()} ${slot.start}–${slot.end})`, endsAt: slot.end };
      }
    }

    const prevSlots = Array.isArray(tt[prevKey]) ? tt[prevKey] : [];
    for (const slot of prevSlots) {
      const s = toMinutes(slot && slot.start);
      const e = toMinutes(slot && slot.end);
      if (s === null || e === null || s <= e) continue;
      if (curMin < e) {
        const slotKey = `${prevKey}:${slot.start}-${slot.end}`;
        if (earlyDone.has(slotKey)) return { active: false, reason: 'Finished Early', endsAt: '' };
        return { active: true, reason: `Scheduled (${prevKey.toUpperCase()} ${slot.start}–${slot.end})`, endsAt: slot.end };
      }
    }

    return { active: false, reason: 'Off-schedule', endsAt: '' };
  }

  function getActiveStatus() {
    if (cachedState && typeof cachedState.timetable === 'object' && Object.keys(cachedState.timetable).length > 0) {
      return evaluateLocalSchedule(cachedState);
    }
    return {
      active: Boolean(cachedState && cachedState.focus_active),
      reason: (cachedState && cachedState.reason) || 'Study Focus Active',
      endsAt: (cachedState && cachedState.ends_at) || '',
    };
  }

  function getWhitelist() {
    const list = cachedState && Array.isArray(cachedState.youtube_whitelist) && cachedState.youtube_whitelist.length > 0
      ? cachedState.youtube_whitelist
      : DEFAULT_WHITELIST;
    return list.map((k) => String(k).trim().toLowerCase()).filter(Boolean);
  }

  function matchesStudyWhitelist(text) {
    const low = String(text || '').toLowerCase();
    if (!low.trim()) return false;
    const words = getWhitelist();
    return words.some((kw) => low.includes(kw));
  }

  function isLocalhost() {
    const h = location.hostname.toLowerCase();
    return h === '127.0.0.1' || h === 'localhost';
  }

  function isYouTube() {
    const h = location.hostname.toLowerCase();
    return h === 'youtube.com' || h.endsWith('.youtube.com') || h === 'youtu.be';
  }

  function pauseAllMedia() {
    try {
      document.querySelectorAll('video, audio').forEach((el) => {
        try {
          el.pause();
          el.muted = true;
        } catch (_) {}
      });
    } catch (_) {}
  }

  function removeLockOverlay() {
    const existing = document.getElementById('dd-study-lock-overlay');
    if (existing) existing.remove();
    const styleEl = document.getElementById('dd-study-yt-style');
    if (styleEl) styleEl.remove();
  }

  function showLockOverlay(title, detail, showYtBtn) {
    pauseAllMedia();
    const mount = () => {
      if (!document.body && !document.documentElement) return;
      let ov = document.getElementById('dd-study-lock-overlay');
      if (!ov) {
        ov = document.createElement('div');
        ov.id = 'dd-study-lock-overlay';
        ov.style.cssText = [
          'position:fixed',
          'inset:0',
          'z-index:2147483647',
          'background:rgba(10,14,23,0.98)',
          'color:#E2E8F0',
          'display:flex',
          'flex-direction:column',
          'align-items:center',
          'justify-content:center',
          'font-family:Inter,Ubuntu,sans-serif',
          'text-align:center',
          'padding:24px',
        ].join(';');
        (document.body || document.documentElement).appendChild(ov);
      }
      ov.innerHTML = '';

      const h1 = document.createElement('div');
      h1.textContent = title;
      h1.style.cssText = 'font-size:24px;font-weight:800;color:#38BDF8;margin-bottom:10px;';

      const p = document.createElement('div');
      p.textContent = detail;
      p.style.cssText = 'font-size:14px;color:#94A3B8;max-width:520px;line-height:1.5;margin-bottom:20px;';

      const btnRow = document.createElement('div');
      btnRow.style.cssText = 'display:flex;gap:12px;';

      if (showYtBtn) {
        const ytBtn = document.createElement('a');
        ytBtn.href = 'https://www.youtube.com';
        ytBtn.textContent = 'Go to YouTube Study';
        ytBtn.style.cssText = 'padding:9px 18px;border-radius:8px;background:#38BDF8;color:#0F172A;font-weight:700;text-decoration:none;font-size:13px;';
        btnRow.appendChild(ytBtn);
      } else {
        const backBtn = document.createElement('button');
        backBtn.textContent = 'Go Back';
        backBtn.style.cssText = 'padding:9px 18px;border-radius:8px;background:#38BDF8;color:#0F172A;font-weight:700;border:none;cursor:pointer;font-size:13px;';
        backBtn.onclick = () => history.back();
        btnRow.appendChild(backBtn);
      }

      ov.appendChild(h1);
      ov.appendChild(p);
      ov.appendChild(btnRow);
    };

    if (document.body || document.documentElement) {
      mount();
    } else {
      document.addEventListener('DOMContentLoaded', mount, { once: true });
    }
  }

  function injectYouTubeFocusCSS() {
    if (document.getElementById('dd-study-yt-style')) return;
    const style = document.createElement('style');
    style.id = 'dd-study-yt-style';
    style.textContent = `
      /* Hide Shorts everywhere */
      ytd-reel-shelf-renderer,
      ytd-rich-shelf-renderer[is-shorts],
      ytm-reel-shelf-renderer,
      a[title="Shorts"],
      ytd-guide-entry-renderer a[href^="/shorts"],
      ytd-mini-guide-entry-renderer[aria-label="Shorts"] {
        display: none !important;
      }
      /* Hide Community Posts */
      ytd-backstage-post-thread-renderer,
      ytd-post-renderer,
      ytd-shared-post-renderer,
      tp-yt-paper-tab[aria-label="Community"],
      yt-tab-shape[tab-title="Community"] {
        display: none !important;
      }
      /* Hide Home Feed, Sidebar Recommendations, Comments & Endscreens */
      ytd-browse[page-subtype="home"] #contents,
      #secondary #related,
      #comments,
      .ytp-ce-element,
      .ytp-endscreen-content {
        display: none !important;
      }
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  function enforceYouTubeRules(status) {
    injectYouTubeFocusCSS();

    const path = location.pathname.toLowerCase();
    // 1. Block Shorts URLs
    if (path.startsWith('/shorts')) {
      showLockOverlay('Shorts Blocked', `YouTube Shorts are blocked during ${status.reason}.`, true);
      return;
    }

    // 2. Block Community Posts URLs
    if (path.includes('/community') || path.includes('/posts') || path.startsWith('/post/')) {
      showLockOverlay('Community Posts Blocked', `Community posts are blocked during ${status.reason}.`, true);
      return;
    }

    // 3. Block unrelated searches
    if (path === '/results') {
      const q = new URLSearchParams(location.search).get('search_query') || '';
      if (q && !matchesStudyWhitelist(q)) {
        showLockOverlay(
          'Non-Study Search Blocked',
          `Search "${q}" is outside your study whitelist (${status.reason}).`,
          true
        );
        return;
      }
      removeLockOverlay();
      injectYouTubeFocusCSS();
      return;
    }

    // 4. Block unrelated videos (/watch or youtu.be)
    if (path === '/watch' || location.hostname.toLowerCase() === 'youtu.be') {
      if (videoCheckTimer) clearTimeout(videoCheckTimer);
      let attempts = 0;
      const checkVideoMeta = () => {
        attempts += 1;
        const curStatus = getActiveStatus();
        if (!curStatus.active) {
          removeLockOverlay();
          return;
        }
        const titleEl = document.querySelector('h1.ytd-watch-metadata yt-formatted-string, h1.title yt-formatted-string');
        const chanEl = document.querySelector('#owner #channel-name a, ytd-video-owner-renderer ytd-channel-name a');
        const rawTitle = (titleEl && titleEl.textContent) || document.title.replace(/ - YouTube$/i, '');
        const rawChan = (chanEl && chanEl.textContent) || '';
        const combined = `${rawTitle} ${rawChan}`.trim();

        if ((!rawTitle || rawTitle === 'YouTube') && attempts < 12) {
          videoCheckTimer = setTimeout(checkVideoMeta, 350);
          return;
        }

        if (!matchesStudyWhitelist(combined)) {
          showLockOverlay(
            'Non-Study Video Blocked',
            `"${rawTitle || 'This video'}" (${rawChan || 'Unknown channel'}) is not in your study whitelist (${curStatus.reason}).`,
            true
          );
        } else {
          const ov = document.getElementById('dd-study-lock-overlay');
          if (ov) ov.remove();
        }
      };
      videoCheckTimer = setTimeout(checkVideoMeta, 350);
      return;
    }

    // Other YouTube pages (e.g., homepage search bar, subscriptions, playlists)
    const ov = document.getElementById('dd-study-lock-overlay');
    if (ov) ov.remove();
  }

  function applyEnforcement() {
    if (isLocalhost()) return;
    const status = getActiveStatus();
    if (!status.active) {
      removeLockOverlay();
      return;
    }
    if (!isYouTube()) {
      showLockOverlay(
        'Study Focus Active',
        `${location.hostname} is blocked during ${status.reason}. Only YouTube study content is allowed.`,
        true
      );
      return;
    }
    enforceYouTubeRules(status);
  }

  function syncFromStudyWidget() {
    try {
      GM_xmlhttpRequest({
        method: 'GET',
        url: SYNC_URL,
        timeout: 2500,
        onload: (resp) => {
          if (resp.status >= 200 && resp.status < 300 && resp.responseText) {
            try {
              const data = JSON.parse(resp.responseText);
              if (data && typeof data === 'object') {
                saveCachedState(data);
                applyEnforcement();
              }
            } catch (_) {}
          }
        },
      });
    } catch (_) {}
  }

  // Initial pass + live sync
  applyEnforcement();
  syncFromStudyWidget();
  setInterval(syncFromStudyWidget, 15000);
  setInterval(() => {
    if (location.href !== lastUrl) {
      lastUrl = location.href;
      applyEnforcement();
    }
  }, 500);

  window.addEventListener('yt-navigate-finish', () => {
    lastUrl = location.href;
    applyEnforcement();
  });
})();
