"""Read-only overlap check for the currently installed res_mods. No user data."""
from pathlib import Path
import argparse
import json
import sys
from xml.etree import ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from solver import BUILD,ROOT,UI_ENTRIES,FOCUS_ENTRIES,installed_mode


def scan(base):
    base=Path(base).resolve(strict=True)
    own=ROOT/'sandbox/AutoTask/gui/unbound/mods/AutoTask/port.xml'
    classes={el.get('className') for el in ET.parse(own).getroot().findall('block') if el.get('className')}
    mode=installed_mode(base)
    findings=[]
    def note(level,kind,path,**extra):
        findings.append(dict(level=level,kind=kind,path=path,**extra))
    def xml(p):
        if not p.resolve().is_relative_to(base) or p.stat().st_size>8*1024*1024:
            raise ValueError('untrusted path or oversize XML')
        return ET.fromstring(p.read_bytes())
    settings=base/'gui/uss_settings.xml'
    registrations=[]
    if settings.is_file():
        try:
            mods=xml(settings).findall('mods')
            if len(mods)!=1:raise ValueError('ambiguous mods section')
            registrations=[(node.tag,(node.text or '').strip().replace('\\','/')) for node in mods[0]]
        except (OSError,ValueError,ET.ParseError):
            note('error','settings_unreadable','gui/uss_settings.xml')
    for tag,value in UI_ENTRIES:
        n=registrations.count((tag,value))
        if n!=int(mode=='internal'):
            note('error','registration_count',value,actual=n)
    if (base.parent/'idx/gui.idx').is_file():
        for tag,value in FOCUS_ENTRIES:
            path=base/'gui'/value[3:]
            if registrations.count((tag,value))!=1 or not path.is_file() or not path.resolve().is_relative_to(base) or path.read_bytes()!=(ROOT/'sandbox/AutoTask/focus'/path.name).read_bytes():
                note('error','input_bridge_missing_or_changed',value)
    for tag,value in registrations:
        if tag!='xmlfile' or (tag,value) in UI_ENTRIES+FOCUS_ENTRIES:continue
        if not value.startswith('../unbound/mods/'):continue
        p=(settings.parent/'unbound'/value).resolve()
        if not p.is_relative_to((base/'gui/unbound/mods').resolve()) or not p.is_relative_to(base):
            note('warning','outside_mod_directory','gui/uss_settings.xml')
            continue
        name=p.relative_to(base).as_posix()
        try:
            names={e.get('className') for e in xml(p).findall('block')}
            if names & {'SettingsButtonPort','SmallModalWindow','ModalWindowParagonsDropBranch'}:note('warning','input_bridge_overlap',name)
            shared=classes.intersection(names)
            if shared:note('error' if mode=='internal' else 'info','port_class_overlap',name,classes=sorted(shared))
        except (OSError,ValueError,ET.ParseError):
            note('warning','mod_xml_unreadable',name)
    for name in ('AutoTask','TelemetryProbe','PortObserver'):
        rel='PnFMods/'+name+'/Main.py'
        p=base/rel
        if not p.is_file():note('error','component_missing',rel)
        elif not p.resolve().is_relative_to(base) or p.stat().st_size>2**20 or p.read_bytes()!=(ROOT/'sandbox'/name/'Main.py').read_bytes():
            note('warning','different_version_or_same_name',rel)
    if (base.parent/'idx/gui.idx').is_file():
        from wows_autopilot.container_page import PAGE, RECEIPT, page_files
        try:
            expected=page_files(base, ROOT/'sandbox/AutoTask/daily_containers.js')
            if PAGE not in expected:
                note('warning','daily_containers_unavailable',PAGE)
            elif (not (base/PAGE).is_file() or (base/PAGE).read_bytes()!=expected[PAGE]
                  or not (base/RECEIPT).is_file() or (base/RECEIPT).read_bytes()!=expected[RECEIPT]):
                note('warning','daily_containers_changed',PAGE)
        except (OSError, ValueError):
            note('warning','daily_containers_unknown',PAGE)
    if mode=='external' and (base.parent/'idx/gui.idx').is_file():
        from wows_autopilot.native_carousel import CAROUSEL, selection_files
        if not (base/CAROUSEL).is_file():
            note('error','missing_native_carousel',CAROUSEL)
        else:
            try:selection_files(base,mode)
            except (OSError,ValueError):note('error','changed_native_carousel',CAROUSEL)
    if not (base/'PnFModsLoader.py').is_file():note('error','loader_missing','PnFModsLoader.py')
    for rel in ('gui/unbound/markup.xml','gui/unbound/styles.xml','gui/unbound2/pc/port','cameras.xml','camera.xml'):
        if (base/rel).exists():note('review','shared_layout_or_camera',rel)
    return dict(control_mode=mode,registered_xml=sum(tag=='xmlfile' for tag,_ in registrations),
                findings=findings,files_changed=0)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('game',type=Path)
    args=cli.parse_args()
    print(json.dumps(scan(args.game/'bin'/BUILD/'res_mods'),ensure_ascii=False,indent=2))
