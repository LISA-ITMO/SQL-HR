'use strict';
// Fixture only in memory. Never emit real text or write synthetic assessments.
const fs = require('node:fs'), path = require('node:path');
const {validate} = require('../e04/validate.cjs');
const read = f => JSON.parse(fs.readFileSync(f, 'utf8'));
const base = path.join(process.argv[2], 'E05');
const check = require('node:assert/strict');
let passed=0, rejected=0, documents=0;
try {
  for (const row of read(path.join(base,'extended_30.json'))) {
    const input=read(path.join(base,row.application_id+'.json'));
    const p=read(path.join(__dirname,'../e04/p001.json'));
    Object.assign(p,input);
    p.profile.candidate_id=p.answer.candidate_id=p.application.candidate_id;
    function bind(ev,doc,s) {
      const chars=Array.from(s.text);
      const start=chars.findIndex(c=>c.trim());
      check(start>=0);
      const end=Math.min(start+70,chars.length);
      ev.quote=chars.slice(start,end).join('');
      ev.source={document_id:doc.document_id,filename:doc.filename,
        document_type:doc.document_type,text_version:doc.text_version,
        field:s.field,page:s.page,start,end};
    }
    const [cv,form]=p.documents, [first,second]=p.answer.evidence;
    bind(first,cv,cv.segments[0]);
    bind(second,form,form.segments[0]);
    for (const [i,doc] of p.documents.entries()) {
      documents++;
      for (const segment of doc.segments) {
        const ev=p.answer.evidence[i];
        bind(ev,doc,segment);
        check(validate(p));
        passed++;
        const original=ev.quote;
        ev.quote=(original.startsWith('X')?'Y':'X')+original.slice(1);
        check.throws(()=>validate(p));
        ev.quote=original;
        rejected++;
      }
    }
  }
  check(passed>0);
  if (process.argv.includes('--stats')) {
    console.log(JSON.stringify({documents, accepted:passed, tampered:rejected, stale:0}));
  } else console.log('E04 accepted',passed,'rejected tampered',rejected);
} catch {console.log('E04 failure after',passed);process.exitCode=1;}
