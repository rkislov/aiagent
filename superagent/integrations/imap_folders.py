"""IMAP LIST parsing and mailbox names for sessions without UTF8=ACCEPT."""
import base64
import re

_LIST = re.compile(rb'\(([^)]*)\)\s+(?:NIL|"(?:\\.|[^"\\])*")\s+(.+)', re.I)
_SPECIAL = {'sent', 'drafts', 'archive', 'junk', 'trash', 'all', 'flagged'}


def encode_mailbox(name):
    def encode(match):
        data = match[0].encode('utf-16-be')
        return '&' + base64.b64encode(data, altchars=b'+,').decode().rstrip('=') + '-'
    return re.sub(r'[^\x20-\x7e]+', encode, name.replace('&', '&-'))


def _decode_mailbox(data):
    def decode(match):
        chunk = match[1]
        if not chunk:
            return '&'
        raw = base64.b64decode(chunk + '=' * (-len(chunk) % 4), altchars=b'+,', validate=True)
        return raw.decode('utf-16-be')
    return re.sub(r'&([A-Za-z0-9+,]*)-', decode, data.decode('ascii'))


def parse_folders(rows):
    folders = {}
    for row in rows:
        literal = isinstance(row, tuple)
        line = row[0] if literal else row
        if not line:
            continue
        match = _LIST.fullmatch(line)
        if not match:
            continue
        flags = {f.lower().lstrip(b'\\') for f in match[1].split()}
        if flags.intersection({b'noselect', b'nonexistent'}):
            continue
        name = match[2]
        if literal:
            if name != b'{' + str(len(row[1])).encode() + b'}':
                continue
            name = row[1]
        elif name.startswith(b'"'):
            if not name.endswith(b'"'):
                continue
            name = re.sub(rb'\\(["\\])', rb'\1', name[1:-1])
        try:
            name = _decode_mailbox(name)
        except ValueError:
            continue
        if not name.strip() or re.search(r'[\x00-\x1f\x7f]', name):
            continue
        if name.upper() == 'INBOX':
            name = 'INBOX'
        role = next((role for role in sorted(_SPECIAL) if role.encode() in flags), None)
        folders[name] = {'name': name, 'role': 'inbox' if name == 'INBOX' else role}
    return list(folders.values())
