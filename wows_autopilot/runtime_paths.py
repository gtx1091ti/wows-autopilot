"""Runtime paths for the supported Windows client and immutable calibration evidence."""
import os
from pathlib import Path, PureWindowsPath

BUILD = '13699633'


def game_root():
    root = Path(os.environ.get('WOWS_GAME_ROOT', 'D:/Games/World_of_Warships'))
    if not root.is_absolute() and not PureWindowsPath(root).is_absolute():
        raise ValueError('WOWS_GAME_ROOT must be an absolute game installation directory')
    return root


def replay_directory():
    if 'WOWS_GAME_ROOT' in os.environ:
        return game_root() / 'replays' / 'WoWSAutopilot'
    return None


def build_directory():
    from .client_data.profile import build
    return game_root() / 'bin' / build()


def game_executable():
    return build_directory() / 'bin64' / 'WorldOfWarships64.exe'


def probe_directory():
    return build_directory() / 'res_mods' / 'PnFMods' / 'TelemetryProbe'


def reviewed_evidence(root, recorded_path):
    """Read migrated evidence inside this checkout, preserving original review hashes."""
    root = Path(root).resolve()
    recorded = PureWindowsPath(recorded_path)
    for base in (PureWindowsPath(root), PureWindowsPath('D:/code/wows_autopilot')):
        if recorded.is_relative_to(base):
            recorded = recorded.relative_to(base)
            break
    if recorded.parts[:2] != ('evidence', 'telemetry') or '..' in recorded.parts:
        raise ValueError('unexpected evidence directory')
    path = root.joinpath(*recorded.parts).resolve()
    if not path.is_relative_to(root/'evidence/telemetry'):
        raise ValueError('unexpected evidence directory')
    return path
