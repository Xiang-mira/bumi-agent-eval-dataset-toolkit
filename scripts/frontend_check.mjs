// Run the same JSON reader and request encoding as AgentBatchTaskFields.jsx.
// No request is sent. Python supplies a byte-verified platform snapshot.
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';
import { File } from 'node:buffer';

async function main() {
  const [snapshot, profile] = process.argv.slice(2);
  const { parseDatasetFile } = await import(
    pathToFileURL(resolve(snapshot, 'src/datasetImport.js')).href
  );
  const raw = readFileSync(0);
  const limit = 8 * 1024 * 1024;
  const file = new File([raw], 'cases.json', {type: 'application/json'});
  const { rows, sampleCount } = await parseDatasetFile(file, {
    maxBytes: limit, maxRows: 2000, deferIdValidation: true,
  });
  if (!Array.isArray(rows) || sampleCount !== rows.length) {
    throw new Error('前端预览用例数与实际展开行数不同');
  }
  const inspect = JSON.stringify({rows, inspect:true, strict:true});
  const validate = JSON.stringify({rows, inspect:true, profile_id:profile});
  const inspect_bytes = Buffer.byteLength(inspect);
  const validate_bytes = Buffer.byteLength(validate);
  if (Math.max(inspect_bytes, validate_bytes) > limit) {
    throw new Error('SIZE_LIMIT: 展开后请求超过 8 MiB。严格校验 ' +
      inspect_bytes + ' 字节，环境预检 ' + validate_bytes + ' 字节。');
  }
  process.stdout.write(JSON.stringify({rows, inspect_bytes, validate_bytes}));
}
main().catch(error => {
  process.stderr.write(String(error.message || error));
  process.exitCode = 1;
});
