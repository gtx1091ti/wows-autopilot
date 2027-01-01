'use strict';
// Client data is parsed as JSON and checked against the same receipt as the Python host.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const root=path.resolve(__dirname,'..'),schema='13699633';
const hash=bytes=>crypto.createHash('sha256').update(bytes).digest('hex');
const file=path.join(root,'output','client-profile.json');
const receipt=fs.existsSync(file)?JSON.parse(fs.readFileSync(file,'utf8')):null;
let home=root,build=schema,files=null;
if(receipt){
  if(receipt.format!==1||receipt.schema_build!==schema||!/^[1-9]\d{5,9}$/.test(receipt.build)||
     Number(receipt.build)<Number(schema)||!/^[0-9a-f]{64}$/.test(receipt.revision)||
     hash(fs.readFileSync(path.join(root,'assets/fleet/local-contact.json')))!==receipt.recipe)
    throw Error('unbound client version');
  const revision=path.join(root,'output/client-data/revisions',receipt.revision);
  const proof=fs.readFileSync(path.join(revision,'verified.json'));
  if(hash(proof)!==receipt.proof)throw Error('client revision changed');
  const data=JSON.parse(proof);
  if(!Object.keys(receipt).every(k=>k==='proof'||data.identity[k]===receipt[k]))
    throw Error('unverified client source');
  if(receipt.build!==schema){home=revision;build=receipt.build;files=data.files;}
}
const loaded=new Map();
function fleet(name){
  if(loaded.has(name))return loaded.get(name);
  if(!/^[a-z-]+$/.test(name))throw Error('invalid fleet table');
  const key='assets/fleet/'+name+'.json',raw=fs.readFileSync(path.join(home,key));
  if(files&&hash(raw)!==files[key])throw Error('invalid fleet file '+name);
  const data=JSON.parse(raw);
  if(data.build!==build||receipt&&data.source_sha256!==receipt.source)
    throw Error('inconsistent fleet revision '+name);
  loaded.set(name,data);
  return data;
}
function calibrated(actual,reference){
  return receipt ? actual===build && reference===schema : actual===reference;
}
module.exports={build,schema,fleet,home,root,calibrated};
