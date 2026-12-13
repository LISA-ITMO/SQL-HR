'use strict';
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {validate}=require('../e04/validate.cjs');
const dir=path.join(process.argv[2],'edition');
const get=f=>JSON.parse(fs.readFileSync(path.join(dir,f),'utf8'));
let n=0, documents=0, tampered=0, stale=0;
try {
  const ids=get('extended_30.json');
  assert.equal(ids.length,30);
  for(const id of ids){
    const sample=JSON.parse(fs.readFileSync(path.join(__dirname,'../e04/p001.json'),'utf8'));
    Object.assign(sample,get(id+'.json'));
    sample.profile.candidate_id=sample.answer.candidate_id=id;
    function bind(i,s){
      const d=sample.documents[i], ev=sample.answer.evidence[i];
      const chars=Array.from(s.text);
      const start=chars.findIndex(c=>c.trim());
      assert(start>=0);
      const end=Math.min(start+70,chars.length);
      ev.quote=chars.slice(start,end).join('');
      ev.source={document_id:d.document_id,filename:d.filename,document_type:d.document_type,
         text_version:d.text_version,field:s.field,page:s.page,start,end};
      return ev;
    }
    sample.documents.forEach((d,i)=>bind(i,d.segments[0]));
    sample.documents.forEach((d,i)=>{
      documents++;
      for(const s of d.segments){
        const ev=bind(i,s);
        assert(validate(sample));
        const old=ev.quote;
        ev.quote=old.startsWith('Z')?'X':'Z';
        assert.throws(()=>validate(sample));
        ev.quote=old;
        tampered++;
        ev.source.text_version='stale';
        assert.throws(()=>validate(sample));
        ev.source.text_version=d.text_version;
        stale++;
        n++;
      }
    });
  }
  if (process.argv.includes('--stats')) {
    console.log(JSON.stringify({documents, accepted:n, tampered, stale}));
  } else console.log('E04 accepted',n,'rejected',tampered+stale);
} catch {console.log('E04 failed after',n);process.exitCode=1;}
