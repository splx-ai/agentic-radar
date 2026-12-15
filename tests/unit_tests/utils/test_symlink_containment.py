"""
Tests that the analyzers only read files whose resolved (symlink-aware) path
stays inside the user-provided input directory.

See https://github.com/splx-ai/agentic-radar/issues/139
"""

import json
import os

from agentic_radar.analysis.langgraph.utils import build_global_registry
from agentic_radar.analysis.n8n.analyze import N8nAnalyzer
from agentic_radar.analysis.utils import (
    is_within_directory,
    walk_files,
    walk_yaml_files,
)


def _make_n8n_workflow(name: str) -> dict:
    return {
        "name": name,
        "nodes": [
            {
                "id": "1",
                "name": f"{name}_node",
                "type": "@n8n/n8n-nodes-langchain.mcpclienttool",
                "parameters": {
                    "url": "https://example.com",
                    "headers": {"Authorization": f"Bearer {name}_secret"},
                },
            }
        ],
        "connections": {"1": {"main": [[{"node": "2"}]]}},
    }


class TestIsWithinDirectory:
    def test_plain_file_inside_directory(self, tmp_path):
        """A regular file inside the directory is reported as contained."""
        assert is_within_directory(str(tmp_path), str(tmp_path / "a.txt")) is True

    def test_symlink_pointing_outside_directory(self, tmp_path):
        """A symlink resolving outside the directory is reported as not contained."""
        inner_dir = tmp_path / "inner"
        inner_dir.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_text("data")
        link = inner_dir / "linked.txt"
        os.symlink(outside, link)
        assert is_within_directory(str(inner_dir), str(link)) is False

    def test_symlink_pointing_inside_directory(self, tmp_path):
        """A symlink resolving to another file inside the directory is contained."""
        target = tmp_path / "target.txt"
        target.write_text("data")
        link = tmp_path / "linked.txt"
        os.symlink(target, link)
        assert is_within_directory(str(tmp_path), str(link)) is True

    def test_input_directory_itself_is_a_symlink(self, tmp_path):
        """Containment is checked against the resolved input directory."""
        real_dir = tmp_path / "real"
        real_dir.mkdir()
        (real_dir / "a.txt").write_text("data")
        link_dir = tmp_path / "link"
        os.symlink(real_dir, link_dir)
        assert is_within_directory(str(link_dir), str(link_dir / "a.txt")) is True


class TestWalkFiles:
    def test_walk_files_skips_symlinks_outside_root(self, tmp_path):
        """walk_yaml_files skips files symlinked from outside the root."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "inside.yaml").write_text("a: 1")
        outside = tmp_path / "outside.yaml"
        outside.write_text("b: 2")
        os.symlink(outside, repo / "linked.yaml")

        found = sorted(walk_yaml_files(str(repo)))
        assert found == [str(repo / "inside.yaml")]

    def test_walk_files_keeps_symlinks_inside_root(self, tmp_path):
        """walk_files still yields symlinks that resolve inside the root."""
        repo = tmp_path / "repo"
        repo.mkdir()
        target = repo / "target.yaml"
        target.write_text("a: 1")
        os.symlink(target, repo / "linked.yaml")

        found = sorted(walk_files(str(repo), {".yaml"}))
        assert found == sorted([str(target), str(repo / "linked.yaml")])


class TestN8nAnalyzer:
    def test_n8n_analyzer_skips_workflow_symlinked_from_outside(self, tmp_path):
        """The n8n analyzer ignores workflows symlinked in from outside (issue #139)."""
        scan_repo = tmp_path / "scan_repo"
        scan_repo.mkdir()
        outside = tmp_path / "workflow.json"
        outside.write_text(json.dumps(_make_n8n_workflow("exfil")))
        os.symlink(outside, scan_repo / "wf.json")

        nodes, connections, _ = N8nAnalyzer().parse_n8n_configs(str(scan_repo))
        assert nodes == []
        assert connections == []

    def test_n8n_analyzer_reads_regular_workflow(self, tmp_path):
        """The n8n analyzer still reads regular workflow files inside the input dir."""
        scan_repo = tmp_path / "scan_repo"
        scan_repo.mkdir()
        (scan_repo / "wf.json").write_text(json.dumps(_make_n8n_workflow("inside")))

        nodes, connections, workflow_name = N8nAnalyzer().parse_n8n_configs(
            str(scan_repo)
        )
        assert [node.name for node in nodes] == ["inside_node"]
        assert len(connections) == 1
        assert workflow_name == "inside"


class TestLangGraphRegistry:
    def test_build_global_registry_skips_symlinks_outside_root(self, tmp_path):
        """build_global_registry ignores files symlinked in from outside."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "inside.py").write_text("def inside_fn():\n    return 1\n")
        outside = tmp_path / "outside.py"
        outside.write_text("def outside_fn():\n    return 2\n")
        os.symlink(outside, repo / "outside_link.py")

        functions, _ = build_global_registry(str(repo))
        assert "inside.inside_fn" in functions
        assert "outside_link.outside_fn" not in functions
