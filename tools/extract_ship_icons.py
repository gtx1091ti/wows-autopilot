"""Extract the client's ship-class marker icons for the read-only sandbox page; never modifies the client."""
import argparse
import re
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,'D:/code/wows_battle_intel')
from client_resources import Resources

PATTERN=re.compile(r'gui/battle_hud/markers/ship/icon_(?:(ally|enemy|white|division|sunk|enemy_sunk)_)?(destroyer|cruiser|battleship|aircarrier|submarine|auxiliary)\.png')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build',default='13699633')
    parser.add_argument('--game',type=Path,default=Path('D:/Games/World_of_Warships'))
    args=parser.parse_args()
    gui=Resources(args.game,args.build,'gui');count=0
    for name in gui.files:
        if not PATTERN.fullmatch(name):continue
        payload=gui.read(name)
        if not payload.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('unexpected icon payload: '+name)
        destination=ROOT/'assets/ui'/args.build/name;destination.parent.mkdir(parents=True,exist_ok=True)
        destination.write_bytes(payload);count+=1
    print('extracted',count,'icons')


if __name__=='__main__':main()
