# Zulip research and authorized messages

Use Zulip to find earlier discussion, implementation feedback, and links to proposals during meeting research. Prefer an available Zulip connector when it provides the required operations; otherwise use `scripts/zulip_api.py`, which calls the Zulip REST API directly with Python's standard library.

## Credentials and local setup

This installation uses `https://chat.fhir.org`. The helper reads the INI credentials file at `hl7-meeting-assistant/.local/zuliprc`, resolved relative to its own script location. `.local/` is git-ignored. Keep the directory mode `0700` and file mode `0600`. This file contains the real key and must not be copied into skill packages, commits, notes, message bodies, or logs. Do not print it or pass its values as shell arguments. For another installation, obtain that user's Zulip configuration and supply its path with `--config`; never reuse these credentials for someone else.

The configuration has an `[api]` section with `site`, `email`, and `key`. The helper reads these internally and sends HTTP Basic authentication over HTTPS. It does not follow redirects or automatically retry writes.

## Search and read during a meeting

Run from the skill directory, or use the absolute script path:

```bash
python scripts/zulip_api.py search --channel smart --query 'ImagingStudy' --before 30
python scripts/zulip_api.py search --channel smart --topic 'Imaging Call — 2026-12-03'
python scripts/zulip_api.py read 639946929
```

`smart` is the SMART channel on chat.fhir.org (channel ID `179170`). Search the relevant channel/topic first, then broaden if needed. Do not assume imaging is the topic of every meeting. The query uses Zulip search syntax, including quoted phrases. Results contain raw Markdown, author, timestamp, topic, and a direct message link; timestamps are Unix seconds. `found_oldest` and `found_newest` indicate whether the returned window reaches the ends of the matching history. To page backward, use the oldest returned message ID as `--anchor` with `--before 40`; the anchor itself is excluded. To read surrounding context, use `--anchor MESSAGE_ID --before 10 --after 10`, then read the anchor separately if needed.

Follow promising hits into their discussion context and linked sources. A Zulip proposal or participant opinion is not an adopted meeting resolution. Cite the particular message and distinguish it from formal minutes or normative specification text. Search is read-only and does not require permission to post.

## Post or edit only when requested

Researching a meeting does not authorize sending Zulip messages. When the user requests publication, use their intended channel, topic, and scope. Write the exact Markdown to a UTF-8 body file outside the skill repository:

```bash
python scripts/zulip_api.py send --channel smart --topic 'Imaging Call — 2026-12-03' --body-file /tmp/zulip-message.md
```

For edits, read the existing message and save its exact `content` string to an expected-content file (without adding a newline), prepare the revised body, then:

```bash
python scripts/zulip_api.py edit MESSAGE_ID --expected-file /tmp/zulip-before.md --body-file /tmp/zulip-after.md
```

The helper checks for intervening edits before replacing content and verifies the saved content afterward. Zulip has no atomic compare-and-swap here: keep the read/edit interval short. Edits preserve message IDs and thread links. If the request times out or returns an uncertain result, inspect the topic or message before retrying; do not create duplicate posts. Keep returned IDs and URLs with the task's notes, outside the reusable skill.

For several review topics, post the individual topics first and then the main announcement linking them. Use direct message links once IDs exist. Keep proposed dispositions distinct from adopted decisions. If asked to mirror an agenda, compare against its current text and preserve substantive bullets; link the issue, commit, and relevant built specification as requested. Confluence links are not required. Built branch pages can change and show all branch proposals, while a commit isolates its own change.

API reference: [search/read messages](https://zulip.com/api/get-messages), [read one message](https://zulip.com/api/get-message), [send](https://zulip.com/api/send-message), [edit](https://zulip.com/api/update-message).
