// ==UserScript==
// @name         Velpane Concept Mode Companion
// @namespace    https://github.com/SolvexGG/velpane
// @version      1.1.0
// @description  Syncs YouTube lecture playback with Velpane Coaching Mode for auto-skips and Active-Recall Topic Walls.
// @match        https://www.youtube.com/watch*
// @grant        none
// ==/UserScript==

(function () {
  "use strict";

  const RAW_PORT = "__VELPANE_MCP_PORT__";
  const PORT = /^\d+$/.test(RAW_PORT) ? RAW_PORT : "17421";
  const BASE = `http://127.0.0.1:${PORT}`;
  const SYNC_URL = `${BASE}/coaching/youtube-sync`;
  const WALL_ACTION_URL = `${BASE}/coaching/wall-action`;

  let connected = false;
  let pollTimer = null;
  let wallEl = null;
  let activeWallSeg = null;
  let connectBtn = null;

  function removeWall() {
    if (wallEl) {
      wallEl.remove();
      wallEl = null;
    }
    activeWallSeg = null;
  }

  function showWall(video, seg, rewindSec) {
    if (activeWallSeg && activeWallSeg.id === seg.id && wallEl) return;
    removeWall();
    activeWallSeg = seg;
    if (!video.paused) video.pause();

    const host = document.querySelector("#movie_player") || document.body;
    const overlay = document.createElement("div");
    overlay.id = "velpane-topic-wall";
    overlay.style.cssText =
      "position:absolute;inset:0;z-index:99999;background:rgba(12,16,24,0.92);" +
      "display:flex;flex-direction:column;align-items:center;justify-content:center;" +
      "color:#f8fafc;font-family:system-ui,sans-serif;text-align:center;padding:24px;";

    const kicker = document.createElement("div");
    kicker.style.cssText =
      "font-size:13px;letter-spacing:1.2px;color:#34d399;font-weight:700;margin-bottom:8px;";
    kicker.textContent = "VELPANE TOPIC WALL";

    const titleEl = document.createElement("div");
    titleEl.style.cssText =
      "font-size:22px;font-weight:800;max-width:560px;margin-bottom:10px;";
    titleEl.textContent = (seg && seg.title) ? String(seg.title) : "Segment Complete";

    const descEl = document.createElement("div");
    descEl.style.cssText =
      "font-size:14px;color:#cbd5e1;max-width:480px;margin-bottom:20px;";
    descEl.textContent =
      "Ready for a quick in-context PYQ checkpoint with your Coaching agent, or want to rewind this segment?";

    const btnRow = document.createElement("div");
    btnRow.style.cssText = "display:flex;gap:12px;";

    const rewindBtn = document.createElement("button");
    rewindBtn.type = "button";
    rewindBtn.style.cssText =
      "padding:10px 18px;border-radius:8px;border:1px solid #475569;background:#1e293b;" +
      "color:#f8fafc;font-weight:600;cursor:pointer;";
    rewindBtn.textContent = "\u21ba Rewind Segment";

    const continueBtn = document.createElement("button");
    continueBtn.type = "button";
    continueBtn.style.cssText =
      "padding:10px 18px;border-radius:8px;border:none;background:#10b981;" +
      "color:#052e16;font-weight:800;cursor:pointer;";
    continueBtn.textContent = "\u2713 Continue \u2192 PYQ Checkpoint";

    btnRow.appendChild(rewindBtn);
    btnRow.appendChild(continueBtn);
    overlay.appendChild(kicker);
    overlay.appendChild(titleEl);
    overlay.appendChild(descEl);
    overlay.appendChild(btnRow);
    host.appendChild(overlay);
    wallEl = overlay;

    rewindBtn.addEventListener("click", async () => {
      video.currentTime = Math.max(0, Number(rewindSec || 0));
      removeWall();
      video.play();
      fetch(WALL_ACTION_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "rewind", segment_id: seg.id }),
      }).catch(() => {});
    });

    continueBtn.addEventListener("click", async () => {
      await fetch(WALL_ACTION_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "clear_wall", segment_id: seg.id }),
      }).catch(() => {});
      removeWall();
      video.play();
    });
  }

  async function pollOnce() {
    if (!connected) return;
    const video = document.querySelector("video");
    if (!video) return;

    try {
      const resp = await fetch(SYNC_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: window.location.href,
          title: document.title,
          current_sec: video.currentTime || 0,
          paused: Boolean(video.paused),
        }),
      });
      if (!resp.ok) throw new Error("sync_error");
      const data = await resp.json();

      if (data.video_mismatch) {
        removeWall();
        return;
      }
      if (data.action === "skip" && typeof data.target_sec === "number") {
        video.currentTime = data.target_sec;
      } else if (data.action === "wall" && data.segment) {
        showWall(video, data.segment, data.rewind_sec);
      } else if (
        data.action === "play" &&
        activeWallSeg &&
        Array.isArray(data.cleared_ids) &&
        data.cleared_ids.includes(activeWallSeg.id)
      ) {
        removeWall();
        if (video.paused) video.play();
      }
    } catch (_err) {
      // Keep quiet on transient network errors; user can disconnect anytime.
    }
  }

  function setConnected(nextState) {
    connected = Boolean(nextState);
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    if (!connected) {
      removeWall();
      if (connectBtn) {
        connectBtn.textContent = "Connect Velpane";
        connectBtn.style.background = "rgba(15,23,42,0.88)";
        connectBtn.style.borderColor = "#34d399";
      }
      return;
    }
    if (connectBtn) {
      connectBtn.textContent = "Velpane Connected \u2713";
      connectBtn.style.background = "rgba(16,185,129,0.92)";
      connectBtn.style.color = "#052e16";
      connectBtn.style.borderColor = "#10b981";
    }
    pollOnce();
    pollTimer = setInterval(pollOnce, 800);
  }

  function mountConnectButton() {
    if (document.getElementById("velpane-connect-btn")) return;
    const btn = document.createElement("button");
    btn.id = "velpane-connect-btn";
    btn.type = "button";
    btn.textContent = "Connect Velpane";
    btn.style.cssText =
      "position:fixed;bottom:18px;right:18px;z-index:99998;padding:8px 14px;" +
      "border-radius:999px;border:1px solid #34d399;background:rgba(15,23,42,0.88);" +
      "color:#f8fafc;font-family:system-ui,sans-serif;font-size:12px;font-weight:700;" +
      "cursor:pointer;box-shadow:0 4px 12px rgba(0,0,0,0.35);";
    btn.addEventListener("click", () => {
      if (connected) {
        btn.style.color = "#f8fafc";
        setConnected(false);
      } else {
        setConnected(true);
      }
    });
    document.body.appendChild(btn);
    connectBtn = btn;
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountConnectButton);
  } else {
    mountConnectButton();
  }
})();