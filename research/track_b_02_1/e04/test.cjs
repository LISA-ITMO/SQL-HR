'use strict';

const {validate} = require('./validate.cjs');
const fixture = require('./p001.json');
const fs = require('node:fs');
const original = require('./expected.json');
const protocol = __dirname + '/../../../docs/track-b/paper_02.1/method/output_example.md';
if (fs.existsSync(protocol)) {
  const example = fs.readFileSync(protocol, 'utf8');
  require('node:assert/strict').deepEqual(original, JSON.parse(example.split('```json')[1].split('```')[0]));
}

let count = 0;
function test(name, change, error) {
  const data = JSON.parse(JSON.stringify(fixture));
  change(data, data.answer, data.answer.evidence[0].source);
  try {
    validate(data);
  } catch (e) {
    if (!error || !e.message.includes(error)) throw new Error(name + ': ' + e.message);
    count++;
    return;
  }
  if (error) throw new Error(name + ': accepted invalid data');
  count++;
}

test('documented P001', (data, a) => {
  require('node:assert/strict').deepEqual(a, original, 'answer differs from output_example.md');
  if (a.assessment.state !== 'PARTIAL' || a.criteria[2].status !== 'NOT_SUPPORTED'
      || a.extracted_facts.some(f => f.supported_criteria.includes('C3'))) {
    throw new Error('incorrect attribution for C3');
  }
});
test('second role', d => d.application.roles.push('Data Analyst'));
test('Unicode code points and exclusive end', (d, a, s) => {
  d.documents[0].segments[0].text = '🧪Же\u0301😺!';
  a.evidence[0].quote = 'е\u0301😺';
  s.start = 2;
  s.end = 5;
});
test('offset local to field', (d, a) => {
  d.documents[1].segments.unshift({page: null, field: 'Другое', text: 'Не считать'});
  a.evidence[1].quote = 'проекте';
  a.evidence[1].source.start = 2;
  a.evidence[1].source.end = 9;
});
test('empty', (d,a,s) => { s.start = s.end; }, 'invalid interval');
test('reversed', (d,a,s) => { s.start = 5; s.end = 4; }, 'invalid interval');
test('negative', (d,a,s) => { s.start = -1; }, 'invalid integer');
test('boolean', (d,a,s) => { s.start = false; }, 'invalid integer');
test('float', (d,a,s) => { s.start = 1.5; }, 'invalid integer');
test('past end', (d,a,s) => s.end++, 'invalid interval');
test('shift start', (d,a,s) => s.start++, 'quote mismatch');
test('shift end', (d,a) => a.evidence[1].source.end--, 'quote mismatch');
test('whitespace', (d,a) => { a.evidence[0].quote = ' '; }, 'blank string');
test('changed source', d => { d.documents[0].segments[0].text = 'X'.repeat(118); }, 'quote mismatch');
test('page', (d,a,s) => s.page++, 'unknown page or field');
test('field', (d,a) => { a.evidence[1].source.field = 'X'; }, 'unknown page or field');
test('both locators', (d,a,s) => { s.field = 'X'; }, 'expected only page');
test('neither locator', (d,a) => { a.evidence[1].source.field = null; }, 'expected only field');
test('version', (d,a,s) => { s.text_version = 'v2'; }, 'text_version');
test('filename', (d,a,s) => { s.filename = 'other.pdf'; }, 'filename');
test('ambiguous page', d => d.documents[0].segments.push(d.documents[0].segments[0]), 'duplicate page');
test('duplicate ID', (d,a) => a.evidence.push(a.evidence[0]), 'duplicate ID');
test('wrong profile', (d,a) => { a.candidate_id = 'X'; }, 'candidate_id');
test('wrong application', d => { d.documents[0].application_id = 'X'; }, 'application_id');
test('wrong requirement', (d,a) => { a.requirement_id = 'X'; }, 'requirement_id');
test('missing metadata', (d,a) => delete a.metadata, 'missing property');
test('extra property', d => { d.profile.email = 'X'; }, 'unexpected property');
test('status mismatch', (d,a) => a.assessment.covered_criteria.push('C3'), 'criterion status mismatch');
test('missing criterion', (d,a) => a.assessment.missing_criteria.pop(), 'required criterion omitted');
test('incomplete citation chain', (d,a) => a.criteria[0].evidence_ids.pop(), 'missing fact evidence');
test('support without consideration', (d,a) => a.criteria[0].fact_ids.pop(), 'supporting fact not considered');

const unknown = {
  document: a => { a.evidence[0].source.document_id = 'X'; },
  project: a => { a.extracted_facts[0].project_id = 'X'; },
  factEvidence: a => a.extracted_facts[0].evidence_ids.push('X'),
  supported: a => a.extracted_facts[0].supported_criteria.push('X'),
  criterion: a => { a.criteria[2].criterion_id = 'X'; },
  fact: a => a.criteria[2].fact_ids.push('X'),
  criterionEvidence: a => a.criteria[2].evidence_ids.push('X'),
  assessmentEvidence: a => a.assessment.evidence_ids.push('X'),
  covered: a => a.assessment.covered_criteria.push('X'),
  missing: a => a.assessment.missing_criteria.push('X'),
  conflict: a => a.assessment.conflicts.push({evidence_ids: ['X'], reason: 'test'}),
  counter: a => a.assessment.counterevidence.push({evidence_ids: ['X'], reason: 'test'})
};
for (const [name, change] of Object.entries(unknown)) {
  test('unknown ' + name, (d,a) => change(a), 'unknown ID');
}
console.log('OK: ' + count + ' tests');
