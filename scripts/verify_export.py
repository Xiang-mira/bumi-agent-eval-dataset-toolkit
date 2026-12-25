"""Offline import verification against a pinned Bumi-Eval-Platform checkout.

The import code runs on an immutable snapshot in child processes. We read the
exact normalizers without loading the service's unrelated ASR/gRPC runtime.
No service is started and no request is sent to an evaluation endpoint.
"""
import argparse
import ast
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

REVISION = "9925d1a3ef020dc2ff59d23ad10a3e97024c119a"
PREVIOUS = "a6f88c3a97bd37e05466fe44b43f81656790d949"
LEGACY = "51139b762f7cd19f1b44718f0231adee39690bcb"
# Each fingerprint covers every imported source, the corresponding UI entry
# points and every top-level local-service Python file in the pinned commit.
# Fingerprints are release constants, never supplied by a dataset or checkout.
PINS = {
    REVISION: (276, "ba40cbfeb78b879079e5aa76a103efd84f93d37106f147b200c5bba57f038872"),
    PREVIOUS: (273, "8487b35c816bca7056fc7e56a5079f444000076049fdc4c4fddaf94019f3e917"),
    LEGACY: (224, "48cbe1560e4d96da37b3ad25310020a477c4e99ca14c6ef955ba144d12b36a0b"),
}
BINARY = "config/agent-judge-binary.json"
BINARY_REVISIONS = (REVISION, PREVIOUS)
VERSIONS = {"bumi-agent-dataset-v3": "bumi-agent-judge-v7",
            "bumi-agent-dataset-v2": "bumi-agent-judge-v6"}
MAX_BYTES = 8 * 1024 * 1024
NODE_RUNNER = Path(__file__).resolve().with_name("frontend_check.mjs")
SOURCES = ("package.json", "src/datasetImport.js", "src/agentDatasetContract.js",
           "src/agentDatasetV2.js", "src/agentDatasetV3.js", "src/AgentBatchTaskFields.jsx",
           "src/platformApi.js", "local-service")


def platform_repo(repo=None, revision=REVISION):
    """Route implicit cache locations by batch. Never replace a pinned override."""
    override = repo or os.environ.get('BUMI_PLATFORM_REPO')
    if override:
        return Path(override).expanduser()
    selected = next((v for v in PINS if revision in (v, v[:7])), None)
    if selected is None:
        raise ValueError('当前平台版本不在离线校验支持范围内。')
    return Path.home() / '.codex' / ('bumi-platform-' + selected[:7])


def configured_repo(settings):
    """Old setup files stored the resolved default even without --repo."""
    path = Path(settings['repo']).expanduser()
    if 'repo_explicit' in settings:
        return path if settings['repo_explicit'] else None
    if path.parent == Path.home() / '.codex' and path.name in {'bumi-platform-' + v[:7] for v in PINS}:
        return None
    return path


def _run(cmd, data=b""):
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in {"NODE_OPTIONS", "NODE_PATH", "NODE_EXTRA_CA_CERTS"}
           and not k.upper().startswith(("GIT_", "BUMI_", "PYTHON"))}
    try:
        proc = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=120, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"无法执行 {cmd[0]}，请检查环境。{exc}") from exc
    if proc.returncode:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise ValueError(detail[:1200] or f"离线校验进程失败，退出码 {proc.returncode}")
    return proc.stdout


def _committed_sources(repo, revision, sources):
    git = ["git", "--no-replace-objects", "-C", str(repo)]
    head = _run(git + ["rev-parse", "--verify", "HEAD"]).decode().strip()
    if head != revision:
        raise ValueError(f"平台源码版本不符，当前 {head}，要求 {revision}")
    if _run(git + ["diff", "--no-ext-diff", "--no-textconv", "--name-only", "HEAD",
                   "--", *sources, "local-service"]).strip():
        raise ValueError("目标仓库有未提交的平台代码改动，请使用干净的指定提交")
    blob = _run(git + ["archive", "--format=tar", revision, "--", *sources, "local-service"])
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as archive:
        for member in archive:
            name = member.name
            if (not member.isfile() or
                    not (name in sources or re.fullmatch(r"local-service/[a-zA-Z0-9_]+\.py", name))):
                continue
            yield name, archive.extractfile(member).read()


def _archive_sources(repo, sources):
    for name in sources:
        path = repo / name
        if not path.is_file():
            raise ValueError(f"平台归档不完整，缺少 {name}")
        yield name, path.read_bytes()
    for file in (repo / "local-service").glob("*.py"):
        if file.is_file() and re.fullmatch(r"[a-zA-Z0-9_]+\.py", file.name):
            yield "local-service/" + file.name, file.read_bytes()


def _snapshot(repo, revision, directory):
    """Pin the byte set before loading any JS or Python, including extracted archives."""
    selected = next((rev for rev in PINS if revision in (rev, rev[:7])), None)
    if selected is None:
        raise ValueError(f"此适配器只核验过 {REVISION}、{PREVIOUS} 和 {LEGACY}，目标修订需先确认并回归")
    root = Path(repo).resolve()
    sources = SOURCES[:-1] + ((BINARY,) if selected in BINARY_REVISIONS else ())
    files = dict(_committed_sources(root, selected, sources) if (root / ".git").exists()
                 else _archive_sources(root, sources))
    digest = hashlib.sha256()
    for name, data in sorted(files.items()):
        digest.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
    if (len(files), digest.hexdigest()) != PINS[selected]:
        raise ValueError(f"平台校验源码与 {selected[:7]} 的固定摘要不符，请使用未改动的目标版本")
    for name, data in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return selected


def _functions(service, file, names, constants, namespace):
    # Load original AST nodes unchanged. Missing dependencies must fail closed.
    path = service / file
    module = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    body = []
    for item in module.body:
        if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id in constants
                                                for t in item.targets):
            body.append(item)
        if isinstance(item, ast.FunctionDef) and item.name in names:
            body.append(item)
    if len(body) != len(names) + len(constants):
        raise ValueError(f"无法确认 {file} 中的数据校验入口")
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), namespace)


def _load_normalizer(snapshot):
    """Use a trusted Git snapshot in a separate, isolated interpreter."""
    service = Path(snapshot) / "local-service"
    sys.path.insert(0, str(service))
    from agent_batch_checks import expectations
    from agent_checkpoint_judge import normalize_checkpoints
    scope = dict(json=json, re=re, expectations=expectations,
                 normalize_checkpoints=normalize_checkpoints)
    _functions(service, "agent_judge.py", {"assessment_fields"}, {"DIMENSIONS"}, scope)
    _functions(service, "agent_batch.py", {"normalize_cases"}, {"CASE_LIMIT", "TURN_FIELD"}, scope)
    return scope["normalize_cases"]


def _backend(snapshot, rows):
    normalize_cases = _load_normalizer(snapshot)
    # Same path as preflight(inspect=True, strict=True), including the frozen
    # projection comparison in require_standard_rows() and row-level blockers.
    blocking = []
    try:
        cases = normalize_cases({"rows": rows, "inspect": True, "strict": True}, blocking, strict=True)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as failure:
        # require_standard_rows can fail before the normalizer appends blockers.
        for row in rows:
            try:
                normalize_cases({"rows": [row]}, [], strict=True)
            except (ValueError, TypeError, KeyError, IndexError, AttributeError) as cause:
                raise ValueError(f"{row['sample_id']} 后端契约不匹配，{cause}") from cause
        raise ValueError(f"整批后端严格校验未通过，{failure}") from failure
    if blocking:
        errors = []
        for e in blocking[:6]:
            row = rows[e["row"]-1]
            sid = row["sample_id"]
            number = re.search(r"第\s*(\d+)\s*轮", e["message"])
            if number:
                sid += f"/T{int(number[1]):02}"
            elif len(row["agent_contract"]["turns"]) == 1:
                sid += "/T01"
            elif e["field"] == "evaluation_rules":
                from agent_batch_checks import expectations
                rules = row["evaluation_rules"]["sentences"]
                for number in range(1, len(rules)+1):
                    try:
                        expectations({"sentences": rules[:number]}, number)
                    except ValueError as cause:
                        if str(cause) == e["message"]:
                            sid += f"/T{number:02}"
                            break
            errors.append(f"{sid} {e['field']} {e['message']}")
        raise ValueError("后端严格校验未通过，" + "；".join(errors))
    if len(cases) != len(rows):
        raise ValueError("后端校验遗漏了部分用例")
    points = []
    for row, case in zip(rows, cases):
        contract = row["agent_contract"]
        if (case["sample_id"] != contract["sample_id"]
                or case["assessment"]["agent_contract"] != contract
                or [t["text"] for t in case["turns"]] != [t["text"] for t in contract["turns"]]):
            raise ValueError(f"后端还原内容有差异，{row['sample_id']}")
        points.append(len(case["assessment"]["judge_checkpoints"]) +
                      sum(len(t.get("branches", [])) for t in contract["turns"]))
    return {"cases": len(cases), "turns": sum(len(c["turns"]) for c in cases),
            "max_expanded_points": max(points)}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 字段重复，{key[:64]}")
        result[key] = value
    return result


def _finite(value):
    num = float(value)
    if not math.isfinite(num):
        raise ValueError("JSON 不允许非有限数值")
    return num



# On a parser rejection, identify the first case and shortest turn prefix
# reproducing the exact error. This probe supplies context only, never approval.
_DIAGNOSE_JS = """
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
const { agentDocumentRows } = await import(pathToFileURL(process.argv[1]).href);
const { doc, reason } = JSON.parse(readFileSync(0,'utf8'));
const fails = item => {
  try { agentDocumentRows({schemaVersion: doc.schemaVersion, cases: [item]}); }
  catch (e) { return String(e.message || e) === reason; }
  return false;
};
for (const item of doc.cases) {
  if (!fails(item)) continue;
  let at = String(item?.sample_id || '');
  if (Array.isArray(item?.turns) && !/完成条件|回查轮|verification_turns|sample_id/.test(reason)) {
    for (let i=1; i<=Math.min(item.turns.length,33); i++) {
      if (fails({...item, turns: item.turns.slice(0,i)})) {
        at += '/T' + String(i).padStart(2,'0');
        break;
      }
    }
  }
  process.stdout.write(at);
  break;
}
"""


def _frontend(temp, raw, data, profile_id):
    try:
        return json.loads(_run(["node", str(NODE_RUNNER), temp, profile_id or "x" * 64], raw))
    except ValueError as exc:
        if str(exc).startswith("SIZE_LIMIT:"):
            raise
        path = Path(temp) / "src" / "agentDatasetContract.js"
        try:
            at = _run(["node", "--input-type=module", "-e", _DIAGNOSE_JS, str(path)],
                      json.dumps({"doc": data, "reason": str(exc)}).encode()).decode().strip()
        except ValueError:
            at = ""
        raise ValueError(f"{at or '整包'} 前端导入未通过，{exc}") from exc


def _verify(path, repo, revision, profile_id):
    file = Path(path)
    if file.suffix.lower() != ".json":
        raise ValueError("请提供统一 Agent JSON 文件")
    if not file.is_file():
        raise ValueError(f"找不到导入文件 {file}")
    with file.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("SIZE_LIMIT: 原始文件超过 8 MiB")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique,
                      parse_float=_finite, parse_constant=_finite)
    if not isinstance(data, dict) or data.get("schemaVersion") not in VERSIONS:
        raise ValueError("只支持统一的 v2 和 v3 JSON 文件")
    if not isinstance(data.get("cases"), list) or not 1 <= len(data["cases"]) <= 2000:
        raise ValueError("每包须含 1 至 2,000 个完整用例")
    if profile_id is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", profile_id):
        raise ValueError("环境编号无效")
    with tempfile.TemporaryDirectory(prefix="bumi-verify-") as temp:
        selected = _snapshot(repo, revision, Path(temp))
        scoring = {}
        if selected in BINARY_REVISIONS and data["schemaVersion"] == "bumi-agent-dataset-v3":
            rubric = json.loads((Path(temp) / BINARY).read_text(encoding="utf-8"))
            if rubric.get("pointScoring") != "binary" or rubric.get("version") != VERSIONS[data["schemaVersion"]]:
                raise ValueError("平台原子考点评分契约不符")
            scoring = {"point_scoring": "binary", "prompt_revision": rubric["promptRevision"]}
        if int(_run(["node", "-p", "process.versions.node.split('.')[0]"]).strip()) < 22:
            raise ValueError("请使用 Node.js 22 或以上版本")
        output = _frontend(temp, raw, data, profile_id)
        rows = output["rows"]
        if len(rows) != len(data["cases"]):
            raise ValueError("前端展开后的用例数不符")
        for row, original in zip(rows, data["cases"]):
            if (row["agent_schema_version"] != data["schemaVersion"] or row["agent_contract"] != original
                    or row["sample_id"] != original["sample_id"]):
                raise ValueError(f"前端展开与原始数据不符，{original['sample_id']}")
        back = _run([sys.executable, "-IBS", "-X", "utf8", str(Path(__file__).resolve()),
                     "--backend", temp], json.dumps(rows, ensure_ascii=False, allow_nan=False).encode())
    return {**json.loads(back), **scoring, "version": data["schemaVersion"], "revision": selected,
            "validator_sha256": PINS[selected][1], "validator_files": PINS[selected][0],
            "rubric": VERSIONS[data["schemaVersion"]], "sha256": hashlib.sha256(raw).hexdigest(),
            "file_bytes": len(raw), "inspect_bytes": output["inspect_bytes"],
            "validate_bytes": output["validate_bytes"], "profile_id_bytes": len(profile_id or "x"*64),
            "conservative_profile_size": profile_id is None, "profile_checked": False,
            "verification": "offline_parseDatasetFile_strict_normalize_cases"}


def verify_file(path, repo, revision, profile_id=None):
    """Return offline receipt. SIZE_LIMIT errors permit splitting by dependency groups."""
    try:
        return _verify(path, repo, revision, profile_id)
    except ValueError:
        raise
    except (OSError, AttributeError, KeyError, TypeError, RecursionError, OverflowError, tarfile.TarError) as exc:
        raise ValueError(f"离线校验未通过，{exc}") from exc


if __name__ == "__main__":
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--backend":
            info = _backend(sys.argv[2], json.load(sys.stdin))
        else:
            parser = argparse.ArgumentParser(description="离线验证 Agent 导入文件及两种请求体大小")
            parser.add_argument("path")
            parser.add_argument("--repo", required=True)
            parser.add_argument("--revision", default=REVISION)
            parser.add_argument("--profile-id")
            args = parser.parse_args()
            info = verify_file(args.path, args.repo, args.revision, args.profile_id)
        print(json.dumps(info, ensure_ascii=False))
    except Exception as exc:
        sys.stderr.write(str(exc) + "\n")
        sys.exit(1)
