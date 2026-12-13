"""Persist a requested probe pause without deploying pending telemetry fields.

Only applies the tested startup guard to the manifest-verified installed source.
Does not control the game, reload a live mod, or resume collection.
"""
import hashlib
import json
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
STARTUP="events.onBattleShown(battle_shown)\nevents.onBattleQuit(battle_quit)\nHANDLE = callbacks.perTick(tick)\ntick()"


def main():
    manifest_path=ROOT/'output/telemetry-installation.json'
    manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
    directory=Path(manifest['probe_directory']).resolve()
    expected=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe').resolve()
    if directory!=expected:raise ValueError('unexpected installation target')
    installed=directory/'Main.py';previous=installed.read_bytes()
    before_hash=hashlib.sha256(previous).hexdigest()
    if before_hash!=manifest['source_sha256']:raise ValueError('installed source differs from manifest')
    text=previous.decode('utf-8').replace('\r\n','\n')
    source=(ROOT/'sandbox/TelemetryProbe/Main.py').read_text(encoding='utf-8')
    guard=source[source.index('HANDLE = None\nif utils.isFile(ROOT + \'/pause.json\'):'):source.index('\n\n\ndef onDel():')]
    if text.count(STARTUP)!=1:raise ValueError('expected original startup block not found')
    modified=text.replace(STARTUP,guard)
    compile(modified,str(installed),'exec')
    stamp=datetime.now(timezone.utc).isoformat()
    backup=ROOT/'evidence/telemetry'/('source-'+before_hash+'.py')
    if backup.exists() and backup.read_bytes()!=previous:raise ValueError('backup mismatch')
    backup.write_bytes(previous)
    pause={'paused':True,'requested_at_utc':stamp,'reason':'explicit user request',
           'resume_requires_user_confirmation':True}
    (directory/'pause.json').write_text(json.dumps(pause,indent=2),encoding='utf-8')
    staged=directory/'Main.py.pause-staging'
    staged.write_bytes(modified.encode('utf-8'))
    staged.replace(installed)
    manifest.update(source_sha256=hashlib.sha256(installed.read_bytes()).hexdigest(),
                    sampling_paused=True,pause_requested_at_utc=stamp,
                    installed_change='persistent startup pause guard only; pending fire-control fields not deployed')
    manifest_path.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    report={'requested_pause':pause,'installed_source_sha256':manifest['source_sha256'],
            'previous_source_sha256':before_hash,'source_backup':str(backup),
            'pending_telemetry_fields_deployed':False,'runtime_reload_requested':False,
            'resume_requires_user_confirmation':True}
    (ROOT/'output/telemetry-pause.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
