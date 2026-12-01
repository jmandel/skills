"""Offline tests for meeting_dom_monitor.py and its generated in-page tracker."""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent / "meeting_dom_monitor.py"
SPEC = importlib.util.spec_from_file_location("meeting_dom_monitor", SCRIPT_PATH)
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


class ConfigAndOriginTests(unittest.TestCase):
    def test_import_has_no_cdp_or_websocket_side_effect(self):
        # Running a fresh python subprocess verifies importing does not pull in websocket/cdp.
        probe = (
            f"import importlib.util, sys; "
            f"spec = importlib.util.spec_from_file_location('mdm', {str(SCRIPT_PATH)!r}); "
            f"mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); "
            f"print('cdp' in sys.modules or 'websocket' in sys.modules)"
        )
        run = subprocess.run([sys.executable, "-c", probe], text=True, capture_output=True, check=True)
        self.assertEqual(run.stdout.strip(), "False")

    def test_default_teams_origin_and_normalization(self):
        cfg = m.validate_config("localhost:9334", "synthetic-tab-1")
        self.assertEqual(cfg["platform"], "teams")
        self.assertEqual(cfg["origin"], "https://teams.microsoft.com")

        custom = m.validate_config("localhost:9334", "synthetic-tab-1", origin="https://teams.example.test/")
        self.assertEqual(custom["origin"], "https://teams.example.test")

    def test_invalid_configs_rejected(self):
        bad_cases = [
            ("", "tab-1", "teams", None),
            ("localhost:9334", "", "teams", None),
            ("localhost:9334", "tab-1", "unknown", None),
            ("localhost:9334", "tab-1", "teams", "http://teams.microsoft.com"),
            ("localhost:9334", "tab-1", "teams", "https://teams.microsoft.com/light-meetings"),
            ("localhost:9334", "tab-1", "teams", "https://teams.microsoft.com?x=1"),
            ("localhost:9334", "tab-1", "teams", "https://teams.microsoft.com#frag"),
            ("localhost:9334", "tab-1", "teams", "https://user:pass@teams.microsoft.com"),
        ]
        for host, tab, platform, origin in bad_cases:
            with self.subTest(host=host, tab=tab, platform=platform, origin=origin):
                with self.assertRaises(m.GuardError):
                    m.validate_config(host, tab, platform, origin)


class PollDedupAndJsonlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "session-dom"
        self.cfg = m.validate_config("localhost:9334", "synthetic-tab", origin="https://teams.example.test")

    def _raw(self, events=None, chat=None, raised=None, roster=5, participants=None, captured_ms=1900000000000):
        return {
            "ok": True,
            "version": m.TRACKER_VERSION,
            "platform": "teams",
            "origin": "https://teams.example.test",
            "url": "https://teams.example.test/light-meetings/launch",
            "captured_at_ms": captured_ms,
            "has_call_api": True,
            "active_dominant": None,
            "active_tiles": [],
            "events": events or [],
            "dropped_events": 0,
            "chat_messages": chat or [],
            "raised_hands": raised or [],
            "roster_count": roster,
            "participants": participants,
        }

    def test_chat_deduplication_and_jsonl_appending(self):
        first_raw = self._raw(
            events=[
                {
                    "type": "dominant_start",
                    "source": "activeCallApi",
                    "speaker_id": "u1",
                    "speaker": "Alex Example",
                    "start_ms": 1900000001000,
                },
                {
                    "type": "dominant_span",
                    "source": "activeCallApi",
                    "speaker_id": "u1",
                    "speaker": "Alex Example",
                    "start_ms": 1900000001000,
                    "end_ms": 1900000004500,
                    "duration_ms": 3500,
                },
            ],
            chat=[
                {"id": "msg-1", "author": "Alex Example", "timestamp": "2030-01-15T15:00:00Z", "text": "Link to spec"},
                {"id": None, "author": "Taylor Sample", "timestamp": "15:01", "text": "Looks good"},
            ],
            raised=[{"id": "u2", "name": "Taylor Sample", "source": "activeCallApi"}],
            roster=6,
        )
        res1 = m.poll_once(self.cfg, self.out, evaluator=lambda _c, _e: first_raw)
        self.assertTrue(res1["updated"])
        self.assertEqual(res1["events_added"], 2)
        self.assertEqual(res1["chat_added"], 2)
        self.assertEqual(res1["roster_count"], 6)

        speakers_lines = [json.loads(line) for line in (self.out / "speakers.jsonl").read_text().splitlines()]
        chat_lines = [json.loads(line) for line in (self.out / "chat.jsonl").read_text().splitlines()]
        self.assertEqual(len(speakers_lines), 2)
        self.assertEqual(speakers_lines[1]["duration_ms"], 3500)
        self.assertTrue(speakers_lines[1]["start_iso"].endswith("+00:00"))
        self.assertTrue(speakers_lines[1]["end_iso"].endswith("+00:00"))
        self.assertEqual(len(chat_lines), 2)
        self.assertEqual(chat_lines[0]["key"], "id:msg-1")
        self.assertTrue(chat_lines[1]["key"].startswith("content:"))

        # Repeat poll with identical chat and no new events -> no duplicate writes, updated=False.
        second_raw = self._raw(
            events=[],
            chat=first_raw["chat_messages"],
            raised=first_raw["raised_hands"],
            roster=6,
            captured_ms=1900000010000,
        )
        res2 = m.poll_once(self.cfg, self.out, evaluator=lambda _c, _e: second_raw)
        self.assertFalse(res2["updated"])
        self.assertEqual(res2["events_added"], 0)
        self.assertEqual(res2["chat_added"], 0)
        self.assertEqual(len((self.out / "chat.jsonl").read_text().splitlines()), 2)

        # Third poll adds one new chat message and lowers the raised hand -> updated=True.
        third_raw = self._raw(
            events=[],
            chat=first_raw["chat_messages"] + [
                {"id": "msg-3", "author": "Jordan Test", "timestamp": "15:02", "text": "+1 on option B"}
            ],
            raised=[],
            roster=6,
            captured_ms=1900000020000,
        )
        res3 = m.poll_once(self.cfg, self.out, evaluator=lambda _c, _e: third_raw)
        self.assertTrue(res3["updated"])
        self.assertTrue(res3["raised_hands_changed"])
        self.assertEqual(res3["chat_added"], 1)
        self.assertEqual(len((self.out / "chat.jsonl").read_text().splitlines()), 3)

    def test_poll_loop_waits_for_update(self):
        responses = [
            self._raw(events=[], chat=[], raised=[], captured_ms=1900000000000),
            self._raw(events=[], chat=[], raised=[], captured_ms=1900000001000),
            self._raw(
                events=[{"type": "tile_start", "source": "dom_outline", "tile_key": "t1", "speaker": "Alex Example", "start_ms": 1900000002000}],
                chat=[],
                raised=[],
                captured_ms=1900000002000,
            ),
        ]
        calls = []

        def fake_eval(_cfg, _expr):
            idx = min(len(calls), len(responses) - 1)
            calls.append(idx)
            return responses[idx]

        sleeps = []
        result = m.poll_loop(
            self.cfg,
            self.out,
            max_wait=10.0,
            interval=0.5,
            evaluator=fake_eval,
            sleeper=lambda secs: sleeps.append(secs),
        )
        self.assertTrue(result["updated"])
        self.assertEqual(result["events_added"], 1)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(sleeps), 2)

    def test_stop_flushes_remaining_events(self):
        raw_stop = {
            "ok": True,
            "stopped": True,
            "already_stopped": False,
            "remaining_events": [
                {
                    "type": "dominant_span",
                    "source": "activeCallApi",
                    "speaker_id": "u1",
                    "speaker": "Alex Example",
                    "start_ms": 1900000000000,
                    "end_ms": 1900000003000,
                    "duration_ms": 3000,
                }
            ],
        }
        res = m.stop_tracker(self.cfg, output_dir=self.out, evaluator=lambda _c, _e: raw_stop)
        self.assertTrue(res["stopped"])
        self.assertEqual(res["remaining_events_flushed"], 1)
        lines = [json.loads(line) for line in (self.out / "speakers.jsonl").read_text().splitlines()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["type"], "dominant_span")

        res_no_dir = m.stop_tracker(
            self.cfg,
            output_dir=None,
            evaluator=lambda _c, _e: {"ok": True, "stopped": True, "already_stopped": True, "remaining_events": []},
        )
        self.assertTrue(res_no_dir["already_stopped"])

    def test_chat_links_hands_and_roster_transitions(self):
        # Poll 1: baseline roster (Alex, Taylor), Taylor has hand raised, chat has mixed links
        raw1 = self._raw(
            chat=[
                {
                    "id": "msg-links-1",
                    "author": "Alex Example",
                    "timestamp": "2030-01-15T15:00:05Z",
                    "text": "Review FHIR Spec and Draft",
                    "links": [
                        {"text": "FHIR Spec", "href": "https://hl7.org/fhir/R5/"},
                        {"text": "Duplicate", "href": "https://hl7.org/fhir/R5/"},
                        {"text": "Draft", "href": "http://example.org/draft"},
                        {"text": "Relative", "href": "/local/path"},
                        {"text": "Mail", "href": "mailto:test@example.org"},
                        {"text": "JS", "href": "javascript:void(0)"},
                    ],
                },
            ],
            raised=[{"id": "u2", "name": "Taylor Sample", "source": "activeCallApi"}],
            roster=2,
            participants=[
                {"id": "u2", "name": "Taylor Sample", "source": "activeCallApi"},
                {"id": "u1", "name": "Alex Example", "source": "activeCallApi"},
            ],
            captured_ms=1900000000000,
        )
        res1 = m.poll_once(self.cfg, self.out, evaluator=lambda _c, _e: raw1)
        self.assertTrue(res1["updated"])
        self.assertFalse(res1["roster_changed"])  # initial baseline is not a diff
        self.assertEqual(res1["hands_added"], 1)
        self.assertEqual(res1["roster_events_added"], 1)

        chat_lines = [json.loads(line) for line in (self.out / "chat.jsonl").read_text().splitlines()]
        self.assertEqual(
            chat_lines[0]["links"],
            [
                {"text": "FHIR Spec", "href": "https://hl7.org/fhir/R5/"},
                {"text": "Draft", "href": "http://example.org/draft"},
            ],
        )

        hands_lines = [json.loads(line) for line in (self.out / "hands.jsonl").read_text().splitlines()]
        self.assertEqual(len(hands_lines), 1)
        self.assertEqual(hands_lines[0]["type"], "hand_raised")
        self.assertEqual(hands_lines[0]["participant"], "Taylor Sample")
        self.assertTrue(hands_lines[0]["timestamp"].endswith("+00:00"))

        roster_evts = [json.loads(line) for line in (self.out / "roster_events.jsonl").read_text().splitlines()]
        self.assertEqual(len(roster_evts), 1)
        self.assertEqual(roster_evts[0]["type"], "present")
        self.assertEqual(roster_evts[0]["participants"], ["Alex Example", "Taylor Sample"])

        roster_json = json.loads((self.out / "roster.json").read_text())
        self.assertEqual(roster_json["attendees"], ["Alex Example", "Taylor Sample"])
        self.assertEqual(roster_json["current_attendees"], ["Alex Example", "Taylor Sample"])
        self.assertEqual(roster_json["current_count"], 2)

        # Poll 2: Jordan joins, Taylor lowers hand and leaves, Alex raises hand
        raw2 = self._raw(
            chat=raw1["chat_messages"],
            raised=[{"id": "u1", "name": "Alex Example", "source": "activeCallApi"}],
            roster=2,
            participants=[
                {"id": "u1", "name": "Alex Example", "source": "activeCallApi"},
                {"id": "u3", "name": "Jordan Test", "source": "activeCallApi"},
            ],
            captured_ms=1900000015000,
        )
        res2 = m.poll_once(self.cfg, self.out, evaluator=lambda _c, _e: raw2)
        self.assertTrue(res2["updated"])
        self.assertTrue(res2["raised_hands_changed"])
        self.assertTrue(res2["roster_changed"])
        self.assertEqual(res2["hands_added"], 2)
        self.assertEqual(res2["roster_events_added"], 2)

        hands_lines = [json.loads(line) for line in (self.out / "hands.jsonl").read_text().splitlines()]
        self.assertEqual(
            [(h["type"], h["participant"]) for h in hands_lines],
            [
                ("hand_raised", "Taylor Sample"),
                ("hand_raised", "Alex Example"),
                ("hand_lowered", "Taylor Sample"),
            ],
        )

        roster_evts = [json.loads(line) for line in (self.out / "roster_events.jsonl").read_text().splitlines()]
        self.assertEqual(
            [(e["type"], e.get("participant")) for e in roster_evts],
            [
                ("present", None),
                ("joined", "Jordan Test"),
                ("left", "Taylor Sample"),
            ],
        )

        # Cumulative roster retains Taylor Sample even after leaving
        roster_json = json.loads((self.out / "roster.json").read_text())
        self.assertEqual(roster_json["attendees"], ["Alex Example", "Jordan Test", "Taylor Sample"])
        self.assertEqual(roster_json["current_attendees"], ["Alex Example", "Jordan Test"])
        self.assertFalse(roster_json["participants"]["Taylor Sample"]["present"])
        self.assertTrue(roster_json["participants"]["Jordan Test"]["present"])

        # Poll 3: participants=None (callApi temporarily absent) must NOT emit spurious left events
        raw3 = self._raw(
            chat=raw1["chat_messages"],
            raised=[{"id": "u1", "name": "Alex Example", "source": "activeCallApi"}],
            roster=None,
            participants=None,
            captured_ms=1900000030000,
        )
        res3 = m.poll_once(self.cfg, self.out, evaluator=lambda _c, _e: raw3)
        self.assertFalse(res3["updated"])
        self.assertFalse(res3["roster_changed"])
        self.assertEqual(len((self.out / "roster_events.jsonl").read_text().splitlines()), 3)


class BrowserTrackerTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is needed for mocked browser-JavaScript tracker checks")
    def test_generated_tracker_lifecycle_spans_chat_and_stop(self):
        cfg = m.validate_config("localhost:9334", "synthetic-tab", origin="https://teams.example.test")
        install_expr = m.build_install_and_drain_js(cfg, max_events=50)
        stop_expr = m.build_stop_js(cfg)

        harness = r"""
const installExpr = INSTALL_EXPR;
const stopExpr = STOP_EXPR;

let fakeNow = 1700000000000;
Date.now = () => fakeNow;

class MockClassList {
  constructor(initial = []) { this._set = new Set(initial); }
  contains(c) { return this._set.has(c); }
  add(c) { this._set.add(c); }
  remove(c) { this._set.delete(c); }
}

class MockElement {
  constructor({ tag = 'div', attrs = {}, classes = [], text = '', children = [] } = {}) {
    this.tagName = tag.toUpperCase();
    this.attrs = { ...attrs };
    this.classList = new MockClassList(classes);
    this._text = text;
    this.children = [];
    this.parent = null;
    for (const child of children) this.appendChild(child);
  }
  appendChild(child) {
    child.parent = this;
    this.children.push(child);
    return child;
  }
  get textContent() {
    if (this._text) return this._text;
    return this.children.map((c) => c.textContent).join(' ');
  }
  // Simulate collapsed/hidden sidebar where innerText returns empty string
  get innerText() {
    return '';
  }
  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
  }
  matches(selector) {
    return selector.split(',').map((s) => s.trim()).some((part) => {
      if (part === 'textarea' || part === 'input' || part === 'time' || part === 'a') {
        return this.tagName === part.toUpperCase();
      }
      const tagAttrHas = part.match(/^([a-zA-Z]+)\[([^=\]]+)\]$/);
      if (tagAttrHas) {
        return this.tagName === tagAttrHas[1].toUpperCase() && this.getAttribute(tagAttrHas[2]) !== null;
      }
      const attrEq = part.match(/^\[([^=\]]+)="([^"]*)"\]$/);
      if (attrEq) return this.getAttribute(attrEq[1]) === attrEq[2];
      const attrSub = part.match(/^\[([^=\]]+)\*="([^"]*)"\]$/);
      if (attrSub) {
        const v = this.getAttribute(attrSub[1]);
        return v !== null && v.includes(attrSub[2]);
      }
      const attrHas = part.match(/^\[([^=\]]+)\]$/);
      if (attrHas) return this.getAttribute(attrHas[1]) !== null;
      return false;
    });
  }
  closest(selector) {
    let cur = this;
    while (cur) {
      if (cur.matches(selector)) return cur;
      cur = cur.parent;
    }
    return null;
  }
  querySelectorAll(selector) {
    const out = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (child.matches(selector)) out.push(child);
        walk(child);
      }
    };
    walk(this);
    return out;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
}

// Build synthetic Teams-like DOM
const body = new MockElement({ tag: 'body' });

// Stage renderer with React Fiber exposing activeCallApi
let dominantListeners = [];
let currentDomInfo = { speakerList: ['u1'] };
let subscribeCalls = 0;
let unsubscribeCalls = 0;
const activeCallApi = {
  participants: () => [
    { mri: 'u1', displayName: 'Alex Example', isHandRaised: false },
    { mri: 'u2', displayName: 'Taylor Sample', isHandRaised: true },
    { mri: 'u3', displayName: 'Jordan Test', isHandRaised: false },
  ],
  dominantSpeakerInfo: () => currentDomInfo,
  onDominantSpeakerInfoChanged: (cb) => {
    subscribeCalls += 1;
    dominantListeners.push(cb);
    return () => {
      unsubscribeCalls += 1;
      dominantListeners = dominantListeners.filter((x) => x !== cb);
    };
  },
};

const stage = new MockElement({ attrs: { 'data-tid': 'stage-layouts-renderer' } });
stage['__reactFiber$synthetic'] = {
  memoizedProps: {},
  memoizedState: null,
  return: {
    memoizedProps: { activeCallApi },
    memoizedState: null,
    return: null,
  },
};
body.appendChild(stage);

// Tile 1 (audio-only participant)
const outline1 = new MockElement({ attrs: { 'data-tid': 'voice-level-stream-outline' }, classes: [] });
const name1 = new MockElement({ attrs: { 'data-tid': 'roster-display-name' }, text: 'Alex Example' });
const tile1 = new MockElement({ attrs: { 'data-stream-type': 'Audio', 'data-cid': 'tile-alex' }, children: [outline1, name1] });
body.appendChild(tile1);

// Tile 2 (video-on participant with non-speech video class)
const outline2 = new MockElement({ attrs: { 'data-tid': 'voice-level-stream-outline' }, classes: ['video-stream-active'] });
const name2 = new MockElement({ attrs: { 'data-tid': 'roster-display-name' }, text: 'Taylor Sample' });
const tile2 = new MockElement({ attrs: { 'data-stream-type': 'Video', 'data-cid': 'tile-taylor' }, children: [outline2, name2] });
body.appendChild(tile2);

// Posted chat runway + compose editor that MUST be excluded
const msg1 = new MockElement({
  attrs: { 'data-tid': 'chat-pane-item', 'data-mid': 'm-101' },
  children: [
    new MockElement({ attrs: { 'data-tid': 'message-author-name' }, text: 'Alex Example' }),
    new MockElement({ tag: 'time', attrs: { datetime: '2030-01-15T15:00:00Z' }, text: '3:00 PM' }),
    new MockElement({
      attrs: { 'data-tid': 'message-body-content' },
      children: [
        new MockElement({ tag: 'span', text: 'First posted message' }),
        new MockElement({ tag: 'a', attrs: { href: 'https://hl7.org/fhir/R5/' }, text: 'FHIR R5' }),
        new MockElement({ tag: 'a', attrs: { href: 'http://example.org/notes' }, text: 'Notes' }),
        new MockElement({ tag: 'a', attrs: { href: '/relative/path' }, text: 'Relative' }),
        new MockElement({ tag: 'a', attrs: { href: 'mailto:info@example.org' }, text: 'Email' }),
        new MockElement({ tag: 'a', attrs: { href: 'javascript:alert(1)' }, text: 'BadJS' }),
      ],
    }),
  ],
});
const msg2Grouped = new MockElement({
  attrs: { 'data-tid': 'chat-pane-item', 'data-mid': 'm-102' },
  children: [
    new MockElement({ tag: 'time', attrs: { datetime: '2030-01-15T15:00:10Z' }, text: '3:00 PM' }),
    new MockElement({ attrs: { 'data-tid': 'message-body-content' }, text: 'Follow-up grouped line' }),
  ],
});
const composeDraft = new MockElement({
  attrs: { 'data-tid': 'chat-pane-item' },
  children: [
    new MockElement({ attrs: { contenteditable: 'true', role: 'textbox', 'data-tid': 'ckeditor' }, text: 'UNSENT DRAFT DO NOT CAPTURE' }),
  ],
});
const runway = new MockElement({
  attrs: { 'data-tid': 'message-pane-list-runway' },
  children: [msg1, msg2Grouped, composeDraft],
});
body.appendChild(runway);

// Mock MutationObserver
let observerInstances = [];
class MockMutationObserver {
  constructor(cb) {
    this.cb = cb;
    this.disconnected = false;
    observerInstances.push(this);
  }
  observe(_root, _opts) {}
  disconnect() { this.disconnected = true; }
  trigger(records) { if (!this.disconnected) this.cb(records); }
}

globalThis.window = globalThis;
globalThis.document = {
  body,
  documentElement: body,
  querySelector: (sel) => body.querySelector(sel),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
};
globalThis.MutationObserver = MockMutationObserver;

// 1. Origin mismatch guard
globalThis.location = { href: 'https://evil.example.test/light-meetings' };
let originError = null;
try {
  eval(installExpr);
} catch (err) {
  originError = String(err);
}

// 2. Valid origin install + initial drain
globalThis.location = { href: 'https://teams.example.test/light-meetings/launch' };
const drain1 = eval(installExpr);

// 3. Second install+drain is idempotent (must not double-subscribe or double-observe)
fakeNow += 500;
const drain2 = eval(installExpr);

// 4. Simulate dominant speaker change (u1 -> u2 -> silence) and tile outline toggle
fakeNow += 1500;
currentDomInfo = { speakerList: ['u2'] };
dominantListeners.forEach((fn) => fn(currentDomInfo));

outline1.classList.add('vdi-frame-occlusion');
observerInstances[0].trigger([{ type: 'attributes', target: outline1 }]);

// Video-only class toggle on tile2 must NOT trigger speaking
outline2.classList.add('camera-hd');
observerInstances[0].trigger([{ type: 'attributes', target: outline2 }]);

fakeNow += 2200;
outline1.classList.remove('vdi-frame-occlusion');
observerInstances[0].trigger([{ type: 'attributes', target: outline1 }]);

fakeNow += 800;
currentDomInfo = { speakerList: [] };
dominantListeners.forEach((fn) => fn(currentDomInfo));

const drain3 = eval(installExpr);

// 5. Start another speaker, then call stop() -> should close open span, disconnect observer, unsubscribe
fakeNow += 1000;
currentDomInfo = { speakerList: ['u3'] };
dominantListeners.forEach((fn) => fn(currentDomInfo));
outline2.classList.add('vdi-frame-occlusion');
observerInstances[0].trigger([{ type: 'attributes', target: outline2 }]);

fakeNow += 1250;
const stop1 = eval(stopExpr);
const stop2 = eval(stopExpr);

console.log(JSON.stringify({
  originError,
  subscribeCalls,
  unsubscribeCalls,
  observerCount: observerInstances.length,
  observerDisconnected: observerInstances[0].disconnected,
  trackerStillOnWindow: Boolean(globalThis.window.__meetingDomTracker),
  drain1,
  drain2,
  drain3,
  stop1,
  stop2,
}));
"""
        script = harness.replace("INSTALL_EXPR", json.dumps(install_expr)).replace("STOP_EXPR", json.dumps(stop_expr))
        run = subprocess.run(["node", "-"], input=script, text=True, capture_output=True, check=True)
        out = json.loads(run.stdout)

        # Origin mismatch rejected before installing tracker
        self.assertIn("origin mismatch", out["originError"])

        # Idempotency: exactly one subscription and one observer across repeated drains
        self.assertEqual(out["subscribeCalls"], 1)
        self.assertEqual(out["unsubscribeCalls"], 1)
        self.assertEqual(out["observerCount"], 1)
        self.assertTrue(out["observerDisconnected"])
        self.assertFalse(out["trackerStillOnWindow"])

        # Initial drain captured dominant_start for u1, roster count, participants, raised hand, and posted chat (excluding draft)
        self.assertTrue(out["drain1"]["has_call_api"])
        self.assertEqual(out["drain1"]["roster_count"], 3)
        self.assertEqual([p["name"] for p in out["drain1"]["participants"]], ["Alex Example", "Jordan Test", "Taylor Sample"])
        self.assertEqual(len(out["drain1"]["raised_hands"]), 1)
        self.assertEqual(out["drain1"]["raised_hands"][0]["name"], "Taylor Sample")
        self.assertEqual([e["type"] for e in out["drain1"]["events"]], ["dominant_start"])
        self.assertEqual(out["drain1"]["events"][0]["speaker"], "Alex Example")

        chat_msgs = out["drain1"]["chat_messages"]
        self.assertEqual(len(chat_msgs), 2)
        self.assertEqual(chat_msgs[0]["author"], "Alex Example")
        self.assertIn("First posted message", chat_msgs[0]["text"])
        self.assertEqual(
            chat_msgs[0]["links"],
            [
                {"text": "FHIR R5", "href": "https://hl7.org/fhir/R5/"},
                {"text": "Notes", "href": "http://example.org/notes"},
            ],
        )
        self.assertEqual(chat_msgs[1]["author"], "Alex Example")
        self.assertEqual(chat_msgs[1]["text"], "Follow-up grouped line")
        self.assertEqual(chat_msgs[1]["links"], [])
        self.assertFalse(any("UNSENT DRAFT" in c["text"] for c in chat_msgs))

        # Second drain had no new events
        self.assertEqual(out["drain2"]["events"], [])

        # Third drain captured exact millisecond spans for dominant speaker and audio tile (and NOT video-only tile2)
        ev3 = out["drain3"]["events"]
        types3 = [e["type"] for e in ev3]
        self.assertEqual(types3, ["dominant_span", "dominant_start", "tile_start", "tile_span", "dominant_span"])
        self.assertEqual(ev3[0]["speaker"], "Alex Example")
        self.assertEqual(ev3[0]["duration_ms"], 2000)
        self.assertEqual(ev3[1]["speaker"], "Taylor Sample")
        self.assertEqual(ev3[2]["speaker"], "Alex Example")
        self.assertEqual(ev3[2]["stream_type"], "Audio")
        self.assertEqual(ev3[3]["speaker"], "Alex Example")
        self.assertEqual(ev3[3]["duration_ms"], 2200)
        self.assertEqual(ev3[4]["speaker"], "Taylor Sample")
        self.assertEqual(ev3[4]["duration_ms"], 3000)

        # Stop closed still-active dominant and tile spans and returned them cleanly; second stop is idempotent
        self.assertTrue(out["stop1"]["stopped"])
        self.assertFalse(out["stop1"]["already_stopped"])
        rem_types = [e["type"] for e in out["stop1"]["remaining_events"]]
        self.assertEqual(rem_types, ["dominant_start", "tile_start", "dominant_span", "tile_span"])
        self.assertEqual(out["stop1"]["remaining_events"][2]["speaker"], "Jordan Test")
        self.assertEqual(out["stop1"]["remaining_events"][2]["duration_ms"], 1250)
        self.assertEqual(out["stop1"]["remaining_events"][3]["speaker"], "Taylor Sample")
        self.assertEqual(out["stop1"]["remaining_events"][3]["duration_ms"], 1250)
        self.assertTrue(out["stop2"]["already_stopped"])

    @unittest.skipUnless(shutil.which("node"), "Node is needed for mocked browser-JavaScript ring-buffer check")
    def test_ring_buffer_cap_tracks_dropped_events(self):
        cfg = m.validate_config("localhost:9334", "synthetic-tab", origin="https://teams.example.test")
        install_expr = m.build_install_and_drain_js(cfg, max_events=2)
        script = f"""
let cb = null;
const activeCallApi = {{
  participants: () => [{{ mri: 'u1', displayName: 'Alex' }}, {{ mri: 'u2', displayName: 'Taylor' }}],
  dominantSpeakerInfo: () => null,
  onDominantSpeakerInfoChanged: (fn) => {{ cb = fn; return () => {{}}; }},
}};
const stage = {{
  '__reactFiber$test': {{ memoizedProps: {{ activeCallApi }}, memoizedState: null, return: null }}
}};
globalThis.window = globalThis;
globalThis.location = {{ href: 'https://teams.example.test/light-meetings' }};
globalThis.document = {{
  body: {{}},
  querySelector: (sel) => sel === '[data-tid="stage-layouts-renderer"]' ? stage : null,
  querySelectorAll: () => [],
}};
eval({json.dumps(install_expr)});
cb({{ speakerList: ['u1'] }});
cb({{ speakerList: ['u2'] }});
cb({{ speakerList: [] }});
const res = globalThis.window.__meetingDomTracker.drain();
const res2 = globalThis.window.__meetingDomTracker.drain();
console.log(JSON.stringify({{ res, res2 }}));
"""
        run = subprocess.run(["node", "-"], input=script, text=True, capture_output=True, check=True)
        data = json.loads(run.stdout)
        # 4 events emitted (start u1, span u1, start u2, span u2); cap=2 -> 2 kept, 2 dropped.
        self.assertEqual(len(data["res"]["events"]), 2)
        self.assertEqual(data["res"]["dropped_events"], 2)
        self.assertEqual(data["res2"]["dropped_events"], 0)


class CompileCallRecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.dom_dir = self.root / "dom"
        self.dom_dir.mkdir()
        self.transcript_path = self.root / "transcript.txt"
        self.output_path = self.root / "call-record.md"

    def _write_jsonl(self, name, records):
        path = self.dom_dir / name
        with path.open("w", encoding="utf-8") as fh:
            for rec in records:
                fh.write(json.dumps(rec) + "\n")

    def test_compile_full_interwoven_timeline_coalescing_lag_and_overlaps(self):
        # Local timezone is UTC-05:00 -> 10:00:00-05:00 == 15:00:00+00:00
        self.transcript_path.write_text(
            "Voxtral live transcript started 2030-01-15T10:00:00.000-05:00\n"
            "Sources: microphone = local input; headphones = selected output monitor.\n\n"
            "[2030-01-15T10:00:05.000-05:00] [headphones] Welcome everyone to the weekly call.\n"
            "[2030-01-15T10:00:07.000-05:00] [headphones] Today we have two Jira trackers.\n"
            "[2030-01-15T10:00:12.500-05:00] [headphones] Let's start with the first one.\n"
            "[2030-01-15T10:00:18.000-05:00] [microphone] Sounds good, sharing my screen now.\n"
            "[2030-01-15T10:00:25.000-05:00] [headphones] I have a quick question on scope.\n"
            "[2030-01-15T10:00:45.000-05:00] [headphones] Anyone else seeing that issue?\n",
            encoding="utf-8",
        )

        # Spans in UTC:
        # - Alex dominant 15:00:01..15:00:11 (covers 10:00:05-2.5=15:00:02.5, 10:00:07-2.5=15:00:04.5, 10:00:12.5-2.5=15:00:10.0)
        # - Taylor tile_span overlaps Alex at 15:00:03..15:00:05 -> should mark overlap on Alex's coalesced first turn
        # - Jordan tile_span only (no dominant_span) at 15:00:21..15:00:24 -> covers 10:00:25-2.5=15:00:22.5 via tile_span fallback
        # - Nothing near 10:00:45-2.5=15:00:42.5 -> must be [Remote / unattributed]
        self._write_jsonl(
            "speakers.jsonl",
            [
                {
                    "type": "dominant_span",
                    "speaker": "Alex Example",
                    "start_iso": "2030-01-15T15:00:01+00:00",
                    "end_iso": "2030-01-15T15:00:11+00:00",
                    "duration_ms": 10000,
                },
                {
                    "type": "tile_span",
                    "speaker": "Alex Example",
                    "start_iso": "2030-01-15T15:00:01+00:00",
                    "end_iso": "2030-01-15T15:00:11+00:00",
                    "duration_ms": 10000,
                },
                {
                    "type": "tile_span",
                    "speaker": "Taylor Sample",
                    "start_iso": "2030-01-15T15:00:03+00:00",
                    "end_iso": "2030-01-15T15:00:05+00:00",
                    "duration_ms": 2000,
                },
                {
                    "type": "tile_span",
                    "speaker": "Jordan Test",
                    "start_iso": "2030-01-15T15:00:21+00:00",
                    "end_iso": "2030-01-15T15:00:24+00:00",
                    "duration_ms": 3000,
                },
            ],
        )

        # Chat message at 15:00:09Z (10:00:09 local) splits Alex's 10:00:05+07 turn from 10:00:12.5 turn!
        self._write_jsonl(
            "chat.jsonl",
            [
                {
                    "id": "c1",
                    "author": "Taylor Sample",
                    "timestamp": "2030-01-15T15:00:09Z",
                    "text": "Here is the Jira ticket",
                    "links": [{"text": "FHIR-12345", "href": "https://jira.hl7.org/browse/FHIR-12345"}],
                    "observed_at": "2030-01-15T15:00:10+00:00",
                },
                {
                    "id": "c2",
                    "author": "Alex Example",
                    "timestamp": "10:00 AM",
                    "text": "Also see https://jira.hl7.org/browse/FHIR-12345 and spec",
                    "links": [
                        {"text": "FHIR-12345", "href": "https://jira.hl7.org/browse/FHIR-12345"},
                        {"text": "FHIR R5", "href": "https://hl7.org/fhir/R5/"},
                    ],
                    "observed_at": "2030-01-15T15:00:30+00:00",
                },
            ],
        )

        self._write_jsonl(
            "hands.jsonl",
            [
                {"type": "hand_raised", "timestamp": "2030-01-15T15:00:20+00:00", "participant": "Jordan Test"},
                {"type": "hand_lowered", "timestamp": "2030-01-15T15:00:27+00:00", "participant": "Jordan Test"},
            ],
        )

        self._write_jsonl(
            "roster_events.jsonl",
            [
                {"type": "present", "timestamp": "2030-01-15T15:00:00+00:00", "participants": ["Alex Example", "Taylor Sample"]},
                {"type": "joined", "timestamp": "2030-01-15T15:00:15+00:00", "participant": "Jordan Test"},
                {"type": "left", "timestamp": "2030-01-15T15:00:35+00:00", "participant": "Taylor Sample"},
            ],
        )

        (self.dom_dir / "roster.json").write_text(
            json.dumps({
                "version": 1,
                "attendees": ["Alex Example", "Jordan Test", "Taylor Sample"],
                "current_attendees": ["Alex Example", "Jordan Test"],
                "current_count": 2,
            }),
            encoding="utf-8",
        )

        summary = m.compile_call_record(
            output_path=self.output_path,
            transcript_path=self.transcript_path,
            dom_dir=self.dom_dir,
            title="FHIR-I Weekly Call",
            local_speaker="Josh Mandel",
            lag_seconds=2.5,
        )
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["transcript_lines"], 6)
        self.assertEqual(summary["attributed_remote_lines"], 4)
        self.assertEqual(summary["unattributed_remote_lines"], 1)
        self.assertEqual(summary["chat_messages"], 2)
        self.assertEqual(summary["shared_links"], 2)
        self.assertEqual(summary["hand_events"], 2)
        self.assertEqual(summary["roster_events"], 2)
        self.assertEqual(summary["attendees_count"], 3)

        md = self.output_path.read_text(encoding="utf-8")
        self.assertIn("# FHIR-I Weekly Call", md)
        self.assertIn("- **Date:** 2030-01-15", md)
        self.assertIn("- **Timezone:** UTC-05:00", md)
        self.assertIn("- **Attendees observed:** 3 (Alex Example, Jordan Test, Taylor Sample)", md)

        # Verify coalesced turn + overlap + chronological interleaving
        expected_order = [
            "**[10:00:05] Alex Example:** Welcome everyone to the weekly call. Today we have two Jira trackers. *(overlap: Taylor Sample)*",
            "> **[10:00:09] Chat — Taylor Sample:** Here is the Jira ticket — [FHIR-12345](https://jira.hl7.org/browse/FHIR-12345)",
            "**[10:00:12] Alex Example:** Let's start with the first one.",
            "*[10:00:15] Joined: Jordan Test*",
            "**[10:00:18] Josh Mandel:** Sounds good, sharing my screen now.",
            "*[10:00:20] Hand raised: Jordan Test*",
            "**[10:00:25] Jordan Test:** I have a quick question on scope.",
            "*[10:00:27] Hand lowered: Jordan Test*",
            "> **[10:00:30] Chat — Alex Example:** Also see https://jira.hl7.org/browse/FHIR-12345 and spec — [FHIR R5](https://hl7.org/fhir/R5/)",
            "*[10:00:35] Left: Taylor Sample*",
            "**[10:00:45] [Remote / unattributed]:** Anyone else seeing that issue?",
        ]
        positions = []
        for snippet in expected_order:
            pos = md.find(snippet)
            self.assertNotEqual(pos, -1, f"Missing expected timeline line: {snippet}\n---\n{md}")
            positions.append(pos)
        self.assertEqual(positions, sorted(positions), "Timeline entries are not in chronological order")

        # Verify Chat & Shared Links deduplication
        self.assertIn("## Chat & Shared Links", md)
        self.assertIn("### Shared Links", md)
        shared_section = md.split("### Shared Links", 1)[1].split("## Attendance & Activity Summary", 1)[0]
        self.assertEqual(shared_section.count("https://jira.hl7.org/browse/FHIR-12345"), 1)
        self.assertIn("https://hl7.org/fhir/R5/", shared_section)

        # Verify Attendance & Activity Summary + caveat footer
        self.assertIn("## Attendance & Activity Summary", md)
        self.assertIn("### Cumulative Roster", md)
        self.assertIn("### Join / Leave Log", md)
        self.assertIn("- **[10:00:15]** Joined: Jordan Test", md)
        self.assertIn("- **[10:00:35]** Left: Taylor Sample", md)
        self.assertIn("### Hand-Raise Log", md)
        self.assertIn("- **[10:00:20]** Hand raised: Jordan Test", md)
        self.assertIn("- **[10:00:27]** Hand lowered: Jordan Test", md)
        self.assertIn("not an authoritative formal vote record", md)

    def test_compile_dominant_preferred_over_tile_and_lag_offset(self):
        self.transcript_path.write_text(
            "[2030-01-15T15:00:10.000+00:00] [headphones] Testing lag offset.\n",
            encoding="utf-8",
        )
        # Span A (dominant) at 15:00:03..15:00:06, Span B (tile) at 15:00:03..15:00:06, Span C (dominant) at 15:00:08..15:00:10
        self._write_jsonl(
            "speakers.jsonl",
            [
                {"type": "dominant_span", "speaker": "Dominant Earlier", "start_iso": "2030-01-15T15:00:03+00:00", "end_iso": "2030-01-15T15:00:06+00:00"},
                {"type": "tile_span", "speaker": "Tile Earlier", "start_iso": "2030-01-15T15:00:03+00:00", "end_iso": "2030-01-15T15:00:06+00:00"},
                {"type": "dominant_span", "speaker": "Dominant Later", "start_iso": "2030-01-15T15:00:08+00:00", "end_iso": "2030-01-15T15:00:10+00:00"},
            ],
        )

        # With lag=5.5 -> est=15:00:04.5 -> matches Dominant Earlier (preferred over Tile Earlier)
        m.compile_call_record(
            output_path=self.output_path,
            transcript_path=self.transcript_path,
            dom_dir=self.dom_dir,
            lag_seconds=5.5,
        )
        md_early = self.output_path.read_text(encoding="utf-8")
        self.assertIn("**[15:00:10] Dominant Earlier:** Testing lag offset.", md_early)

        # With lag=1.0 -> est=15:00:09.0 -> matches Dominant Later (and does NOT spuriously mark overlap with non-overlapping Tile Earlier)
        m.compile_call_record(
            output_path=self.output_path,
            transcript_path=self.transcript_path,
            dom_dir=self.dom_dir,
            lag_seconds=1.0,
        )
        md_late = self.output_path.read_text(encoding="utf-8")
        self.assertIn("**[15:00:10] Dominant Later:** Testing lag offset.", md_late)
        self.assertNotIn("*(overlap:", md_late)

    def test_compile_graceful_with_missing_or_empty_optional_files(self):
        self.transcript_path.write_text(
            "[2030-01-15T15:00:05.000+00:00] [headphones] First remote line.\n"
            "[2030-01-15T15:00:07.000+00:00] [headphones] Second remote line.\n"
            "[2030-01-15T15:00:09.000+00:00] [microphone] Local reply.\n",
            encoding="utf-8",
        )
        # Empty speakers.jsonl and chat.jsonl; hands.jsonl, roster_events.jsonl, roster.json completely absent
        (self.dom_dir / "speakers.jsonl").write_text("", encoding="utf-8")
        (self.dom_dir / "chat.jsonl").write_text("\n", encoding="utf-8")

        summary = m.compile_call_record(
            output_path=self.output_path,
            transcript_path=self.transcript_path,
            dom_dir=self.dom_dir,
        )
        self.assertTrue(summary["ok"])
        self.assertEqual(summary["unattributed_remote_lines"], 2)
        self.assertEqual(summary["attributed_remote_lines"], 0)
        md = self.output_path.read_text(encoding="utf-8")
        self.assertIn("**[15:00:05] [Remote / unattributed]:** First remote line. Second remote line.", md)
        self.assertIn("**[15:00:09] Local microphone:** Local reply.", md)
        self.assertIn("*No chat messages recorded.*", md)
        self.assertIn("*No roster data recorded.*", md)
        self.assertIn("*No join/leave transitions recorded.*", md)
        self.assertIn("*No hand-raise transitions recorded.*", md)

        # Also works when --dom-dir does not exist at all
        out2 = self.root / "no-dom.md"
        summary2 = m.compile_call_record(
            output_path=out2,
            transcript_path=self.transcript_path,
            dom_dir=self.root / "nonexistent-dom",
        )
        self.assertTrue(summary2["ok"])
        self.assertTrue(out2.is_file())

    def test_compile_cli_end_to_end_and_validation(self):
        self.transcript_path.write_text(
            "[2030-01-15T15:00:05.000+00:00] [microphone] CLI test line.\n",
            encoding="utf-8",
        )
        run = subprocess.run(
            [
                sys.executable,
                str(SCRIPT_PATH),
                "compile",
                "--transcript",
                str(self.transcript_path),
                "--dom-dir",
                str(self.dom_dir),
                "--output",
                str(self.output_path),
                "--title",
                "CLI Title",
                "--local-speaker",
                "Chair Name",
                "--lag-seconds",
                "2.5",
            ],
            text=True,
            capture_output=True,
            check=True,
        )
        payload = json.loads(run.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["title"], "CLI Title")
        md = self.output_path.read_text(encoding="utf-8")
        self.assertIn("# CLI Title", md)
        self.assertIn("**[15:00:05] Chair Name:** CLI test line.", md)

        with self.assertRaises(m.GuardError):
            m.compile_call_record(
                output_path=self.output_path,
                transcript_path=self.transcript_path,
                lag_seconds=-1.0,
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
