'use strict';

const schema = require('./schema.json');

function check(ok, path, message) {
  if (!ok) throw new Error(path + ': ' + message);
}

// Only the fixed, local schema is accepted. No remote references or downloads.
function shape(value, rule, path) {
  if (rule.$ref) return shape(value, schema.$defs[rule.$ref.slice('#/$defs/'.length)], path);
  if (rule.anyOf) {
    // All unions in this contract are [T, null].
    return shape(value, rule.anyOf[value === null ? 1 : 0], path);
  }
  if (rule.enum) check(rule.enum.includes(value), path, 'unexpected value');
  switch (rule.type) {
    case 'object':
      check(value !== null && typeof value === 'object' && !Array.isArray(value), path, 'expected object');
      for (const k of Object.keys(value)) {
        check(Object.hasOwn(rule.properties, k), path, 'unexpected property');
      }
      for (const k of rule.required) {
        check(Object.hasOwn(value, k), path + '.' + k, 'missing property');
        shape(value[k], rule.properties[k], path + '.' + k);
      }
      break;
    case 'array':
      check(Array.isArray(value), path, 'expected array');
      check(value.length >= (rule.minItems || 0), path, 'too few items');
      value.forEach((v, i) => shape(v, rule.items, path + '[' + i + ']'));
      if (rule.uniqueItems) check(new Set(value).size === value.length, path, 'duplicate reference');
      break;
    case 'integer':
      check(Number.isSafeInteger(value) && value >= rule.minimum, path, 'invalid integer');
      break;
    case 'string':
      check(typeof value === 'string', path, 'expected string');
      check(!/[\uD800-\uDFFF]/u.test(value), path, 'unpaired surrogate');
      if (rule.pattern) check(new RegExp(rule.pattern, 'u').test(value), path, 'blank string');
      break;
    case 'null':
      check(value === null, path, 'expected null');
      break;
    case 'boolean':
      check(typeof value === 'boolean', path, 'expected boolean');
      break;
    default:
      check(rule.enum || Object.keys(rule).length === 0, path, 'unsupported schema type');
  }
}

function index(rows, key, path) {
  const result = new Map();
  rows.forEach((row, i) => {
    check(!result.has(row[key]), path + '[' + i + '].' + key, 'duplicate ID');
    result.set(row[key], row);
  });
  return result;
}

function resolve(table, id, path) {
  check(table.has(id), path, 'unknown ID');
  return table.get(id);
}

function refs(table, ids, path) {
  return ids.map((id, i) => resolve(table, id, path + '[' + i + ']'));
}

function same(actual, expected, fields, path) {
  for (const field of fields) {
    check(actual[field] === expected[field], path + '.' + field, 'does not match source');
  }
}

function location(type, segment, path) {
  if (type === 'cv') {
    check(segment.page !== null && segment.field === null, path, 'expected only page');
    return segment.page;
  }
  check(segment.field !== null && segment.page === null, path, 'expected only field');
  return segment.field;
}

function validateSources(documents, application, evidence) {
  const docs = index(documents, 'document_id', 'documents');
  const texts = new Map();
  documents.forEach((doc, i) => {
    const path = 'documents[' + i + ']';
    same(doc, application, ['application_id'], path);
    const segments = new Map();
    doc.segments.forEach((segment, j) => {
      const at = path + '.segments[' + j + ']';
      const key = location(doc.document_type, segment, at);
      check(!segments.has(key), at, 'duplicate page or field');
      segments.set(key, segment.text);
    });
    texts.set(doc.document_id, segments);
  });

  evidence.forEach(({source, quote}, i) => {
    const path = 'answer.evidence[' + i + '].source';
    const doc = resolve(docs, source.document_id, path + '.document_id');
    same(source, doc, ['filename', 'document_type', 'text_version'], path);
    const key = location(doc.document_type, source, path);
    const text = texts.get(doc.document_id).get(key);
    check(text !== undefined, path, 'unknown page or field');
    // JS string indices count UTF-16 units. Array.from counts Unicode code points.
    const chars = Array.from(text);
    const {start, end} = source;
    check(0 <= start && start < end && end <= chars.length, path, 'invalid interval');
    check(chars.slice(start, end).join('') === quote, path, 'quote mismatch');
  });
}

function validate(data) {
  shape(data, schema, '$');
  const {profile, application, documents, requirement, answer} = data;
  same(application, profile, ['candidate_id'], 'application');
  same(answer, profile, ['candidate_id'], 'answer');
  check(application.roles.includes(requirement.role), 'application.roles', 'missing role');
  same(answer, requirement, ['role', 'krm_version', 'competency_id', 'requirement_id', 'target_level'], 'answer');
  same(answer.metadata, requirement, ['rubric_version'], 'answer.metadata');
  validateSources(documents, application, answer.evidence);

  const projects = index(profile.projects, 'project_id', 'profile.projects');
  const expected = index(requirement.criteria, 'criterion_id', 'requirement.criteria');
  const evidence = index(answer.evidence, 'evidence_id', 'answer.evidence');
  const facts = index(answer.extracted_facts, 'fact_id', 'answer.extracted_facts');
  const criteria = index(answer.criteria, 'criterion_id', 'answer.criteria');
  check(criteria.size === expected.size, 'answer.criteria', 'incomplete criteria');

  answer.extracted_facts.forEach((fact, i) => {
    const path = 'answer.extracted_facts[' + i + ']';
    if (fact.project_id !== null) {
      const project = resolve(projects, fact.project_id, path + '.project_id');
      same(fact, project, ['project'], path);
    }
    refs(evidence, fact.evidence_ids, path + '.evidence_ids');
    for (const c of refs(criteria, fact.supported_criteria, path + '.supported_criteria')) {
      check(c.fact_ids.includes(fact.fact_id), path, 'supporting fact not considered');
    }
  });

  answer.criteria.forEach((c, i) => {
    const path = 'answer.criteria[' + i + ']';
    const definition = resolve(expected, c.criterion_id, path + '.criterion_id');
    check((c.applicable === false) === (c.status === 'NOT_APPLICABLE'), path, 'applicability mismatch');
    check(c.status !== 'SUPPORTED' || (c.applicable === true && c.evidence_ids.length), path, 'unsupported basis');
    same(c, definition, ['description', 'required'], path);
    refs(evidence, c.evidence_ids, path + '.evidence_ids');
    // Considered facts need not support this criterion (e.g. C3).
    for (const fact of refs(facts, c.fact_ids, path + '.fact_ids')) {
      check(fact.evidence_ids.every(id => c.evidence_ids.includes(id)), path, 'missing fact evidence');
    }
  });

  const result = answer.assessment;
  refs(evidence, result.evidence_ids, 'answer.assessment.evidence_ids');
  for (const key of ['conflicts', 'counterevidence']) {
    result[key].forEach((item, i) => {
      refs(evidence, item.evidence_ids, 'answer.assessment.' + key + '[' + i + '].evidence_ids');
    });
  }
  for (const key of ['covered_criteria', 'missing_criteria']) {
    const path = 'answer.assessment.' + key;
    for (const c of refs(criteria, result[key], path)) {
      check((c.status === 'SUPPORTED') === (key === 'covered_criteria'), path, 'criterion status mismatch');
    }
  }
  for (const c of criteria.values()) {
    if (c.required && c.applicable) {
      const list = c.status === 'SUPPORTED' ? result.covered_criteria : result.missing_criteria;
      check(list.includes(c.criterion_id), 'answer.assessment', 'required criterion omitted');
    }
  }
  check(result.state !== 'SUPPORTED' || (result.evidence_ids.length > 0 &&
    answer.criteria.every(c => !c.required || c.applicable === false || c.status === 'SUPPORTED')),
    'answer.assessment', 'unsupported conclusion');
  return true;
}

function validateInput(data) {
  for (const key of ['profile', 'application', 'documents', 'requirement'])
    shape(data[key], schema.properties[key], key);
  same(data.application, data.profile, ['candidate_id'], 'application');
  check(data.application.roles.includes(data.requirement.role), 'application.roles', 'missing role');
  index(data.requirement.criteria, 'criterion_id', 'requirement.criteria');
  validateSources(data.documents, data.application, []);
}

module.exports = {validate, validateInput};

if (require.main === module) {
  const fs = require('node:fs');
  try {
    if (process.argv.length !== 3) throw new Error('usage: node validate.cjs FILE.json');
    const raw = fs.readFileSync(process.argv[2]);
    let data;
    try {
      data = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(raw));
    } catch {
      throw new Error('invalid UTF-8 or JSON');
    }
    validate(data);
    console.log('OK');
  } catch (error) {
    console.error(error.code || error.message);
    process.exitCode = 1;
  }
}
