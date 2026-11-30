# -*- coding: utf-8 -*-
"""注册表与提示词一致性测试。"""
import unittest

from subagents.registry import load_subagents, validate_registry


class RegistryTest(unittest.TestCase):
    def test_agents_load(self):
        agents = load_subagents()
        self.assertGreaterEqual(len(agents), 30)

    def test_registry_valid(self):
        issues, agents = validate_registry()
        self.assertEqual(issues, [], "\n".join(issues))
        self.assertEqual(len({a["name"] for a in agents}), len(agents))

    def test_every_agent_has_prompt_and_tools(self):
        for agent in load_subagents():
            self.assertGreater(len(agent["system_prompt"]), 800, agent["name"])
            self.assertTrue(agent["tools"], agent["name"])
            for tool in agent["tools"]:
                self.assertTrue(getattr(tool, "name", ""), agent["name"])
                self.assertTrue(
                    getattr(tool, "description", "") or (tool.__doc__ or "").strip(),
                    f"{agent['name']} 的工具 {tool} 缺说明",
                )


if __name__ == "__main__":
    unittest.main()
