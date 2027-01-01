"""Program version, numeric account id and launch entry for the battle log.

Support evidence only. Never a nickname, never a decision input, and a
missing or unreadable source must not delay or stop a battle.
"""
import json
from pathlib import Path
import re
import time

from .error_log import installed_version

# The client keeps one chat preference file per account that has logged in.
PROFILE = re.compile(r'chat_pref_(\d{4,19})_([a-z0-9]{1,24})\.', re.I)
MAX_AGE = 30.


def _account(task_state, now):
    if not isinstance(task_state, dict) or task_state.get('schema') != 3:
        return None
    at, account = task_state.get('at'), task_state.get('account')
    if type(at) not in (int, float) or not -5 <= now-at <= MAX_AGE or not isinstance(account, dict):
        return None
    number = account.get('id')
    if type(number) not in (int, float) or not 0 < number < 2**53 or number != int(number):
        return None
    realm = account.get('realm')
    return int(number), realm[:24] if isinstance(realm, str) and realm else None


def _profile_account(profile):
    # Its write time does not prove who is logged in now. Use the file name
    # only if this installation has ever seen exactly one account.
    found = {(int(m[1]), m[2]) for p in profile.iterdir() if (m := PROFILE.match(p.name))}
    return found.pop() if len(found) == 1 else None


def recorder_identity(root, task_path, profile, *, now=None):
    result = dict(version='unknown', account_id=None, realm=None, account_source=None, entry=None)
    try:
        result['version'] = installed_version(Path(root))
    except (OSError, ValueError):
        pass
    now = time.time() if now is None else now
    def from_client():
        state = json.loads(Path(task_path).read_bytes())
        if isinstance(state, dict) and state.get('control_mode') in ('external', 'internal'):
            result['entry'] = state['control_mode']
        return _account(state, now)
    for source, read in (('client', from_client), ('profile', lambda: _profile_account(Path(profile)))):
        try:
            account = read()
        except (OSError, ValueError, TypeError):
            continue
        if account:
            result.update(account_id=account[0], realm=account[1], account_source=source)
            break
    return result
