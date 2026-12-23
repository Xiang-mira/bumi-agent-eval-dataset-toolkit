"""Offline integration tests. BUMI_PLATFORM_REPO selects a clean pinned checkout."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from verify_export import MAX_BYTES, REVISION, LEGACY, PINS, _snapshot, verify_file  # noqa: E402

REPO = Path(os.environ.get("BUMI_PLATFORM_REPO", Path.home()/".codex"/("bumi-platform-"+REVISION[:7])))
OLD_REPO = Path(os.environ.get("BUMI_LEGACY_PLATFORM_REPO", Path.home()/".codex"/("bumi-platform-"+LEGACY[:7])))


def fixture(n=1, checks=1, branches=0):
    turns = []
    for i in range(n):
        turns.append({
            "text": "布米，帮我核对一下银行提醒的时间。",
            "checks": [{"id": f"ck_{i}_{j}", "dimension": "reply",
                        "requirement": "按可核实的提醒记录说明时间。", "critical": False}
                       for j in range(checks)],
            "tool_policy": {"mode": "not_applicable", "calls": []},
            "branches": [{"id": f"b_{i}_{j}", "requirement": "用户已明确时间。"}
                         for j in range(branches)]
        })
    return {"schemaVersion": "bumi-agent-dataset-v3", "cases": [
        {"sample_id": "Session-001", "turns": turns, "completion":
         {"required_checks": ["ck_0_0"], "required_branches": [], "verification_turns": []}}]}


class Contract(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.file = Path(self.work.name)/"roundtrip.json"

    def check(self, document, **kwargs):
        raw = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.file.write_bytes(raw)
        result = verify_file(self.file, REPO, REVISION, **kwargs)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), result["sha256"])
        self.assertEqual(result["turns"], sum(len(c["turns"]) for c in document["cases"]))
        self.assertEqual(result["file_bytes"], len(raw))
        self.assertFalse(result["profile_checked"])
        return result

    def test_official_templates(self):
        for filename, schema, rubric in (("agent-assessment-template.json", 2, 6),
                                         ("agent-hybrid-template.json", 3, 7)):
            doc = json.loads((REPO / "public" / filename).read_text(encoding="utf-8-sig"))
            result = self.check(doc, profile_id="one")
            self.assertEqual(result["version"], f"bumi-agent-dataset-v{schema}")
            self.assertEqual(result["rubric"], f"bumi-agent-judge-v{rubric}")
            self.assertEqual(result["validate_bytes"] - result["inspect_bytes"], 5)

    def test_real_backend_rejects_bad_preconditions(self):
        doc = fixture()
        # JS projects this field. The backend's assessment_fields rejects it.
        doc["cases"][0]["preconditions"] = {"unknown": 1}
        with self.assertRaisesRegex(ValueError, "memoryContains"):
            self.check(doc)

    def test_new_snapshot_is_pinned_before_parsing(self):
        d = self.check(fixture())
        self.assertEqual((d['revision'], d['point_scoring']), (REVISION, 'binary'))
        self.assertEqual((d['validator_files'], d['validator_sha256']), PINS[REVISION])
        extract = Path(self.work.name) / 'extract'
        _snapshot(REPO, REVISION[:7], extract)
        validator = extract / 'src' / 'datasetImport.js'
        validator.write_bytes(validator.read_bytes() + b'\n// unexpected changes\n')
        with self.assertRaisesRegex(ValueError, '固定摘要'):
            verify_file(self.file, extract, REVISION)
        validator.unlink()
        with self.assertRaisesRegex(ValueError, '不完整'):
            verify_file(self.file, extract, REVISION)

    @unittest.skipUnless(OLD_REPO.is_dir(), '另设 BUMI_LEGACY_PLATFORM_REPO 可同时核验旧版')
    def test_explicit_old_checkout(self):
        self.file.write_text(json.dumps(fixture()), encoding='utf-8')
        receipt = verify_file(self.file, OLD_REPO, LEGACY[:7])
        self.assertEqual(receipt['revision'], LEGACY)
        self.assertNotIn('point_scoring', receipt)
        with self.assertRaisesRegex(ValueError, '平台源码版本不符|平台归档不完整|固定摘要'):
            verify_file(self.file, OLD_REPO, REVISION)

    def test_turn_limit(self):
        self.check(fixture(32))
        with self.assertRaises(ValueError):
            self.check(fixture(33))

    def test_case_and_text_limits(self):
        doc = fixture()
        example = doc["cases"][0]
        doc["cases"] = [dict(example, sample_id=f"session_{i}") for i in range(2000)]
        self.assertEqual(self.check(doc)["cases"], 2000)
        doc["cases"] = [example]
        example["turns"][0]["text"] = "字" * 4000
        self.check(doc)
        example["turns"][0]["text"] += "字"
        with self.assertRaises(ValueError):
            self.check(doc)

    def test_group_must_cover_auxiliary_call(self):
        doc = fixture()
        turn = doc["cases"][0]["turns"][0]
        turn["tool_policy"] = {"mode": "required", "calls": [
            {"name": "get_reminder_clock", "arguments": {}},
            {"name": "get_reminders", "arguments": {}}]}
        turn["tool_score_groups"] = [{
            "id": "lookup", "source": {"row": 2, "number": 1},
            "requirement": "查时钟和提醒。", "calls": [1], "semantic_ids": []}]
        with self.assertRaisesRegex(ValueError, "覆盖全部预期调用"):
            self.check(doc)
        turn["tool_score_groups"][0]["calls"] = [0, 1]
        self.check(doc)

    def test_branch_limit(self):
        self.check(fixture(branches=8))
        with self.assertRaisesRegex(ValueError, "branches"):
            self.check(fixture(branches=9))

    def test_auto_points_count_too(self):
        doc = fixture(32, 3)
        self.assertEqual(self.check(doc)["max_expanded_points"], 128)
        doc["cases"][0]["turns"][0]["branches"].append({"id": "extra", "requirement": "校验额外条件"})
        with self.assertRaisesRegex(ValueError, "128"):
            self.check(doc)

    def test_large_expansion(self):
        doc = fixture()
        turns = doc["cases"][0]["turns"]
        turns[0]["text"] = "中" * 4000
        doc["cases"] = [dict(copy.deepcopy(doc["cases"][0]), sample_id=f"sample_{i}")
                        for i in range(360)]
        with self.assertRaisesRegex(ValueError, "^SIZE_LIMIT: 展开"):
            self.check(doc)
        self.assertLess(self.file.stat().st_size, MAX_BYTES)

    def test_raw_limit_and_duplicates(self):
        self.file.write_bytes(b"x" * (MAX_BYTES + 1))
        with self.assertRaisesRegex(ValueError, "^SIZE_LIMIT: 原始文件"):
            verify_file(self.file, REPO, REVISION)
        self.file.write_bytes(b'{"cases":[],"cases":[]}')
        with self.assertRaisesRegex(ValueError, "重复"):
            verify_file(self.file, REPO, REVISION)

    def test_no_fallback(self):
        with self.assertRaisesRegex(ValueError, "只核验过"):
            self.file.write_text(json.dumps(fixture()), encoding="utf-8")
            verify_file(self.file, REPO, "main")
        with self.assertRaisesRegex(ValueError, "2,000"):
            self.check({"schemaVersion": "bumi-agent-dataset-v3", "cases": [{}] * 2001})


if __name__ == "__main__":
    unittest.main()
