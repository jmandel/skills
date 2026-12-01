#!/usr/bin/env python3
"""Read-only browser-tab monitor for meeting speaker spans, raised hands, and posted chat.

Importing this module does no I/O. All browser access is strictly read-only on
the caller's assigned tab via cdp.py: no clicks, focus changes, navigation,
media toggles, or visible DOM mutations. Speaker spans are discussion-attribution
context only, never an authoritative vote or mover/seconder record.
"""
import argparse
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import re
import signal
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

TRACKER_VERSION = 2
MAX_SEEN_CHAT_KEYS = 5000
MAX_COALESCE_GAP_SECONDS = 15.0
UNATTRIBUTED_REMOTE_LABEL = "[Remote / unattributed]"
_TRANSCRIPT_LINE_RE = re.compile(r"^\[([^\]]+)\]\s+\[([^\]]+)\]\s+(.*)$")
_TRANSCRIPT_HEADER_RE = re.compile(r"^Voxtral live transcript started\s+(\S+)")
_BARE_URL_RE = re.compile(r"https?://[^\s<>()\[\]\"']+")
PLATFORMS = {
    "teams": {
        "default_origin": "https://teams.microsoft.com",
    },
}


class GuardError(RuntimeError):
    pass


def utcnow_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def ms_to_iso(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return dt.datetime.fromtimestamp(value / 1000.0, tz=dt.timezone.utc).isoformat()


def validate_config(host, tab, platform="teams", origin=None):
    if not host or not str(host).strip():
        raise GuardError("An explicit CDP host (e.g. localhost:9334) is required.")
    if not tab or not str(tab).strip():
        raise GuardError("An explicit assigned browser tab ID is required.")
    platform_key = str(platform or "").strip().lower()
    if platform_key not in PLATFORMS:
        supported = ", ".join(sorted(PLATFORMS))
        raise GuardError(f"Unsupported platform {platform!r}; supported: {supported}.")
    target_origin = origin if origin is not None else PLATFORMS[platform_key]["default_origin"]
    parsed = urlparse(str(target_origin))
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise GuardError("Origin must be an HTTPS origin without a path, query, fragment, or credentials.")
    return {
        "host": str(host).strip(),
        "tab": str(tab).strip(),
        "platform": platform_key,
        "origin": str(target_origin).rstrip("/"),
    }


def atomic_text(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_json(path, value):
    atomic_text(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def append_jsonl(path, records):
    if not records:
        return 0
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("a", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        stream.flush()
    return len(records)


def chat_message_key(message):
    msg_id = str(message.get("id") or "").strip()
    if msg_id:
        return "id:" + msg_id
    payload = {
        "author": str(message.get("author") or "").strip(),
        "timestamp": str(message.get("timestamp") or "").strip(),
        "text": str(message.get("text") or "").strip(),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return "content:" + digest


def _normalize_speaker_event(event, captured_at, platform):
    record = dict(event)
    record.setdefault("platform", platform)
    record["captured_at"] = captured_at
    if "start_ms" in record and "start_iso" not in record:
        record["start_iso"] = ms_to_iso(record["start_ms"])
    if "end_ms" in record and "end_iso" not in record:
        record["end_iso"] = ms_to_iso(record["end_ms"])
    return record


def _raised_hand_signature(raised_hands):
    keys = []
    for item in raised_hands or []:
        if isinstance(item, dict):
            keys.append(str(item.get("id") or item.get("name") or ""))
        else:
            keys.append(str(item))
    return sorted(k for k in keys if k)


def _normalize_links(links):
    normalized = []
    seen = set()
    for item in links or []:
        if not isinstance(item, dict):
            continue
        raw_href = str(item.get("href") or "").strip()
        if not raw_href:
            continue
        parsed = urlparse(raw_href)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        if raw_href in seen:
            continue
        seen.add(raw_href)
        text = str(item.get("text") or "").strip() or raw_href
        normalized.append({"text": text, "href": raw_href})
    return normalized


def _normalize_person_map(items):
    mapping = {}
    for item in items or []:
        if isinstance(item, dict):
            pid = str(item.get("id") or "").strip() or None
            name = str(item.get("name") or item.get("displayName") or "").strip() or pid
            source = str(item.get("source") or "").strip() or None
        else:
            pid = None
            name = str(item or "").strip() or None
            source = None
        key = pid or name
        if not key or not name:
            continue
        mapping[key] = {"id": pid, "name": name, "source": source}
    return mapping


_TRACKER_JS_TEMPLATE = r"""(() => {
  const cfg = CONFIG_JSON;
  const TRACKER_VERSION = VERSION_INT;
  const MAX_EVENTS = MAX_EVENTS_INT;
  const here = new URL(location.href);
  if (here.origin !== cfg.origin) {
    throw new Error('Assigned tab origin mismatch: expected ' + cfg.origin + ', got ' + here.origin);
  }

  const cleanText = (val) => String(val == null ? '' : val).replace(/[\ufeff\u200b]/g, '').replace(/\s+/g, ' ').trim();

  const isCallApi = (obj) => {
    if (!obj || typeof obj !== 'object') return false;
    return (
      typeof obj.onDominantSpeakerInfoChanged === 'function' ||
      typeof obj.dominantSpeakerInfo === 'function' ||
      typeof obj.participants === 'function'
    );
  };

  // Use React Fiber strictly once to locate the stable activeCallApi service
  // object; never read fast-changing booleans (e.g. isSpeaking) from fibers.
  const findCallApi = () => {
    if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return null;
    const el = document.querySelector('[data-tid="stage-layouts-renderer"]');
    if (!el) return null;
    const fiberKey = Object.keys(el).find(
      (k) => k.startsWith('__reactFiber$') || k.startsWith('__reactInternalInstance$')
    );
    if (!fiberKey) return null;
    let fiber = el[fiberKey];
    for (let depth = 0; fiber && depth < 60; depth++, fiber = fiber.return) {
      const props = fiber.memoizedProps;
      if (props && typeof props === 'object') {
        if (isCallApi(props.activeCallApi)) return props.activeCallApi;
        if (isCallApi(props.callApi)) return props.callApi;
        if (props.call && isCallApi(props.call.activeCallApi)) return props.call.activeCallApi;
        for (const key of Object.keys(props)) {
          if (key === 'children') continue;
          const val = props[key];
          if (isCallApi(val)) return val;
        }
      }
      let state = fiber.memoizedState;
      for (let s = 0; state && s < 30; s++, state = state.next) {
        const val = state.memoizedState;
        if (isCallApi(val)) return val;
        if (val && typeof val === 'object') {
          if (isCallApi(val.activeCallApi)) return val.activeCallApi;
          if (isCallApi(val.current)) return val.current;
        }
      }
    }
    return null;
  };

  const toParticipantList = (raw) => {
    if (!raw) return [];
    if (Array.isArray(raw)) return raw;
    if (typeof raw.values === 'function') return Array.from(raw.values());
    if (Array.isArray(raw.participants)) return raw.participants;
    if (typeof raw === 'object') return Object.values(raw);
    return [];
  };

  const readRoster = (callApi) => {
    const idToName = new Map();
    const raised = [];
    const seenRaised = new Set();
    let rosterCount = null;
    let participants = null;
    if (callApi && typeof callApi.participants === 'function') {
      try {
        const list = toParticipantList(callApi.participants());
        rosterCount = list.length;
        participants = [];
        const seenParticipants = new Set();
        for (const p of list) {
          if (!p || typeof p !== 'object') continue;
          const id = cleanText(p.mri || p.id || p.participantId || p.userId || (p.identity && p.identity.id) || '') || null;
          const name = cleanText(p.displayName || p.name || (p.identity && p.identity.displayName) || (p.user && p.user.displayName) || '') || null;
          if (id && name) idToName.set(id, name);
          const pKey = id || name;
          if (pKey && !seenParticipants.has(pKey)) {
            seenParticipants.add(pKey);
            participants.push({ id, name: name || id, source: 'activeCallApi' });
          }
          const hand = Boolean(
            p.isHandRaised ||
            p.raisedHand ||
            (p.raisedHandState && p.raisedHandState !== 'None' && p.raisedHandState !== 0) ||
            (p.handRaisedState && p.handRaisedState !== 'None' && p.handRaisedState !== 0)
          );
          if (hand) {
            const key = id || name || 'unknown';
            if (!seenRaised.has(key)) {
              seenRaised.add(key);
              raised.push({ id, name: name || id, source: 'activeCallApi' });
            }
          }
        }
        participants.sort((a, b) => (a.name || '').localeCompare(b.name || '') || (a.id || '').localeCompare(b.id || ''));
      } catch (_) {}
    }
    if (typeof document !== 'undefined' && typeof document.querySelectorAll === 'function') {
      const badges = document.querySelectorAll('[data-tid="raised-hand-icon"], [data-tid*="hand-raised"]');
      for (const badge of badges) {
        const tile = typeof badge.closest === 'function' ? badge.closest('[data-stream-type]') : null;
        if (!tile) continue;
        const nameEl = typeof tile.querySelector === 'function'
          ? tile.querySelector('[data-tid="roster-display-name"], [data-tid="participant-name"], [data-cid="roster-participant-name"], [data-tid*="display-name"], [data-tid="video-tile-name"]')
          : null;
        const name = cleanText((nameEl && nameEl.textContent) || tile.getAttribute?.('aria-label') || '');
        const key = name || cleanText(tile.getAttribute?.('data-cid') || tile.getAttribute?.('data-tid') || '');
        if (key && !seenRaised.has(key)) {
          seenRaised.add(key);
          raised.push({ id: null, name: name || key, source: 'dom_tile' });
        }
      }
    }
    return { idToName, raised, rosterCount, participants };
  };

  const resolveDominant = (info, idToName) => {
    if (!info) return null;
    let candidate = info;
    if (typeof info === 'object') {
      if (info.dominantSpeaker !== undefined) candidate = info.dominantSpeaker;
      else if (info.activeSpeaker !== undefined) candidate = info.activeSpeaker;
      else if (Array.isArray(info.speakerList)) candidate = info.speakerList.length ? info.speakerList[0] : null;
      else if (Array.isArray(info.speakers)) candidate = info.speakers.length ? info.speakers[0] : null;
    }
    if (!candidate) return null;
    if (typeof candidate === 'string') {
      const id = cleanText(candidate);
      if (!id) return null;
      return { id, name: idToName.get(id) || id };
    }
    if (typeof candidate === 'object') {
      const id = cleanText(candidate.mri || candidate.id || candidate.participantId || candidate.userId || '') || null;
      const name = cleanText(candidate.displayName || candidate.name || '') || (id ? idToName.get(id) : null) || id || null;
      if (!id && !name) return null;
      return { id, name };
    }
    return null;
  };

  const readTileInfo = (outlineEl) => {
    const tile = typeof outlineEl.closest === 'function' ? outlineEl.closest('[data-stream-type]') : null;
    const streamType = tile && typeof tile.getAttribute === 'function' ? (tile.getAttribute('data-stream-type') || null) : null;
    let speaker = null;
    if (tile && typeof tile.querySelector === 'function') {
      const nameEl = tile.querySelector(
        '[data-tid="roster-display-name"], [data-tid="participant-name"], [data-cid="roster-participant-name"], [data-tid*="display-name"], [data-tid="video-tile-name"]'
      );
      if (nameEl) speaker = cleanText(nameEl.textContent);
      if (!speaker && typeof tile.getAttribute === 'function') {
        speaker = cleanText(tile.getAttribute('aria-label') || tile.getAttribute('title') || '');
      }
    }
    const tileKey =
      (tile && typeof tile.getAttribute === 'function' && (tile.getAttribute('data-cid') || tile.getAttribute('data-tid') || tile.getAttribute('id'))) ||
      speaker ||
      'unknown-tile';
    return { key: tileKey, speaker: speaker || tileKey, stream_type: streamType };
  };

  const isComposeNode = (node) => {
    if (!node || typeof node !== 'object') return false;
    const sel = '[contenteditable="true"], [role="textbox"], [data-tid*="compose"], [data-tid*="ckeditor"], textarea, input';
    if (typeof node.matches === 'function' && node.matches(sel)) return true;
    if (typeof node.closest === 'function' && node.closest(sel)) return true;
    return false;
  };

  const extractLinks = (container) => {
    if (!container || typeof container.querySelectorAll !== 'function') return [];
    const anchors = Array.from(container.querySelectorAll('a[href], a'));
    const links = [];
    const seen = new Set();
    for (const a of anchors) {
      if (!a || isComposeNode(a)) continue;
      const rawHref = cleanText(a.getAttribute?.('href') || a.href || '');
      if (!rawHref) continue;
      let href = null;
      try {
        const parsed = new URL(rawHref);
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
          href = parsed.href;
        }
      } catch (_) {}
      if (!href || seen.has(href)) continue;
      seen.add(href);
      const linkText = cleanText(a.textContent) || href;
      links.push({ text: linkText, href });
    }
    return links;
  };

  // Use textContent (not innerText) so posted messages and link labels are still
  // readable even when the chat sidebar is collapsed or hidden.
  const readPostedChat = () => {
    if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return [];
    const runway = document.querySelector('[data-tid="message-pane-list-runway"]');
    if (!runway) return [];
    let items = [];
    if (typeof runway.querySelectorAll === 'function') {
      items = Array.from(runway.querySelectorAll('[data-tid="chat-pane-item"], [data-tid="message-pane-item"], [role="listitem"]'));
    }
    if (!items.length && runway.children) {
      items = Array.from(runway.children);
    }
    const messages = [];
    let lastAuthor = null;
    for (const item of items) {
      if (!item || isComposeNode(item)) continue;
      if (typeof item.querySelector === 'function' && item.querySelector('[contenteditable="true"], [role="textbox"], [data-tid*="ckeditor"], textarea, input')) {
        continue;
      }
      const authorEl = typeof item.querySelector === 'function'
        ? item.querySelector('[data-tid="message-author-name"], [data-tid="chat-pane-author-name"], [data-cid="message-author"]')
        : null;
      const author = cleanText(authorEl ? authorEl.textContent : '') || lastAuthor || null;
      if (authorEl && author) lastAuthor = author;
      const timeEl = typeof item.querySelector === 'function'
        ? item.querySelector('time, [data-tid="message-timestamp"]')
        : null;
      const timestamp = cleanText(timeEl ? (timeEl.getAttribute?.('datetime') || timeEl.textContent) : '') || null;
      const bodyEl = typeof item.querySelector === 'function'
        ? item.querySelector('[data-tid="message-body-content"], [data-tid="chat-pane-message"]')
        : null;
      const text = cleanText(bodyEl ? bodyEl.textContent : item.textContent);
      if (!text) continue;
      const links = extractLinks(bodyEl || item);
      const id = cleanText(
        item.getAttribute?.('data-mid') ||
        item.getAttribute?.('data-message-id') ||
        item.getAttribute?.('id') ||
        bodyEl?.getAttribute?.('id') ||
        ''
      ) || null;
      messages.push({ id, author, timestamp, text, links });
    }
    return messages;
  };

  const createTracker = () => {
    let active = true;
    let events = [];
    let droppedEvents = 0;
    let currentDominant = null;
    const activeTiles = new Map();
    let callApi = null;
    let dominantSub = null;
    let dominantCb = null;
    let observer = null;

    const pushEvent = (evt) => {
      if (events.length >= MAX_EVENTS) {
        events.shift();
        droppedEvents += 1;
      }
      events.push(evt);
    };

    const updateDominant = (info, nowMs, idToName) => {
      const next = resolveDominant(info, idToName);
      const nextKey = next ? (next.id || next.name) : null;
      const curKey = currentDominant ? (currentDominant.id || currentDominant.name) : null;
      if (nextKey === curKey) return;
      if (currentDominant) {
        pushEvent({
          type: 'dominant_span',
          source: 'activeCallApi',
          speaker_id: currentDominant.id,
          speaker: currentDominant.name,
          start_ms: currentDominant.start_ms,
          end_ms: nowMs,
          duration_ms: Math.max(0, nowMs - currentDominant.start_ms),
        });
      }
      if (next) {
        currentDominant = { id: next.id, name: next.name, start_ms: nowMs };
        pushEvent({
          type: 'dominant_start',
          source: 'activeCallApi',
          speaker_id: next.id,
          speaker: next.name,
          start_ms: nowMs,
        });
      } else {
        currentDominant = null;
      }
    };

    const syncTiles = (nowMs) => {
      if (typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return;
      const outlines = document.querySelectorAll('[data-tid="voice-level-stream-outline"]');
      const current = new Map();
      for (const el of outlines) {
        if (el.classList && el.classList.contains('vdi-frame-occlusion')) {
          const info = readTileInfo(el);
          current.set(info.key, info);
        }
      }
      for (const [key, prev] of Array.from(activeTiles.entries())) {
        if (!current.has(key)) {
          activeTiles.delete(key);
          pushEvent({
            type: 'tile_span',
            source: 'dom_outline',
            tile_key: prev.key,
            speaker: prev.speaker,
            stream_type: prev.stream_type,
            start_ms: prev.start_ms,
            end_ms: nowMs,
            duration_ms: Math.max(0, nowMs - prev.start_ms),
          });
        }
      }
      for (const [key, info] of current.entries()) {
        if (!activeTiles.has(key)) {
          activeTiles.set(key, { ...info, start_ms: nowMs });
          pushEvent({
            type: 'tile_start',
            source: 'dom_outline',
            tile_key: info.key,
            speaker: info.speaker,
            stream_type: info.stream_type,
            start_ms: nowMs,
          });
        }
      }
    };

    const ensureCallApiAttached = (nowMs) => {
      if (callApi) return;
      const found = findCallApi();
      if (!found) return;
      callApi = found;
      const { idToName } = readRoster(callApi);
      if (typeof callApi.onDominantSpeakerInfoChanged === 'function') {
        dominantCb = (info) => {
          if (!active) return;
          const roster = readRoster(callApi);
          updateDominant(info, Date.now(), roster.idToName);
        };
        try {
          dominantSub = callApi.onDominantSpeakerInfoChanged(dominantCb);
        } catch (_) {
          dominantSub = null;
        }
      }
      if (typeof callApi.dominantSpeakerInfo === 'function') {
        try {
          updateDominant(callApi.dominantSpeakerInfo(), nowMs, idToName);
        } catch (_) {}
      }
    };

    const nodeTouchesOutline = (node) => {
      if (!node || typeof node !== 'object') return false;
      if (typeof node.getAttribute === 'function') {
        if (node.getAttribute('data-tid') === 'voice-level-stream-outline') return true;
        if (node.getAttribute('data-stream-type') != null) return true;
      }
      if (typeof node.querySelector === 'function') {
        return Boolean(node.querySelector('[data-tid="voice-level-stream-outline"]'));
      }
      return false;
    };

    if (typeof MutationObserver === 'function' && typeof document !== 'undefined') {
      const root = document.body || document.documentElement;
      if (root) {
        observer = new MutationObserver((records) => {
          if (!active) return;
          let relevant = false;
          for (const rec of records) {
            if (rec.type === 'attributes') {
              if (rec.target && typeof rec.target.getAttribute === 'function' &&
                  rec.target.getAttribute('data-tid') === 'voice-level-stream-outline') {
                relevant = true;
                break;
              }
            } else if (rec.type === 'childList') {
              for (const n of rec.addedNodes || []) {
                if (nodeTouchesOutline(n)) { relevant = true; break; }
              }
              if (relevant) break;
              for (const n of rec.removedNodes || []) {
                if (nodeTouchesOutline(n)) { relevant = true; break; }
              }
              if (relevant) break;
            }
          }
          if (relevant) syncTiles(Date.now());
        });
        observer.observe(root, {
          subtree: true,
          childList: true,
          attributes: true,
          attributeFilter: ['class'],
        });
      }
    }

    const initNow = Date.now();
    ensureCallApiAttached(initNow);
    syncTiles(initNow);

    const tracker = {
      version: TRACKER_VERSION,
      platform: cfg.platform,
      get active() { return active; },
      drain() {
        const nowMs = Date.now();
        ensureCallApiAttached(nowMs);
        const roster = readRoster(callApi);
        if (callApi && typeof callApi.dominantSpeakerInfo === 'function') {
          try {
            updateDominant(callApi.dominantSpeakerInfo(), nowMs, roster.idToName);
          } catch (_) {}
        }
        syncTiles(nowMs);
        const drained = events;
        const dropped = droppedEvents;
        events = [];
        droppedEvents = 0;
        return {
          ok: true,
          version: TRACKER_VERSION,
          platform: cfg.platform,
          origin: here.origin,
          url: location.href,
          captured_at_ms: nowMs,
          has_call_api: Boolean(callApi),
          active_dominant: currentDominant ? { ...currentDominant } : null,
          active_tiles: Array.from(activeTiles.values()),
          events: drained,
          dropped_events: dropped,
          chat_messages: readPostedChat(),
          raised_hands: roster.raised,
          roster_count: roster.rosterCount,
          participants: roster.participants,
        };
      },
      stop() {
        if (!active) {
          return { ok: true, stopped: true, already_stopped: true, remaining_events: [] };
        }
        active = false;
        const nowMs = Date.now();
        try {
          if (observer) observer.disconnect();
        } catch (_) {}
        observer = null;
        try {
          if (typeof dominantSub === 'function') dominantSub();
          else if (dominantSub && typeof dominantSub.dispose === 'function') dominantSub.dispose();
          else if (dominantSub && typeof dominantSub.unsubscribe === 'function') dominantSub.unsubscribe();
          else if (dominantSub && typeof dominantSub.off === 'function') dominantSub.off();
          else if (callApi && typeof callApi.offDominantSpeakerInfoChanged === 'function' && dominantCb) {
            callApi.offDominantSpeakerInfoChanged(dominantCb);
          }
        } catch (_) {}
        dominantSub = null;
        dominantCb = null;
        if (currentDominant) {
          pushEvent({
            type: 'dominant_span',
            source: 'activeCallApi',
            speaker_id: currentDominant.id,
            speaker: currentDominant.name,
            start_ms: currentDominant.start_ms,
            end_ms: nowMs,
            duration_ms: Math.max(0, nowMs - currentDominant.start_ms),
          });
          currentDominant = null;
        }
        for (const prev of activeTiles.values()) {
          pushEvent({
            type: 'tile_span',
            source: 'dom_outline',
            tile_key: prev.key,
            speaker: prev.speaker,
            stream_type: prev.stream_type,
            start_ms: prev.start_ms,
            end_ms: nowMs,
            duration_ms: Math.max(0, nowMs - prev.start_ms),
          });
        }
        activeTiles.clear();
        const remaining = events;
        events = [];
        droppedEvents = 0;
        if (window.__meetingDomTracker === tracker) {
          delete window.__meetingDomTracker;
        }
        return { ok: true, stopped: true, already_stopped: false, remaining_events: remaining };
      },
    };
    return tracker;
  };

  let api = window.__meetingDomTracker;
  if (!api || !api.active || api.version !== TRACKER_VERSION || api.platform !== cfg.platform) {
    if (api && typeof api.stop === 'function') {
      try { api.stop(); } catch (_) {}
    }
    api = createTracker();
    window.__meetingDomTracker = api;
  }
  return api.drain();
})()"""


_STOP_JS_TEMPLATE = r"""(() => {
  const cfg = CONFIG_JSON;
  const here = new URL(location.href);
  if (here.origin !== cfg.origin) {
    throw new Error('Assigned tab origin mismatch: expected ' + cfg.origin + ', got ' + here.origin);
  }
  const tracker = window.__meetingDomTracker;
  if (!tracker || typeof tracker.stop !== 'function') {
    return { ok: true, stopped: true, already_stopped: true, remaining_events: [] };
  }
  return tracker.stop();
})()"""


def build_install_and_drain_js(config, max_events=2000):
    if not isinstance(max_events, int) or max_events <= 0:
        raise GuardError("max_events must be a positive integer.")
    payload = {"platform": config["platform"], "origin": config["origin"]}
    return (
        _TRACKER_JS_TEMPLATE
        .replace("CONFIG_JSON", json.dumps(payload))
        .replace("VERSION_INT", str(TRACKER_VERSION))
        .replace("MAX_EVENTS_INT", str(max_events))
    )


def build_stop_js(config):
    payload = {"platform": config["platform"], "origin": config["origin"]}
    return _STOP_JS_TEMPLATE.replace("CONFIG_JSON", json.dumps(payload))


def _cdp_eval(config, expression):
    script_dir = str(Path(__file__).resolve().parent)
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    from cdp import CDP

    with CDP(config["tab"], host=config["host"]) as client:
        return client.eval(expression)


def _load_state(state_path):
    if not state_path.exists():
        return {
            "version": 2,
            "seen_chat_keys": [],
            "last_raised_hands": None,
            "last_raised_hands_map": None,
            "last_roster_count": None,
            "last_roster_participants": None,
        }
    return json.loads(state_path.read_text(encoding="utf-8"))


def _load_roster_file(roster_path):
    if not roster_path.exists():
        return {"version": 1, "attendees": [], "current_attendees": [], "participants": {}}
    try:
        data = json.loads(roster_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "attendees": [], "current_attendees": [], "participants": {}}


def _with_dir_lock(output_dir):
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_file = (directory / ".monitor.lock").open("a", encoding="utf-8")
    fcntl.flock(lock_file, fcntl.LOCK_EX)
    return lock_file


def poll_once(config, output_dir, max_events=2000, evaluator=_cdp_eval):
    expression = build_install_and_drain_js(config, max_events=max_events)
    raw = evaluator(config, expression)
    if not isinstance(raw, dict) or not raw.get("ok"):
        raise GuardError(f"Unexpected response from browser tracker: {raw!r}")

    directory = Path(output_dir)
    speakers_path = directory / "speakers.jsonl"
    chat_path = directory / "chat.jsonl"
    hands_path = directory / "hands.jsonl"
    roster_events_path = directory / "roster_events.jsonl"
    roster_path = directory / "roster.json"
    state_path = directory / "state.json"
    captured_at = ms_to_iso(raw.get("captured_at_ms")) or utcnow_iso()

    lock_file = _with_dir_lock(directory)
    try:
        state = _load_state(state_path)
        seen_list = list(state.get("seen_chat_keys") or [])
        seen_set = set(seen_list)

        events = [
            _normalize_speaker_event(evt, captured_at, config["platform"])
            for evt in (raw.get("events") or [])
        ]
        new_chat = []
        for msg in raw.get("chat_messages") or []:
            key = chat_message_key(msg)
            if key in seen_set:
                continue
            seen_set.add(key)
            seen_list.append(key)
            new_chat.append({
                "key": key,
                "id": msg.get("id"),
                "author": msg.get("author"),
                "timestamp": msg.get("timestamp"),
                "text": msg.get("text"),
                "links": _normalize_links(msg.get("links")),
                "observed_at": captured_at,
                "platform": config["platform"],
            })

        if len(seen_list) > MAX_SEEN_CHAT_KEYS:
            seen_list = seen_list[-MAX_SEEN_CHAT_KEYS:]

        raised_hands = raw.get("raised_hands") or []
        raised_sig = _raised_hand_signature(raised_hands)
        prev_raised = state.get("last_raised_hands")
        raised_changed = prev_raised is not None and raised_sig != prev_raised

        prev_raised_map = state.get("last_raised_hands_map")
        if not isinstance(prev_raised_map, dict):
            if prev_raised is not None:
                prev_raised_map = {k: {"id": k, "name": k, "source": None} for k in prev_raised}
            else:
                prev_raised_map = {}
        cur_raised_map = _normalize_person_map(raised_hands)
        hand_events = []
        for key in sorted(set(cur_raised_map) - set(prev_raised_map), key=lambda k: (cur_raised_map[k]["name"].lower(), k)):
            entry = cur_raised_map[key]
            hand_events.append({
                "type": "hand_raised",
                "timestamp": captured_at,
                "participant": entry["name"],
                "participant_id": entry["id"],
                "source": entry["source"],
                "platform": config["platform"],
            })
        for key in sorted(set(prev_raised_map) - set(cur_raised_map), key=lambda k: (prev_raised_map[k]["name"].lower(), k)):
            entry = prev_raised_map[key]
            hand_events.append({
                "type": "hand_lowered",
                "timestamp": captured_at,
                "participant": entry["name"],
                "participant_id": entry["id"],
                "source": entry["source"],
                "platform": config["platform"],
            })

        raw_participants = raw.get("participants")
        prev_roster_map = state.get("last_roster_participants")
        next_roster_map = prev_roster_map
        roster_events = []
        roster_diff_events = []
        if raw_participants is not None:
            cur_roster_map = _normalize_person_map(raw_participants)
            if not isinstance(prev_roster_map, dict):
                present_names = sorted(
                    {entry["name"] for entry in cur_roster_map.values() if entry.get("name")},
                    key=str.lower,
                )
                roster_events.append({
                    "type": "present",
                    "timestamp": captured_at,
                    "participants": present_names,
                    "count": len(present_names),
                    "platform": config["platform"],
                })
            else:
                for key in sorted(set(cur_roster_map) - set(prev_roster_map), key=lambda k: (cur_roster_map[k]["name"].lower(), k)):
                    entry = cur_roster_map[key]
                    evt = {
                        "type": "joined",
                        "timestamp": captured_at,
                        "participant": entry["name"],
                        "participant_id": entry["id"],
                        "source": entry["source"],
                        "platform": config["platform"],
                    }
                    roster_events.append(evt)
                    roster_diff_events.append(evt)
                for key in sorted(set(prev_roster_map) - set(cur_roster_map), key=lambda k: (prev_roster_map[k]["name"].lower(), k)):
                    entry = prev_roster_map[key]
                    evt = {
                        "type": "left",
                        "timestamp": captured_at,
                        "participant": entry["name"],
                        "participant_id": entry["id"],
                        "source": entry["source"],
                        "platform": config["platform"],
                    }
                    roster_events.append(evt)
                    roster_diff_events.append(evt)

            roster_data = _load_roster_file(roster_path)
            existing_participants = dict(roster_data.get("participants") or {})
            for name, meta in list(existing_participants.items()):
                if isinstance(meta, dict):
                    updated_meta = dict(meta)
                    updated_meta["present"] = False
                    existing_participants[name] = updated_meta
            current_names = set()
            for entry in cur_roster_map.values():
                name = entry["name"]
                current_names.add(name)
                prior = existing_participants.get(name) if isinstance(existing_participants.get(name), dict) else {}
                existing_participants[name] = {
                    "id": entry["id"] or prior.get("id"),
                    "name": name,
                    "first_seen": prior.get("first_seen") or captured_at,
                    "last_seen": captured_at,
                    "present": True,
                }
            all_attendees = sorted(
                set(roster_data.get("attendees") or []) | set(existing_participants.keys()),
                key=str.lower,
            )
            current_sorted = sorted(current_names, key=str.lower)
            atomic_json(roster_path, {
                "version": 1,
                "platform": config["platform"],
                "updated_at": captured_at,
                "current_count": len(current_sorted),
                "current_attendees": current_sorted,
                "attendees": all_attendees,
                "participants": {name: existing_participants[name] for name in sorted(existing_participants, key=str.lower)},
            })
            next_roster_map = cur_roster_map

        append_jsonl(speakers_path, events)
        append_jsonl(chat_path, new_chat)
        append_jsonl(hands_path, hand_events)
        append_jsonl(roster_events_path, roster_events)

        atomic_json(state_path, {
            "version": 2,
            "platform": config["platform"],
            "origin": config["origin"],
            "tab": config["tab"],
            "last_poll_at": captured_at,
            "seen_chat_keys": seen_list,
            "last_raised_hands": raised_sig,
            "last_raised_hands_map": cur_raised_map,
            "last_roster_count": raw.get("roster_count"),
            "last_roster_participants": next_roster_map,
        })
    finally:
        lock_file.close()

    roster_changed = bool(roster_diff_events)
    updated = bool(events or new_chat or raised_changed or roster_changed)
    return {
        "ok": True,
        "platform": config["platform"],
        "origin": raw.get("origin", config["origin"]),
        "captured_at": captured_at,
        "has_call_api": bool(raw.get("has_call_api")),
        "updated": updated,
        "events_added": len(events),
        "chat_added": len(new_chat),
        "hands_added": len(hand_events),
        "roster_events_added": len(roster_events),
        "dropped_events": int(raw.get("dropped_events") or 0),
        "raised_hands_changed": raised_changed,
        "roster_changed": roster_changed,
        "active_dominant": raw.get("active_dominant"),
        "active_tiles": raw.get("active_tiles") or [],
        "events": events,
        "new_chat": new_chat,
        "hand_events": hand_events,
        "roster_events": roster_events,
        "raised_hands": raised_hands,
        "roster_count": raw.get("roster_count"),
        "participants": raw_participants,
        "speakers_file": str(speakers_path),
        "chat_file": str(chat_path),
        "hands_file": str(hands_path),
        "roster_events_file": str(roster_events_path),
        "roster_file": str(roster_path),
    }


def poll_loop(config, output_dir, max_wait=0.0, interval=2.0, max_events=2000, evaluator=_cdp_eval, sleeper=time.sleep):
    if max_wait < 0:
        raise GuardError("--max-wait must be >= 0.")
    if interval <= 0:
        raise GuardError("--interval must be > 0.")

    stop_requested = False

    def _on_signal(_signum, _frame):
        nonlocal stop_requested
        stop_requested = True

    prev_int = signal.getsignal(signal.SIGINT)
    prev_term = signal.getsignal(signal.SIGTERM)
    if max_wait > 0:
        signal.signal(signal.SIGINT, _on_signal)
        signal.signal(signal.SIGTERM, _on_signal)
    try:
        deadline = time.monotonic() + max_wait
        while True:
            result = poll_once(config, output_dir, max_events=max_events, evaluator=evaluator)
            remaining = deadline - time.monotonic()
            if result["updated"] or max_wait <= 0 or remaining <= 0 or stop_requested:
                return result
            sleeper(min(interval, remaining))
            if stop_requested:
                return result
    finally:
        if max_wait > 0:
            signal.signal(signal.SIGINT, prev_int)
            signal.signal(signal.SIGTERM, prev_term)


def stop_tracker(config, output_dir=None, evaluator=_cdp_eval):
    expression = build_stop_js(config)
    raw = evaluator(config, expression)
    if not isinstance(raw, dict) or not raw.get("ok"):
        raise GuardError(f"Unexpected response while stopping tracker: {raw!r}")

    captured_at = utcnow_iso()
    remaining = [
        _normalize_speaker_event(evt, captured_at, config["platform"])
        for evt in (raw.get("remaining_events") or [])
    ]
    speakers_file = None
    if output_dir and remaining:
        directory = Path(output_dir)
        speakers_path = directory / "speakers.jsonl"
        lock_file = _with_dir_lock(directory)
        try:
            append_jsonl(speakers_path, remaining)
        finally:
            lock_file.close()
        speakers_file = str(speakers_path)

    result = {
        "ok": True,
        "platform": config["platform"],
        "origin": config["origin"],
        "stopped": bool(raw.get("stopped")),
        "already_stopped": bool(raw.get("already_stopped")),
        "remaining_events_flushed": len(remaining),
        "remaining_events": remaining,
    }
    if speakers_file:
        result["speakers_file"] = speakers_file
    return result


def _parse_iso_dt(value):
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def _read_jsonl(path):
    path = Path(path)
    if not path.is_file():
        return []
    records = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            records.append(item)
    return records


def _extract_bare_urls(text):
    links = []
    seen = set()
    for match in _BARE_URL_RE.finditer(text or ""):
        href = match.group(0).rstrip(".,;:!?)")
        parsed = urlparse(href)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        if href in seen:
            continue
        seen.add(href)
        links.append({"text": href, "href": href})
    return links


def _format_timezone(ref_dt, tz):
    local_dt = ref_dt.astimezone(tz)
    offset = local_dt.utcoffset()
    if offset is None or offset == dt.timedelta(0):
        return "UTC"
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    hours, minutes = divmod(abs(total_minutes), 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def _format_duration(start_dt, end_dt):
    total_seconds = max(0, int(round((end_dt - start_dt).total_seconds())))
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


def _escape_md_cell(value):
    return " ".join(str(value or "").splitlines()).replace("|", "\\|").strip()


def _format_md_link(link):
    href = link["href"]
    text = link.get("text") or href
    if text == href:
        return f"<{href}>"
    safe_text = text.replace("[", "\\[").replace("]", "\\]")
    return f"[{safe_text}]({href})"


def _join_fragment(existing, fragment):
    if not existing:
        return fragment
    if not fragment:
        return existing
    if fragment[0] in ",.;:?!'\"”’)]}":
        return existing + fragment
    return existing + " " + fragment


def _parse_transcript_file(transcript_path):
    entries = []
    header_dt = None
    path = Path(transcript_path)
    if not path.is_file():
        return entries, header_dt
    for idx, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        line = raw_line.strip()
        if not line:
            continue
        if header_dt is None:
            hdr = _TRANSCRIPT_HEADER_RE.match(line)
            if hdr:
                header_dt = _parse_iso_dt(hdr.group(1))
                continue
        match = _TRANSCRIPT_LINE_RE.match(line)
        if not match:
            continue
        ts = _parse_iso_dt(match.group(1))
        if ts is None:
            continue
        source = match.group(2).strip().lower()
        text = match.group(3).strip()
        if not text:
            continue
        entries.append({
            "dt": ts,
            "epoch": ts.timestamp(),
            "source": source,
            "text": text,
            "index": idx,
        })
    return entries, header_dt


def _load_speaker_spans(speakers_path):
    dominant_spans = []
    tile_spans = []
    for rec in _read_jsonl(speakers_path):
        kind = rec.get("type")
        if kind not in ("dominant_span", "tile_span"):
            continue
        speaker = str(rec.get("speaker") or "").strip()
        if not speaker:
            continue
        start_dt = _parse_iso_dt(rec.get("start_iso"))
        if start_dt is None and isinstance(rec.get("start_ms"), (int, float)) and not isinstance(rec.get("start_ms"), bool):
            start_dt = dt.datetime.fromtimestamp(rec["start_ms"] / 1000.0, tz=dt.timezone.utc)
        end_dt = _parse_iso_dt(rec.get("end_iso"))
        if end_dt is None and isinstance(rec.get("end_ms"), (int, float)) and not isinstance(rec.get("end_ms"), bool):
            end_dt = dt.datetime.fromtimestamp(rec["end_ms"] / 1000.0, tz=dt.timezone.utc)
        if start_dt is None or end_dt is None:
            continue
        start_epoch = start_dt.timestamp()
        end_epoch = max(start_epoch, end_dt.timestamp())
        span = {
            "type": kind,
            "speaker": speaker,
            "start": start_epoch,
            "end": end_epoch,
            "start_dt": start_dt,
            "end_dt": end_dt,
        }
        if kind == "dominant_span":
            dominant_spans.append(span)
        else:
            tile_spans.append(span)
    return dominant_spans, tile_spans


def _match_span(spans, est, win_start, win_end):
    containing = [s for s in spans if s["start"] <= est <= s["end"]]
    if containing:
        containing.sort(key=lambda s: (-(s["end"] - s["start"]), abs(((s["start"] + s["end"]) / 2.0) - est), s["speaker"].lower()))
        return containing[0]

    candidates = []
    for s in spans:
        overlap = min(s["end"], win_end) - max(s["start"], win_start)
        zero_inside = s["start"] == s["end"] and win_start <= s["start"] <= win_end
        if overlap > 0 or zero_inside:
            if s["start"] <= est <= s["end"]:
                dist = 0.0
            else:
                dist = min(abs(est - s["start"]), abs(est - s["end"]))
            candidates.append((s, max(0.0, overlap), dist))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[1], item[2], -(item[0]["end"] - item[0]["start"]), item[0]["speaker"].lower()))
    return candidates[0][0]


def _attribute_remote_line(receipt_epoch, dominant_spans, tile_spans, lag_seconds):
    est = receipt_epoch - lag_seconds
    win_start = est - 2.0
    win_end = est + 1.5

    matched = _match_span(dominant_spans, est, win_start, win_end)
    if matched is None:
        matched = _match_span(tile_spans, est, win_start, win_end)
    if matched is None:
        return UNATTRIBUTED_REMOTE_LABEL, []

    primary = matched["speaker"]
    overlaps = set()
    window_tiles = [
        t for t in tile_spans
        if min(t["end"], win_end) - max(t["start"], win_start) > 0
    ]
    for tile in window_tiles:
        if tile["speaker"] == primary:
            continue
        if min(tile["end"], matched["end"]) > max(tile["start"], matched["start"]):
            overlaps.add(tile["speaker"])
    for idx, tile_a in enumerate(window_tiles):
        for tile_b in window_tiles[idx + 1:]:
            if tile_a["speaker"] == tile_b["speaker"]:
                continue
            if min(tile_a["end"], tile_b["end"]) > max(tile_a["start"], tile_b["start"]):
                if tile_a["speaker"] != primary:
                    overlaps.add(tile_a["speaker"])
                if tile_b["speaker"] != primary:
                    overlaps.add(tile_b["speaker"])
    return primary, sorted(overlaps, key=str.lower)


def compile_call_record(
    output_path,
    transcript_path=None,
    dom_dir=None,
    title=None,
    local_speaker="Local microphone",
    lag_seconds=2.5,
):
    if isinstance(lag_seconds, bool) or not isinstance(lag_seconds, (int, float)) or not math.isfinite(lag_seconds) or lag_seconds < 0:
        raise GuardError("--lag-seconds must be a finite number >= 0.")

    local_label = str(local_speaker or "").strip() or "Local microphone"
    sources_used = []

    transcript_entries = []
    header_dt = None
    if transcript_path:
        t_path = Path(transcript_path)
        if not t_path.is_file():
            raise GuardError(f"Transcript file not found: {t_path}")
        sources_used.append(t_path.name)
        transcript_entries, header_dt = _parse_transcript_file(t_path)

    dominant_spans = []
    tile_spans = []
    chat_records = []
    hand_records = []
    roster_event_records = []
    roster_data = {}

    if dom_dir:
        d_dir = Path(dom_dir)
        speakers_path = d_dir / "speakers.jsonl"
        chat_path = d_dir / "chat.jsonl"
        hands_path = d_dir / "hands.jsonl"
        roster_events_path = d_dir / "roster_events.jsonl"
        roster_path = d_dir / "roster.json"

        if speakers_path.is_file():
            sources_used.append(speakers_path.name)
            dominant_spans, tile_spans = _load_speaker_spans(speakers_path)
        if chat_path.is_file():
            sources_used.append(chat_path.name)
            chat_records = _read_jsonl(chat_path)
        if hands_path.is_file():
            sources_used.append(hands_path.name)
            hand_records = _read_jsonl(hands_path)
        if roster_events_path.is_file():
            sources_used.append(roster_events_path.name)
            roster_event_records = _read_jsonl(roster_events_path)
        if roster_path.is_file():
            sources_used.append(roster_path.name)
            roster_data = _load_roster_file(roster_path)

    # Determine display timezone (prefer transcript's local timezone, else first DOM timestamp, else UTC)
    display_tz = None
    if transcript_entries:
        display_tz = transcript_entries[0]["dt"].tzinfo
    elif header_dt is not None:
        display_tz = header_dt.tzinfo

    # Build normalized timeline items
    timeline_raw = []
    all_timestamps = []
    if header_dt is not None:
        all_timestamps.append(header_dt)

    attributed_remote = 0
    unattributed_remote = 0
    for idx, entry in enumerate(transcript_entries):
        all_timestamps.append(entry["dt"])
        if entry["source"] == "microphone":
            speaker = local_label
            overlaps = []
        elif entry["source"] == "headphones":
            speaker, overlaps = _attribute_remote_line(
                entry["epoch"], dominant_spans, tile_spans, float(lag_seconds)
            )
            if speaker == UNATTRIBUTED_REMOTE_LABEL:
                unattributed_remote += 1
            else:
                attributed_remote += 1
        else:
            speaker = entry["source"]
            overlaps = []
        timeline_raw.append({
            "kind": "transcript",
            "priority": 2,
            "order": idx,
            "dt": entry["dt"],
            "epoch": entry["epoch"],
            "speaker": speaker,
            "text": entry["text"],
            "overlaps": overlaps,
        })

    normalized_chat = []
    for idx, rec in enumerate(chat_records):
        text = str(rec.get("text") or "").strip()
        if not text:
            continue
        ts = _parse_iso_dt(rec.get("timestamp")) or _parse_iso_dt(rec.get("observed_at"))
        if ts is None:
            continue
        if display_tz is None:
            display_tz = ts.tzinfo
        all_timestamps.append(ts)
        author = str(rec.get("author") or "").strip() or "Unknown"
        links = _normalize_links(rec.get("links"))
        if not links:
            links = _extract_bare_urls(text)
        chat_item = {
            "kind": "chat",
            "priority": 3,
            "order": idx,
            "dt": ts,
            "epoch": ts.timestamp(),
            "author": author,
            "text": text,
            "links": links,
        }
        normalized_chat.append(chat_item)
        timeline_raw.append(chat_item)

    normalized_hands = []
    for idx, rec in enumerate(hand_records):
        kind = rec.get("type")
        if kind not in ("hand_raised", "hand_lowered"):
            continue
        ts = _parse_iso_dt(rec.get("timestamp"))
        participant = str(rec.get("participant") or rec.get("name") or "").strip()
        if ts is None or not participant:
            continue
        if display_tz is None:
            display_tz = ts.tzinfo
        all_timestamps.append(ts)
        hand_item = {
            "kind": kind,
            "priority": 1,
            "order": idx,
            "dt": ts,
            "epoch": ts.timestamp(),
            "participant": participant,
        }
        normalized_hands.append(hand_item)
        timeline_raw.append(hand_item)

    cumulative_roster = set()
    for name in roster_data.get("attendees") or []:
        if str(name or "").strip():
            cumulative_roster.add(str(name).strip())
    for name in roster_data.get("current_attendees") or []:
        if str(name or "").strip():
            cumulative_roster.add(str(name).strip())
    if isinstance(roster_data.get("participants"), dict):
        for name in roster_data["participants"].keys():
            if str(name or "").strip():
                cumulative_roster.add(str(name).strip())

    normalized_roster_events = []
    for idx, rec in enumerate(roster_event_records):
        kind = rec.get("type")
        ts = _parse_iso_dt(rec.get("timestamp"))
        if kind == "present":
            for p in rec.get("participants") or []:
                if isinstance(p, dict):
                    pname = str(p.get("name") or p.get("displayName") or "").strip()
                else:
                    pname = str(p or "").strip()
                if pname:
                    cumulative_roster.add(pname)
            if ts is not None:
                if display_tz is None:
                    display_tz = ts.tzinfo
                all_timestamps.append(ts)
            continue
        if kind not in ("joined", "left"):
            continue
        participant = str(rec.get("participant") or rec.get("name") or "").strip()
        if ts is None or not participant:
            continue
        if display_tz is None:
            display_tz = ts.tzinfo
        all_timestamps.append(ts)
        cumulative_roster.add(participant)
        r_item = {
            "kind": kind,
            "priority": 0,
            "order": idx,
            "dt": ts,
            "epoch": ts.timestamp(),
            "participant": participant,
        }
        normalized_roster_events.append(r_item)
        timeline_raw.append(r_item)

    for span in dominant_spans + tile_spans:
        all_timestamps.append(span["start_dt"])
        all_timestamps.append(span["end_dt"])

    if display_tz is None:
        display_tz = dt.timezone.utc

    timeline_raw.sort(key=lambda item: (item["epoch"], item["priority"], item["order"]))
    normalized_chat.sort(key=lambda item: (item["epoch"], item["order"]))
    normalized_hands.sort(key=lambda item: (item["epoch"], item["order"]))
    normalized_roster_events.sort(key=lambda item: (item["epoch"], item["order"]))

    # Coalesce consecutive speaker fragments from the same attributed speaker
    coalesced = []
    for item in timeline_raw:
        if (
            item["kind"] == "transcript"
            and coalesced
            and coalesced[-1]["kind"] == "transcript"
            and coalesced[-1]["speaker"] == item["speaker"]
            and (item["epoch"] - coalesced[-1]["last_epoch"]) <= MAX_COALESCE_GAP_SECONDS
        ):
            prev = coalesced[-1]
            prev["text"] = _join_fragment(prev["text"], item["text"])
            prev["last_epoch"] = item["epoch"]
            merged_overlaps = (set(prev["overlaps"]) | set(item["overlaps"])) - {prev["speaker"]}
            prev["overlaps"] = sorted(merged_overlaps, key=str.lower)
        elif item["kind"] == "transcript":
            coalesced.append({
                "kind": "transcript",
                "dt": item["dt"],
                "last_epoch": item["epoch"],
                "speaker": item["speaker"],
                "text": item["text"],
                "overlaps": list(item["overlaps"]),
            })
        else:
            coalesced.append(item)

    # Collect unique shared links across chat messages
    shared_links = []
    seen_hrefs = set()
    for chat in normalized_chat:
        for link in chat["links"]:
            href = link["href"]
            if href in seen_hrefs:
                continue
            seen_hrefs.add(href)
            shared_links.append({
                "text": link["text"],
                "href": href,
                "author": chat["author"],
                "dt": chat["dt"],
            })

    sorted_attendees = sorted(cumulative_roster, key=str.lower)

    # Metadata calculation
    doc_title = str(title or "").strip() or "Meeting Call Record"
    if all_timestamps:
        earliest = min(all_timestamps)
        latest = max(all_timestamps)
        date_str = earliest.astimezone(display_tz).strftime("%Y-%m-%d")
        tz_str = _format_timezone(earliest, display_tz)
        duration_str = _format_duration(earliest, latest)
    else:
        date_str = "Unknown"
        tz_str = "UTC"
        duration_str = "Unknown"

    if sorted_attendees:
        attendees_meta = f"{len(sorted_attendees)} ({', '.join(sorted_attendees)})"
    else:
        attendees_meta = "None recorded"
    sources_meta = ", ".join(f"`{s}`" for s in sources_used) if sources_used else "None"

    lines = [
        f"# {doc_title}",
        "",
        f"- **Date:** {date_str}",
        f"- **Timezone:** {tz_str}",
        f"- **Duration:** {duration_str}",
        f"- **Attendees observed:** {attendees_meta}",
        f"- **Sources:** {sources_meta}",
        "",
        "## Interwoven Call Timeline",
        "",
    ]

    if not coalesced:
        lines.append("*No timeline events recorded.*")
        lines.append("")
    else:
        for item in coalesced:
            hms = item["dt"].astimezone(display_tz).strftime("%H:%M:%S")
            kind = item["kind"]
            if kind == "transcript":
                overlap_suffix = f" *(overlap: {', '.join(item['overlaps'])})*" if item["overlaps"] else ""
                lines.append(f"**[{hms}] {item['speaker']}:** {item['text']}{overlap_suffix}")
            elif kind == "chat":
                body = " ".join(item["text"].splitlines()).strip()
                extra_links = [
                    _format_md_link(link)
                    for link in item["links"]
                    if link["href"] not in body and link["href"].rstrip("/") not in body
                ]
                link_suffix = f" — {', '.join(extra_links)}" if extra_links else ""
                lines.append(f"> **[{hms}] Chat — {item['author']}:** {body}{link_suffix}")
            elif kind == "hand_raised":
                lines.append(f"*[{hms}] Hand raised: {item['participant']}*")
            elif kind == "hand_lowered":
                lines.append(f"*[{hms}] Hand lowered: {item['participant']}*")
            elif kind == "joined":
                lines.append(f"*[{hms}] Joined: {item['participant']}*")
            elif kind == "left":
                lines.append(f"*[{hms}] Left: {item['participant']}*")
            lines.append("")

    lines.append("## Chat & Shared Links")
    lines.append("")
    if not normalized_chat:
        lines.append("*No chat messages recorded.*")
        lines.append("")
    else:
        lines.append("| Time | Author | Message | Links |")
        lines.append("| --- | --- | --- | --- |")
        for chat in normalized_chat:
            hms = chat["dt"].astimezone(display_tz).strftime("%H:%M:%S")
            link_cell = ", ".join(_format_md_link(link) for link in chat["links"]) if chat["links"] else "—"
            lines.append(
                f"| {hms} | {_escape_md_cell(chat['author'])} | {_escape_md_cell(chat['text'])} | {_escape_md_cell(link_cell)} |"
            )
        lines.append("")

    if shared_links:
        lines.append("### Shared Links")
        lines.append("")
        for link in shared_links:
            hms = link["dt"].astimezone(display_tz).strftime("%H:%M:%S")
            lines.append(f"- {_format_md_link(link)} — shared by {link['author']} at {hms}")
        lines.append("")

    lines.append("## Attendance & Activity Summary")
    lines.append("")
    lines.append("### Cumulative Roster")
    lines.append("")
    if sorted_attendees:
        for name in sorted_attendees:
            lines.append(f"- {name}")
    else:
        lines.append("*No roster data recorded.*")
    lines.append("")

    lines.append("### Join / Leave Log")
    lines.append("")
    if normalized_roster_events:
        for evt in normalized_roster_events:
            hms = evt["dt"].astimezone(display_tz).strftime("%H:%M:%S")
            label = "Joined" if evt["kind"] == "joined" else "Left"
            lines.append(f"- **[{hms}]** {label}: {evt['participant']}")
    else:
        lines.append("*No join/leave transitions recorded.*")
    lines.append("")

    lines.append("### Hand-Raise Log")
    lines.append("")
    if normalized_hands:
        for evt in normalized_hands:
            hms = evt["dt"].astimezone(display_tz).strftime("%H:%M:%S")
            label = "Hand raised" if evt["kind"] == "hand_raised" else "Hand lowered"
            lines.append(f"- **[{hms}]** {label}: {evt['participant']}")
    else:
        lines.append("*No hand-raise transitions recorded.*")
    lines.append("")

    lines.extend([
        "---",
        "",
        "*Note: Automated transcription and browser DOM attribution cues are working discussion context only — "
        "not an authoritative formal vote record, official attendance roster, or exact word-aligned transcript.*",
        "",
    ])

    markdown = "\n".join(lines)
    atomic_text(output_path, markdown)
    return {
        "ok": True,
        "output": str(Path(output_path)),
        "title": doc_title,
        "transcript_lines": len(transcript_entries),
        "timeline_entries": len(coalesced),
        "attributed_remote_lines": attributed_remote,
        "unattributed_remote_lines": unattributed_remote,
        "chat_messages": len(normalized_chat),
        "shared_links": len(shared_links),
        "hand_events": len(normalized_hands),
        "roster_events": len(normalized_roster_events),
        "attendees_count": len(sorted_attendees),
        "sources": sources_used,
    }


def _add_common_args(parser):
    parser.add_argument("--host", default="localhost:9334", help="CDP host:port (dedicated HL7 browser)")
    parser.add_argument("--tab", required=True, help="Assigned meeting browser tab ID")
    parser.add_argument("--platform", default="teams", choices=sorted(PLATFORMS), help="Meeting platform (default: teams)")
    parser.add_argument("--origin", default=None, help="Expected HTTPS origin (defaults to platform origin)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    snapshot_cmd = commands.add_parser("snapshot", help="Single-shot install/drain of speaker spans, hands, and posted chat")
    _add_common_args(snapshot_cmd)
    snapshot_cmd.add_argument("--output-dir", required=True, help="Per-meeting runtime directory outside the skill")
    snapshot_cmd.add_argument("--max-events", type=int, default=2000, help="Bounded in-page ring buffer size")

    poll_cmd = commands.add_parser("poll", aliases=["drain"], help="Drain events/chat, optionally waiting up to --max-wait seconds")
    _add_common_args(poll_cmd)
    poll_cmd.add_argument("--output-dir", required=True, help="Per-meeting runtime directory outside the skill")
    poll_cmd.add_argument("--max-wait", type=float, default=0.0, help="Seconds to wait for an update (0 = single-shot)")
    poll_cmd.add_argument("--interval", type=float, default=2.0, help="Poll interval in seconds while waiting")
    poll_cmd.add_argument("--max-events", type=int, default=2000, help="Bounded in-page ring buffer size")

    wait_cmd = commands.add_parser("wait", help="Block up to --max-wait seconds until speaker, chat, or raised-hand activity arrives")
    _add_common_args(wait_cmd)
    wait_cmd.add_argument("--output-dir", required=True, help="Per-meeting runtime directory outside the skill")
    wait_cmd.add_argument("--max-wait", type=float, default=30.0, help="Maximum seconds to wait (default: 30)")
    wait_cmd.add_argument("--interval", type=float, default=2.0, help="Poll interval in seconds while waiting")
    wait_cmd.add_argument("--max-events", type=int, default=2000, help="Bounded in-page ring buffer size")

    stop_cmd = commands.add_parser("stop", help="Disconnect the in-page observer and unsubscribe listeners at adjournment")
    _add_common_args(stop_cmd)
    stop_cmd.add_argument("--output-dir", default=None, help="Optional runtime directory to flush final closed spans")

    compile_cmd = commands.add_parser(
        "compile",
        help="Compile transcript.txt and DOM capture JSONL/JSON files into a unified Markdown call record",
    )
    compile_cmd.add_argument("--transcript", default=None, help="Path to live_audio.py transcript.txt")
    compile_cmd.add_argument("--dom-dir", default=None, help="Path to meeting_dom_monitor.py output directory")
    compile_cmd.add_argument("--output", required=True, help="Output Markdown file path (outside the skill repository)")
    compile_cmd.add_argument("--title", default=None, help="Meeting title for the Markdown H1 heading")
    compile_cmd.add_argument("--local-speaker", default="Local microphone", help="Display name for [microphone] transcript lines")
    compile_cmd.add_argument("--lag-seconds", type=float, default=2.5, help="Estimated transcript receipt lag in seconds (default: 2.5)")

    args = parser.parse_args(argv)
    try:
        if args.command == "compile":
            result = compile_call_record(
                output_path=args.output,
                transcript_path=args.transcript,
                dom_dir=args.dom_dir,
                title=args.title,
                local_speaker=args.local_speaker,
                lag_seconds=args.lag_seconds,
            )
        else:
            config = validate_config(args.host, args.tab, args.platform, args.origin)
            if args.command == "stop":
                result = stop_tracker(config, output_dir=args.output_dir)
            elif args.command == "snapshot":
                result = poll_once(config, args.output_dir, max_events=args.max_events)
            else:
                result = poll_loop(
                    config,
                    args.output_dir,
                    max_wait=args.max_wait,
                    interval=args.interval,
                    max_events=args.max_events,
                )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (GuardError, ValueError, OSError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "type": type(exc).__name__}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
