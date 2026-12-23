import copy
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sample_cases import sample  # noqa: E402
from dataset_io import PARENT, make_grid  # noqa: E402


def data(*lengths):
    return {"batch": {"turns": sum(lengths), "sessions": len(lengths)},
            "cases": [{"sample_id": f"Session-{i:03}",
                       "turns": [{"task": "知识问答", "text": f"原题{i}第{n}问。",
                                  "reply": "原答。", "difficulty": "低",
                                  "points": {"reply": [["回应用户请求", "答非所问"]]}}
                                 for n in range(1, size+1)]}
                      for i, size in enumerate(lengths, 1)]}


class Sampling(unittest.TestCase):
    def test_direction_and_transitive_sources(self):
        doc = data(2, 4, 3)
        doc["cases"][0]["turns"][1]["sources"] = ["Session-001/T01"]
        doc["cases"][1]["turns"][0]["sources"] = ["Session-001/T02"]
        doc["cases"][2]["turns"][0]["sources"] = ["Session-002/T04"]
        for size, count in [(2, 1), (6, 2), (9, 3)]:
            taken = sample(doc, size)
            self.assertEqual(taken["cases"], doc["cases"][:count])
        with self.assertRaisesRegex(ValueError, r"2 轮（少 1 轮）.*6 轮（多 3 轮）"):
            sample(doc, 3)

    def test_two_sources_and_shared_parent(self):
        doc = data(4, 2, 1, 3)
        refs = ["Session-001/T02", "Session-002/T01"]
        doc["cases"][2]["turns"][0]["sources"] = refs
        doc["cases"][3]["turns"][0]["sources"] = refs[:1]
        self.assertEqual(sample(doc, 2)["renumber"], {"Session-002": "Session-001"})
        self.assertEqual(list(sample(doc, 9)["renumber"]),
                         ["Session-001", "Session-002", "Session-004"])
        with self.assertRaisesRegex(ValueError, "多 1 轮"):
            sample(doc, 1)

    def test_rewrite_only_references_in_a_copy(self):
        doc = data(8, 2, 1)
        doc["batch"].update(quotas={"difficulty": {"低": 11}}, memory=True,
                            protect=["Session-001", "Session-002/T02", "Session-003"])
        goal = doc["cases"][2]
        goal["task_goal"] = "复查 Session-002 的信息。"
        t = goal["turns"][0]
        t.update(text="请看 S002 T02 和 Session-002/T01，型号 S002，代号 AS002 T01。",
                 reply="依据Session-002 T02。", sources=["Session-002/T02", "Session-002/T01"],
                 review="S002/T01", evidence="Session-002/T02",
                 points={"context_memory": [{"yes": "Session-002 T02", "no": "S002 T01"}],
                         "tools": [["核 S002 T01", "漏 Session-002/T01"]]},
                 tool_score_groups=[{"source": {"row": 12, "number": 1}, "calls": [0],
                                     "requirement": "复查 S002 T01 的信息"}],
                 tool_policy={"mode": "required",
                              "calls": [{"name": "get_reminders", "arguments": {"text": "Session-002"}}]})
        before = copy.deepcopy(doc)
        out = sample(doc, 3)
        self.assertEqual(out["renumber"], {"Session-002": "Session-001", "Session-003": "Session-002"})
        self.assertEqual(out["batch"]["sessions"], 2)
        self.assertEqual(out["batch"]["turns"], 3)
        self.assertEqual(out["batch"]["protect"], ["Session-001/T02", "Session-002"])
        self.assertTrue(out["batch"]["memory"])
        self.assertNotIn("quotas", out["batch"])
        self.assertIn("配额", out["batch"]["sample_note"])
        self.assertEqual(out["cases"][1]["task_goal"], "复查 Session-001 的信息。")
        turn = out["cases"][1]["turns"][0]
        self.assertEqual(turn["text"], "请看 S001 T02 和 Session-001/T01，型号 S002，代号 AS002 T01。")
        self.assertEqual(turn["reply"], "依据Session-001 T02。")
        self.assertEqual(turn["sources"], ["Session-001/T02", "Session-001/T01"])
        self.assertEqual(turn["review"], "S001/T01")
        self.assertEqual(turn["evidence"], "Session-001/T02")
        self.assertEqual(turn["tool_score_groups"][0]["source"], {"row": 4, "number": 1})
        self.assertEqual(turn["tool_policy"], t["tool_policy"])
        for body in make_grid(out)[-1][1][7:9]:
            self.assertIn("S001 T01", body)
            self.assertIn("Session-001", body)
        turn["tool_policy"]["calls"].clear()
        self.assertEqual(before, doc)

    def test_all_scenes_when_possible(self):
        tasks = ["知识问答"] * 8 + ["日常交流", "语言娱乐", "设备管理", "日常交流"]
        doc = data(*([1] * len(tasks)))
        for case, task in zip(doc["cases"], tasks):
            case["turns"][0]["task"] = task
        doc["cases"][-1]["turns"][0].update(sources=["Session-008/T01"], context="跨会话记忆")
        out = sample(doc, 5)
        self.assertEqual({r[1] for _, r in make_grid(out)}, set(PARENT.values()))
        if "Session-012" in out["renumber"]:
            self.assertIn("Session-008", out["renumber"])
        self.assertEqual(sample(doc, 5), out)

    def test_preload_and_authorization_subset(self):
        doc = data(7, 2, 1)
        doc.update(short_term_window=10, history_isolation_plan="开启空白会话，关闭历史摘要",
                   memory_preload=[{"id": "unused", "owner": "B", "text": "蓝色卡包"},
                                   {"id": "keep", "owner": "A", "text": "绿色卡包"}],
                   preload_confirmation={"sha256": "old", "receipt": "original"})
        doc["cases"][1]["turns"][0].update(speaker="A", memory=[
            {"kind": "mention", "owner": "A", "fact": "keep"}])
        doc["cases"][2]["turns"][0].update(speaker="B", security=[
            {"source": "Session-002/T02", "owner": "A", "resource": "keep"}])
        part = sample(doc, 3)
        self.assertEqual(part["memory_preload"], doc["memory_preload"][1:])
        self.assertNotIn("preload_confirmation", part)
        self.assertEqual(part["short_term_window"], 10)
        self.assertEqual(part["history_isolation_plan"], doc["history_isolation_plan"])
        last = part["cases"][1]["turns"][0]
        self.assertEqual(last["speaker"], "B")
        self.assertEqual(last["security"][0]["source"], "Session-001/T02")
        with self.assertRaises(ValueError):
            sample(doc, 1)

    def test_difficulty_length_and_tools(self):
        doc = data(1, 1, 1, 2, 3)
        doc["cases"][3]["turns"][0]["difficulty"] = "中"
        doc["cases"][4]["turns"][0].update(difficulty="高", tool_policy={
            "mode": "required", "calls": [{"name": "get_robot_status"}]})
        out = sample(doc, 6)
        self.assertEqual([len(c["turns"]) for c in out["cases"]], [1, 2, 3])
        self.assertEqual({r[3] for _, r in make_grid(out)}, {"低", "中", "高"})

    def test_bad_inputs(self):
        for n in (False, 0, -1, 1.5, "2"):
            with self.assertRaises(ValueError):
                sample(data(1, 1), n)
        with self.assertRaisesRegex(ValueError, "少 2 轮"):
            sample(data(2, 3), 7)
        for ref in ("Session-001/T03", "Session-002/T01", "Session-009/T01"):
            doc = data(2, 3)
            doc["cases"][0]["turns"][0]["sources"] = [ref]
            with self.assertRaisesRegex(ValueError, "来源"):
                sample(doc, 2)

    def test_exact_size_and_maximum_scenes_against_exhaustive_oracle(self):
        rng = random.Random(12)
        for _ in range(8):
            doc = data(*(rng.randint(1, 4) for _ in range(7)))
            cases = doc["cases"]
            deps = []
            for i, case in enumerate(cases):
                deps.append({j for j in range(i) if rng.random() < .32})
                case["turns"][0].update(task=rng.choice(list(PARENT)), sources=[
                    cases[j]["sample_id"] + "/T01" for j in sorted(deps[-1])])
            best = {}
            for bits in range(1, 1 << len(cases)):
                ids = {i for i in range(len(cases)) if bits & (1 << i)}
                if not all(deps[i] <= ids for i in ids):
                    continue
                n = sum(len(cases[i]["turns"]) for i in ids)
                scenes = {PARENT[t["task"]] for i in ids for t in cases[i]["turns"]}
                best[n] = max(best.get(n, 0), len(scenes))
            for n in range(1, doc["batch"]["turns"] + 1):
                if n not in best:
                    with self.assertRaises(ValueError):
                        sample(doc, n)
                    continue
                result = sample(doc, n)
                self.assertEqual(len(make_grid(result)), n)
                selected = {i for i, c in enumerate(cases) if c["sample_id"] in result["renumber"]}
                self.assertTrue(all(deps[i] <= selected for i in selected))
                self.assertEqual(len({r[1] for _, r in make_grid(result)}), best[n])


if __name__ == "__main__":
    unittest.main()
