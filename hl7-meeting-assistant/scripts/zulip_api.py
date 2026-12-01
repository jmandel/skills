#!/usr/bin/env python3
"""Bounded Zulip research and explicitly requested message writes (stdlib only)."""
import argparse
import base64
import configparser
import json
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / '.local' / 'zuliprc'


class Client:
    def __init__(self, config):
        cfg = configparser.ConfigParser(interpolation=None)
        if not cfg.read(config):
            raise ValueError('Zulip credentials file is missing; see references/zulip.md')
        api = cfg['api']
        self.site = api['site'].rstrip('/')
        if urllib.parse.urlsplit(self.site).scheme != 'https':
            raise ValueError('Zulip site must use HTTPS')
        self.auth = base64.b64encode((api['email'] + ':' + api['key']).encode()).decode()

    def request(self, path, data=None, method='GET'):
        encoded = urllib.parse.urlencode(data or {})
        url = self.site + '/api/v1/' + path
        if method == 'GET':
            url += '?' + encoded
        req = urllib.request.Request(
            url, data=encoded.encode() if method != 'GET' else None,
            headers={'Authorization': 'Basic ' + self.auth}, method=method)
        # Never forward credentials through a redirect to a different host.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        try:
            with urllib.request.build_opener(NoRedirect()).open(req, timeout=30) as response:
                result = json.load(response)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f'Zulip returned HTTP {e.code}; no automatic retry') from None
        except urllib.error.URLError:
            raise RuntimeError('Zulip connection failed; check server state before retrying a write') from None
        if result.get('result') != 'success':
            raise RuntimeError('Zulip did not confirm success; check server state before retrying')
        return result

    def read(self, message_id):
        return self.request(f'messages/{message_id}', {'apply_markdown': 'false'})['message']

    def compact(self, message):
        result = {k: message.get(k) for k in (
            'id', 'sender_full_name', 'timestamp', 'display_recipient', 'subject', 'content')}
        result['url'] = self.site + '/#narrow/near/' + str(message['id'])
        if message.get('stream_id') is not None:
            result['url'] = (self.site + '/#narrow/channel/' + str(message['stream_id'])
                             + '/near/' + str(message['id']))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest='command', required=True)
    search = sub.add_parser('search', help='Search channel/topic/text; read-only')
    search.add_argument('--channel')
    search.add_argument('--topic')
    search.add_argument('--query')
    search.add_argument('--anchor', default='newest')
    search.add_argument('--before', type=int, default=40)
    search.add_argument('--after', type=int, default=0)
    read = sub.add_parser('read', help='Read raw Markdown and metadata')
    read.add_argument('message_id', type=int)
    send = sub.add_parser('send', help='Post only when user has requested it')
    send.add_argument('--channel', required=True)
    send.add_argument('--topic', required=True)
    send.add_argument('--body-file', type=Path, required=True)
    edit = sub.add_parser('edit', help='Edit an authorized message with a stale-content check')
    edit.add_argument('message_id', type=int)
    edit.add_argument('--expected-file', type=Path, required=True,
                      help='Exact current raw content, saved from read')
    edit.add_argument('--body-file', type=Path, required=True)
    args = parser.parse_args()
    client = Client(args.config)
    if args.command == 'search':
        if not (0 <= args.before <= 100 and 0 <= args.after <= 100):
            parser.error('before and after must each be between 0 and 100')
        narrow = [{'operator': op, 'operand': value} for op, value in (
            ('channel', args.channel), ('topic', args.topic), ('search', args.query)) if value]
        if not narrow:
            parser.error('Provide a channel, topic, or query to bound the search')
        result = client.request('messages', {
            'narrow': json.dumps(narrow), 'anchor': args.anchor,
            'num_before': args.before, 'num_after': args.after,
            'apply_markdown': 'false', 'include_anchor': 'false'})
        output = {k: result.get(k) for k in ('found_oldest', 'found_newest')}
        output['messages'] = [client.compact(m) for m in result['messages']]
    elif args.command == 'read':
        output = client.compact(client.read(args.message_id))
    else:
        content = args.body_file.read_text()
        if not content.strip():
            parser.error('Message body is empty')
        if args.command == 'edit':
            if client.read(args.message_id)['content'] != args.expected_file.read_text():
                raise RuntimeError('Message changed since drafting; re-read and preserve intervening edits')
            client.request(f'messages/{args.message_id}', {'content': content}, 'PATCH')
            message_id = args.message_id
        else:
            result = client.request('messages', {
                'type': 'stream', 'to': args.channel, 'topic': args.topic, 'content': content}, 'POST')
            message_id = result['id']
        # Print the confirmed ID before readback so a readback failure cannot hide a successful write.
        print(json.dumps({'written_message_id': message_id}), flush=True)
        message = client.read(message_id)
        if message['content'] != content:
            raise RuntimeError('Write readback differs; inspect the message before another edit')
        output = client.compact(message)
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, RuntimeError, OSError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        sys.exit(1)
