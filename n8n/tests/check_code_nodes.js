// Runs the Code nodes of the exported n8n workflows on sample input, without n8n.
// Usage: node n8n/tests/check_code_nodes.js   (exits 1 on the first failed check)
'use strict';
const assert = require('assert');
const path = require('path');

const WORKFLOWS = path.join(__dirname, '..', 'workflows');
const codeOf = file => require(path.join(WORKFLOWS, file)).nodes.find(n => n.type === 'n8n-nodes-base.code').parameters.jsCode;
const check = (name, fn) => { fn(); console.log(`ok  ${name}`); };

// --- gmail_intake.json: one item per CV attachment -----------------------------------------------
const intake = items => new Function('$input', codeOf('gmail_intake.json'))({ all: () => items });
const pdf = { fileName: 'CV.pdf', mimeType: 'application/pdf' };
const docx = { fileName: 'cv.DOCX', mimeType: 'application/octet-stream' };
const png = { fileName: 'logo.png', mimeType: 'image/png' };

check('intake keeps PDF and DOCX, drops images', () => {
  const out = intake([{ json: { subject: '[J1] application', messageId: '<a@x>' },
    binary: { attachment_0: pdf, attachment_1: png, attachment_2: docx } }]);
  assert.deepStrictEqual(out.map(o => o.binary.data.fileName), ['CV.pdf', 'cv.DOCX']);
  assert.deepStrictEqual(out[0].json, { subject: '[J1] application', messageId: '<a@x>' });
});
check('intake reads a subject given as an array', () => {
  const out = intake([{ json: { subject: ['[J2] hi'], messageId: '<b@x>' }, binary: { attachment_0: pdf } }]);
  assert.strictEqual(out[0].json.subject, '[J2] hi');
});
check('intake emits nothing for an email without attachments', () => {
  assert.deepStrictEqual(intake([{ json: { messageId: '<c@x>' } }]), []);
});

// --- telegram_notify.json: summary -> Telegram message ------------------------------------------
const message = body => new Function('$input', codeOf('telegram_notify.json'))({ first: () => ({ json: { body } }) })[0].json.text;
const base = { submission_id: 7, document_id: 42, error: null, file_url: 'http://localhost:8000/cvs/42/file' };
const job = (ref, extra = {}) => ({ job: ref, title: 'Data <Engineer> & ML', score: 0.6667, score_upper: 0.8333,
  rank: 2, of: 7, met: ['Python'], not_met: ['5+ years Spark'], unknown: ['AWS'],
  report_url: `http://localhost:8000/reports/42?job=${ref}`, ...extra });
const balanced = (t, tag) => (t.match(new RegExp(`<${tag}>`, 'g')) || []).length === (t.match(new RegExp(`</${tag}>`, 'g')) || []).length;

check('done: score, rank, three verdict groups, report command', () => {
  const t = message({ ...base, status: 'done', jobs: [job('J1')] });
  for (const s of ['Score: <b>67%</b> (up to 83% if the unknowns are met)', 'Rank: 2 of 7', 'Met</b> (1)',
    'Not met</b> (1)', 'No evidence in the CV (not a rejection)</b> (1)', "reports/42?job=J1'",
    'Nothing is rejected automatically']) assert.ok(t.includes(s), s);
});
check('text from the payload is HTML-escaped', () => {
  const t = message({ ...base, status: 'done', jobs: [job('J1')] });
  assert.ok(t.includes('Data &lt;Engineer&gt; &amp; ML') && !t.includes('<Engineer>'));
});
check('no upper bound shown when nothing is unknown', () => {
  const t = message({ ...base, status: 'done', jobs: [job('J1', { score_upper: 0.6667, unknown: [] })] });
  assert.ok(!t.includes('up to') && !t.includes('No evidence'));
});
check('failed and needs_review show the reason', () => {
  assert.ok(message({ ...base, status: 'failed', error: 'bad <file>', jobs: [] }).includes('Reason: bad &lt;file&gt;'));
  assert.ok(message({ ...base, status: 'needs_review', error: 'name not found', jobs: [] }).includes('needs a human check'));
});
check('long lists stay under 4096 characters and keep every job', () => {
  const many = Array.from({ length: 60 }, (_, i) => `requirement number ${i} with some long text`);
  const t = message({ ...base, status: 'done', jobs: ['J1', 'J2', 'J3'].map(r => job(r, { unknown: many })) });
  assert.ok(t.length <= 4096, `length ${t.length}`);
  for (const r of ['J1', 'J2', 'J3']) assert.ok(t.includes(`(${r})`), r);
  assert.ok(t.includes('+52 more in the report'));
  for (const tag of ['b', 'i', 'code']) assert.ok(balanced(t, tag), tag);
});
check('a payload that is not a summary is refused', () => {
  assert.throws(() => message({ hello: 1 }), /not a recruiter summary/);
});
