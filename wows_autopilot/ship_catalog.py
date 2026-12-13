"""Join live UI entities to static ship entries by verified parameter ID only."""
import json
from pathlib import Path


class ShipCatalog:
    def __init__(self,directory):
        self.directory=Path(directory)
        self.build=self.directory.name
        self.index=json.loads((self.directory/'ship-index.json').read_text(encoding='utf-8'))

    def attach(self,frame):
        if frame.get('game_version','').split(',')[-1].strip()!=self.build:
            raise ValueError('runtime and static catalog builds differ')
        result=[]
        for ship in frame.get('visible_ships',[]):
            binding=ship.get('parameter_binding') or {}
            identity=binding.get('parameter_id')
            item={'ui_id':ship.get('uiId'),'parameter_id':None,'static':None,'issue':None}
            if (binding.get('source')!='avatar.ship.ref.ship.id' or
                binding.get('ui_id')!=ship.get('uiId') or type(identity) is not int):
                item['issue']='missing verified entity reference'
            elif str(identity) not in self.index:
                item['issue']='parameter ID absent from current catalog'
            else:
                entry=self.index[str(identity)]
                if entry['kind']!=ship.get('subtype'):
                    item['issue']='runtime and static ship kinds disagree'
                else:
                    item['parameter_id']=identity;item['static']=entry
                    path=self.directory/(entry['parameter_name']+'.json')
                    item['combat_bundle_available']=path.is_file()
            result.append(item)
        return result

    def roster(self,frame):
        if frame.get('game_version','').split(',')[-1].strip()!=self.build:
            raise ValueError('runtime and static catalog builds differ')
        result=[]
        for row in frame.get('roster_parameters',[]):
            binding=row.get('binding') or {}
            identity=binding.get('parameter_id')
            if (binding.get('source')!='avatar.ship.ref.ship.id' or
                binding.get('ui_id')!=row.get('ui_id') or type(identity) is not int):
                continue
            entry=self.index.get(str(identity))
            if entry is None:continue
            result.append({'ui_id':row['ui_id'],'team_id':row['team_id'],
                           'parameter_id':identity,'static':entry,
                           'evidence':'public_roster_ship_reference'})
        return result
