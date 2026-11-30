# -*- coding: utf-8 -*-
"""可选集成测试：需要安装 deepagents 且设置占位 API Key。"""
import os
import unittest

try:
    import deepagents  # noqa: F401
    HAS_DEEPAGENTS = True
except ImportError:
    HAS_DEEPAGENTS = False


@unittest.skipUnless(HAS_DEEPAGENTS, "未安装 deepagents")
class OrchestratorTest(unittest.TestCase):
    def test_build_compiled_graph(self):
        os.environ.setdefault("OPENAI_API_KEY", "test-key-for-build-only")
        from subagents.orchestrator import build_orchestrator
        agent = build_orchestrator()
        graph = agent.get_graph()
        self.assertIn("model", graph.nodes)
        self.assertIn("tools", graph.nodes)


if __name__ == "__main__":
    unittest.main()
