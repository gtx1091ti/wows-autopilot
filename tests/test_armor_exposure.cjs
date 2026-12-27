'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {armorFor,plateContact,projection,salvoPattern,silhouette}=require('../wows_autopilot/armor_exposure.js');
const {projectileProfile}=require('../wows_autopilot/gunnery.js');
const {impactHull}=require('../wows_autopilot/impact_hull.js');
const {contactChange,salvoRisk}=require('../wows_autopilot/engagement_maneuver.js');
const facts=require('../assets/fleet/fire-profiles.json');
const roles=require('../assets/fleet/roles.json').roles;
const AP=4283417584,NC=4282333168,LAT=3539908432;
function body(id){
  const [l,b]=facts.ships[id].hull_m;
  return {axis:(l-b)*.001,beam:b*.001};
}
const own=h=>({x:0,n:0,h});
const ray={ammo:AP,travelKm:7,source:'a',slope:Math.tan(5*Math.PI/180),ux:0,un:-1,x:0,n:0,
  profile:projectileProfile(AP),eta:5,horizontalKmS:1.65,descending:[[-.36,-.6,52],[-.18,-.3,26],[0,0,0]]};

test('only measured fixed hulls and their matching dimensions can claim an armour benefit',()=>{
  const models=new Set();
  for(const role of Object.values(roles).filter(r=>r.solver==='secondary_surface')){
    for(const id of role.ships){
      const hull=body(id),a=armorFor(id,hull);
      assert.equal(a.parameter,id);
      models.add(a.data);
      assert.equal(armorFor(id,{...hull,beam:hull.beam+.006}),null);
      const pattern=salvoPattern(a,NC,AP,7);
      const near=silhouette(pattern,own(30),ray),beam=silhouette(pattern,own(60),ray);
      assert.ok(near.deflection>beam.deflection&&near.cost<beam.cost);
      assert.ok(near.cost>0&&near.cost<=near.area);
      assert.ok(silhouette(pattern,own(150),ray).cost<silhouette(pattern,own(120),ray).cost);
    }
  }
  assert.ok(models.size>=4);
  assert.equal(armorFor(-1,body(LAT)),null);
});

test('the same outer belt can be protective at an oblique contact and vulnerable when opened',()=>{
  const armor=armorFor(LAT,body(LAT));
  const a=plateContact(armor,ray,own(150)),b=plateContact(armor,ray,own(135));
  assert.equal(a.plateMm,180);
  assert.equal(b.plateMm,a.plateMm);
  assert.ok(a.fromNormal>60&&b.fromNormal<=45);
  assert.ok(a.deflection>.95&&b.deflection<.05);
  const end=plateContact(armor,ray,own(0));
  assert.equal(end.plateMm,25);
  assert.equal(end.overmatch,1);
  assert.equal(end.deflection,0);
  assert.equal(plateContact(armor,{...ray,profile:{type:'HE'}},own(150)),null);
  assert.equal(plateContact(armor,{...ray,descending:null},own(150)),null);
  assert.equal(plateContact(armor,{...ray,ammo:999},own(150)),null);
  assert.equal(plateContact(armor,{...ray,x:1},own(150)),null);
});

test('bow and stern stay distinct, and mirrored relative motion produces the same weighted exposure',()=>{
  const pattern=salvoPattern(armorFor(LAT,body(LAT)),NC,AP,7);
  const a=silhouette(pattern,{x:-.03,n:-.04,h:31.6},ray);
  const b=silhouette(pattern,{x:.03,n:-.04,h:328.4},ray);
  assert.ok(Math.abs(a.cost-b.cost)<1e-9);
  assert.ok(Math.abs(a.crossM-b.crossM)<1e-9);
  assert.notEqual(a.belt,silhouette(pattern,{x:-.03,n:-.04,h:148.4},ray).belt);
  const z=projection(own(0),0,-1,.01,-.1,0);
  assert.equal(Math.abs(z.x),10);
  assert.equal(plateContact(armorFor(LAT,body(LAT)),{...ray,slope:1},own(45)),null);
});

test('a plate benefit is observable without dropping an intersecting shot or authorizing another one',()=>{
  const h=impactHull(LAT,body(LAT));
  const path=a=>Array.from({length:33},()=>own(a));
  const bad=salvoRisk([ray],path(45),h),good=salvoRisk([ray],path(28),h);
  assert.deepEqual(bad.contact,good.contact);
  assert.ok(good.total<bad.total);
  const change=contactChange([ray],bad,good);
  assert.ok(change.shieldGain>.7);
  assert.equal(change.corrected,0);
  assert.equal(contactChange([ray],good,bad),null);
  const missing=salvoRisk([ray],path(28),{axis:h.axis,beam:h.beam});
  assert.deepEqual(missing.plates,[null]);
});

test('a speed displacement at exactly the same heading can move AP from a thin end onto the upper belt',()=>{
  const hull=impactHull(LAT,body(LAT));
  const pose=x=>Array.from({length:33},()=>({x,n:0,h:30}));
  const end=salvoRisk([ray],pose(-.08),hull);
  const upper=salvoRisk([ray],pose(-.03),hull);
  assert.deepEqual(end.aspects,upper.aspects);
  assert.equal(end.contact[0],1);
  assert.deepEqual(end.contact,upper.contact);
  assert.equal(end.plates[0].zone,'ends');
  assert.equal(end.plates[0].plateMm,25);
  assert.equal(upper.plates[0].zone,'upper');
  assert.equal(upper.plates[0].plateMm,32);
  assert.ok(upper.total<end.total);
  const benefit=contactChange([ray],end,upper);
  assert.ok(benefit.shieldGain>.8);
  assert.equal(benefit.apBefore,benefit.apAfter);
  assert.equal(contactChange([ray],upper,end),null);
});
