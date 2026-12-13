"""Export effective own repair values from a saved, immutable observation."""
import hashlib,json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
source=root/'evidence/telemetry/trials/moving-aim-20261204T122043193916Z/frames.jsonl'
payload=source.read_bytes();frame=json.loads(payload.splitlines()[0]);own=frame['own_ship']
repair=next(c for c in own['consumables'] if c['icon']=='PCY010_RegenCrewPremium')
health=own['health']
profile={'schema':1,'ownParameterId':4074714928,'source':str(source.relative_to(root)),
 'source_sha256':hashlib.sha256(payload).hexdigest(),'observed_effective_values_not_revalidated_live':True,
 'repair':{'maxHealth':health['maxHealth'],'charges':repair['num'],'durationSeconds':health['regenWorkTime'],
  'healPerUsage':health['regenPerUsage'],'cooldownSeconds':80,'recoverableNormalFraction':.5,
  'source':'saved own UI effective charges/action/heal; base cooldown and normal-damage fraction from referenced mechanics'},
 'reference_sources':['https://wiki.worldofwarships.com/Ship%3ASchlieffen','https://wiki.worldofwarships.com/Ship%3ARepair_Party_Data'],
 'assumed_fields':['cooldownSeconds: base value, dynamic reductions not modelled','recoverableNormalFraction: incoming surrogate lacks damage-zone classification']}
(root/'output/recorded-support-profile.json').write_text(json.dumps(profile,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(profile['repair']))
