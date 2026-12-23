// Only anonymous numeric observations reach Promptfoo. No remote providers or graders.
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

async function run() {
  const dir = process.argv[2];
  const pkg = path.join(dir, 'node_modules', 'promptfoo');
  if (require(path.join(pkg, 'package.json')).version !== '0.128.0') {
    throw new Error('Expected promptfoo 0.128.0');
  }
  const { evaluate } = await import(pathToFileURL(path.join(pkg, 'dist/src/index.js')).href);
  const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
  const provider = {
    id: () => 'brain-local-replay',
    async callApi(prompt) {
      const c = cases[Number(prompt)];
      return { output: JSON.stringify(c.observed) };
    },
  };
  const tests = cases.map((c, i) => ({
    vars: { index: String(i) },
    assert: [{ type: 'javascript', value: c.check === 'rank'
      ? 'JSON.parse(output) >= 1 && JSON.parse(output) <= 3'
      : c.check === 'budget'
      ? 'JSON.parse(output)[0] <= 950 && JSON.parse(output)[1] <= 3'
      : 'JSON.parse(output) === ' + JSON.stringify(c.expected) }],
  }));
  const evaluation = await evaluate({
    prompts: ['{{index}}'], providers: [provider], tests, writeLatestResults: false,
  }, { cache: false, maxConcurrency: 1, showProgressBar: false });
  const results = await evaluation.getResults();
  if (results.length !== cases.length || results.some(r => !r.gradingResult || (!r.success && !r.error?.startsWith('Custom function returned false')))) {
    throw new Error('Promptfoo evaluation incomplete');
  }
  const verdicts = {};
  for (const result of results) verdicts[result.testIdx] = result.success;
  console.log('BRAIN_RESULT=' + JSON.stringify(verdicts));
}
run().catch(e => {console.error(e); process.exitCode = 1;});
