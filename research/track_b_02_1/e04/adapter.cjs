'use strict';
// A02/A03 работают с плоскими документами. Ответ из учебного пакета в запрос не попадает.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {validate, validateInput} = require('./validate.cjs');
const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
function write(file, value) {
  if (/^(\\\\|\/\/)/.test(file)) throw Error('local output only');
  let dir = fs.realpathSync(path.dirname(file));
  while (true) {
    if (dir === __dirname || fs.existsSync(path.join(dir, '.git'))) throw Error('private output only');
    if (path.dirname(dir) === dir) break;
    dir = path.dirname(dir);
  }
  fs.writeFileSync(file, JSON.stringify(value, null, 2), {flag: 'wx', mode: 0o600});
}

function input(data) {
  validateInput(data);
  const r = data.requirement;
  return {
    candidate_id: data.profile.candidate_id, role: r.role, krm_version: r.krm_version,
    rubric_version: r.rubric_version,
    documents: data.documents.flatMap(({application_id, segments, ...doc}) =>
      segments.map(s => ({...doc, ...s}))),
    requirement: {requirement_id: r.requirement_id, competency_id: r.competency_id,
      target_level: r.target_level, criteria: r.criteria}
  };
}

function result(data, raw) {
  const {metadata, ...body} = raw;
  const {run_id, pipeline, rubric_version, run_status, rules_version = null} = metadata;
  if (!['B1', 'B2', 'B3', 'A03'].includes(pipeline) || run_status !== 'success')
    throw Error('unexpected runner or unsuccessful run');
  const answer = {...body, metadata: {run_id, pipeline, rubric_version, run_status, rules_version}};
  const {conditions, ...source} = data;
  const packet = {...source, answer};
  validate(packet);
  return packet;
}

function pack(folder, id, rid) {
  const profile = read(path.join(folder, id + '.json'));
  const {source: s, pilot: p} = read(path.join(folder, 'requirements.json'))[rid];
  const requirement = {
    requirement_id: rid, competency_id: s.competency_id, role: s.role.text,
    krm_version: s.krm_version, target_level: p.target_level,
    competency_description: s.description.text, indicator_description: s.indicator.text,
    rubric_version: p.rubric_version,
    criteria: p.criteria.map(({criterion_id, description, required}) => ({criterion_id, description, required}))
  };
  // В D01 условия хранятся отдельно от формулировок КРМ.
  const conditions = p.criteria.map(({criterion_id, applicable_when, actor, all_of, any_of}) =>
    ({criterion_id, applicable_when, actor, all_of, any_of}));
  return {...profile, requirement, conditions};
}

function checkRelease(folder) {
  const m = read(path.join(folder, 'manifest.json'));
  let count = 0;
  for (const pair of read(path.join(folder, 'pairs_' + m.profiles.length * 4 + '.json'))) {
    const data = pack(folder, pair.candidate_id, pair.requirement_id);
    const flat = runnerInput(data);
    assert.equal(flat.candidate_id, pair.candidate_id);
    count++;
  }
  console.log('E05 input pairs: ' + count);
}

function runnerInput(data) {
  const flat = input(data);
  if (!data.conditions) return flat;
  const byId = new Map(data.conditions.map(c => [c.criterion_id, c]));
  assert.equal(byId.size, data.conditions.length);
  assert.equal(byId.size, flat.requirement.criteria.length);
  flat.requirement.criteria = flat.requirement.criteria.map(c => {
    const rule = byId.get(c.criterion_id);
    assert(rule);
    const {applicable_when, actor, all_of, any_of} = rule;
    return {...c, applicable_when, actor, all_of, any_of};
  });
  return flat;
}

function test() {
  const p = require('./p001.json');
  const flat = input(p);
  assert(!('answer' in flat));
  for (const {source: s, quote} of p.answer.evidence) {
    const d = flat.documents.find(d => d.document_id === s.document_id && d.page === s.page && d.field === s.field);
    assert.equal(Array.from(d.text).slice(s.start, s.end).join(''), quote);
  }
  const raw = structuredClone(p.answer);
  raw.metadata = {pipeline: 'B1', run_id: 'demo', run_status: 'success',
    rubric_version: p.requirement.rubric_version, tokens: 100};
  const checked = result(p, raw);
  assert.equal(checked.answer.metadata.rules_version, null);
  assert(!('tokens' in checked.answer.metadata));
  assert.deepEqual(checked.answer.evidence, p.answer.evidence);
  const draft = structuredClone(checked);
  draft.requirement.target_level = draft.answer.target_level = null;
  draft.answer.criteria[2].applicable = null;
  validate(draft);
  raw.assessment.conflicts.push({evidence_ids: ['UNKNOWN'], reason: 'demo'});
  assert.throws(() => result(p, raw));
  console.log('PASS · P001, flat input, metadata, null, unknown ID');
}

module.exports = {input: runnerInput, result, pack};
if (require.main === module) {
  const [op, file, arg, out] = process.argv.slice(2);
  try {
    if (op === '--test') test();
    else if (op === '--check') checkRelease(file);
    else if (op === 'pack') {
      if (!/^P\d+$/.test(arg) || !/^(BD-2\.1|ML-2\.[123])$/.test(out)) throw Error('unknown pair');
      const packet = pack(file, arg, out);
      validateInput(packet);
      write(process.argv[6], packet);
    }
    else if (op === 'input') write(arg, runnerInput(read(file)));
    else if (op === 'result') write(out, result(read(file), read(arg)));
    else throw Error('input E04 FLAT | result E04 RAW CHECKED');
  } catch (e) {
    console.error(e.code || 'Invalid E04 packet or runner output');
    process.exitCode = 1;
  }
}
