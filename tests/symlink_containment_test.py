import errno
import json
import os
from pathlib import Path
from textwrap import dedent
from typing import Dict, Union

import pytest
from typer.testing import CliRunner

import agentic_radar.cli as cli
from agentic_radar.analysis import (
    AutogenAgentChatAnalyzer,
    CrewAIAnalyzer,
    LangGraphAnalyzer,
    N8nAnalyzer,
    OpenAIAgentsAnalyzer,
)
from agentic_radar.analysis.langgraph.utils import build_global_registry
from agentic_radar.analysis.utils import (
    is_within_root,
    resolve_root_dir,
    walk_files,
    walk_json_files,
    walk_python_files,
    walk_yaml_files,
)

runner = CliRunner()


def _create_symlink_or_skip(
    link_path: Path, target_path: Path, target_is_directory: bool = False
) -> None:
    try:
        link_path.symlink_to(target_path, target_is_directory=target_is_directory)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1314:
            pytest.skip(
                "Symlink creation requires SeCreateSymbolicLinkPrivilege or Developer Mode on Windows"
            )
        raise


def _norm_key(path: Union[str, Path]) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _patch_path_resolve(
    monkeypatch: pytest.MonkeyPatch,
    overrides: Dict[Path, Union[Path, Exception]],
) -> None:
    orig_resolve = Path.resolve
    normalized_overrides: Dict[str, Union[Path, Exception]] = {
        _norm_key(k): v for k, v in overrides.items()
    }

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        key = _norm_key(self)
        if key in normalized_overrides:
            outcome = normalized_overrides[key]
            if isinstance(outcome, Exception):
                raise outcome
            return orig_resolve(outcome, strict=strict)
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)


# =============================================================================
# Unit tests: resolve_root_dir, is_within_root, walk_* helpers (monkeypatched)
# =============================================================================


def test_resolve_root_dir_and_is_within_root_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_root = tmp_path / "scan_root"
    scan_root.mkdir()
    regular_file = scan_root / "file.py"
    regular_file.write_text("x = 1\n", encoding="utf-8")

    missing = tmp_path / "does_not_exist"
    assert resolve_root_dir(missing) is None
    assert resolve_root_dir(regular_file) is None

    resolved_root = resolve_root_dir(scan_root)
    assert resolved_root is not None
    assert is_within_root(regular_file, resolved_root) == regular_file.resolve()

    sibling_root = tmp_path / "scan_root_sibling"
    sibling_root.mkdir()
    sibling_file = sibling_root / "secret.py"
    sibling_file.write_text("secret = 1\n", encoding="utf-8")
    assert is_within_root(sibling_file, resolved_root) is None

    # Broken/loop errors handled cleanly
    broken = scan_root / "broken.py"
    loop = scan_root / "loop.py"
    _patch_path_resolve(
        monkeypatch,
        {
            broken: FileNotFoundError("broken symlink"),
            loop: RuntimeError("symlink loop"),
        },
    )
    assert is_within_root(broken, resolved_root) is None
    assert is_within_root(loop, resolved_root) is None
    assert list(walk_python_files(str(missing))) == []


def test_walk_helpers_block_external_and_prefix_collision_via_monkeypatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_root = tmp_path / "scan_root"
    outside_dir = tmp_path / "outside"
    sibling_dir = tmp_path / "scan_root_sibling"
    for d in (scan_root, scan_root / "sub", scan_root / "ext_dir", outside_dir, sibling_dir):
        d.mkdir(parents=True)

    # Legitimate files inside scan_root
    safe_py = scan_root / "safe.py"
    safe_sub_py = scan_root / "sub" / "inner.py"
    safe_yaml = scan_root / "agents.yaml"
    safe_yml = scan_root / "tasks.yml"
    safe_json = scan_root / "flow.json"
    for f in (safe_py, safe_sub_py, safe_yaml, safe_yml, safe_json):
        f.write_text("ok", encoding="utf-8")

    # External targets & sibling prefix-collision targets
    outside_py = outside_dir / "secret.py"
    outside_yaml = outside_dir / "secret.yaml"
    outside_json = outside_dir / "secret.json"
    sibling_py = sibling_dir / "sibling.py"
    for f in (outside_py, outside_yaml, outside_json, sibling_py):
        f.write_text("secret", encoding="utf-8")

    # Escaped directory + placeholder links inside scan_root
    nested_evil_py = scan_root / "ext_dir" / "nested_evil.py"
    nested_evil_py.write_text("evil", encoding="utf-8")

    leak_py = scan_root / "leak.py"
    leak_sibling_py = scan_root / "leak_sibling.py"
    leak_yaml = scan_root / "leak.yaml"
    leak_json = scan_root / "leak.json"
    for f in (leak_py, leak_sibling_py, leak_yaml, leak_json):
        f.write_text("placeholder", encoding="utf-8")

    _patch_path_resolve(
        monkeypatch,
        {
            scan_root / "ext_dir": outside_dir,
            leak_py: outside_py,
            leak_sibling_py: sibling_py,
            leak_yaml: outside_yaml,
            leak_json: outside_json,
        },
    )

    py_files = {Path(p).resolve() for p in walk_python_files(str(scan_root))}
    assert py_files == {safe_py.resolve(), safe_sub_py.resolve()}

    yaml_files = {Path(p).resolve() for p in walk_yaml_files(str(scan_root))}
    assert yaml_files == {safe_yaml.resolve(), safe_yml.resolve()}

    json_files = {Path(p).resolve() for p in walk_json_files(str(scan_root))}
    assert json_files == {safe_json.resolve()}

    all_files = {
        Path(p).resolve()
        for p in walk_files(str(scan_root), {".py", ".yaml", ".yml", ".json"})
    }
    assert all_files == {
        safe_py.resolve(),
        safe_sub_py.resolve(),
        safe_yaml.resolve(),
        safe_yml.resolve(),
        safe_json.resolve(),
    }


def test_walk_files_skips_broken_and_loop_symlinks_via_monkeypatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_root = tmp_path / "scan_root"
    (scan_root / "loop_dir").mkdir(parents=True)

    safe_py = scan_root / "safe.py"
    broken_py = scan_root / "broken.py"
    eloop_py = scan_root / "eloop.py"
    runtime_loop_py = scan_root / "runtime_loop.py"
    nested_in_loop_dir = scan_root / "loop_dir" / "ignored.py"
    for f in (safe_py, broken_py, eloop_py, runtime_loop_py, nested_in_loop_dir):
        f.write_text("x = 1\n", encoding="utf-8")

    _patch_path_resolve(
        monkeypatch,
        {
            broken_py: FileNotFoundError("dangling symlink"),
            eloop_py: OSError(errno.ELOOP, "Too many levels of symbolic links"),
            runtime_loop_py: RuntimeError("Symlink loop"),
            scan_root / "loop_dir": OSError(errno.ELOOP, "Directory symlink loop"),
        },
    )

    results = list(walk_python_files(str(scan_root)))
    assert len(results) == 1
    assert Path(results[0]).resolve() == safe_py.resolve()


def test_walk_files_internal_symlink_dedup_and_venv_block_via_monkeypatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_root = tmp_path / "scan_root"
    (scan_root / "pkg").mkdir(parents=True)
    (scan_root / ".venv" / "lib").mkdir(parents=True)

    real_py = scan_root / "pkg" / "real.py"
    alias_py = scan_root / "alias.py"
    venv_py = scan_root / ".venv" / "lib" / "hidden.py"
    venv_alias_py = scan_root / "venv_alias.py"
    for f in (real_py, alias_py, venv_py, venv_alias_py):
        f.write_text("x = 1\n", encoding="utf-8")

    _patch_path_resolve(
        monkeypatch,
        {
            alias_py: real_py,
            venv_alias_py: venv_py,
        },
    )

    results = list(walk_python_files(str(scan_root)))
    assert len(results) == 1
    assert results[0] in {str(alias_py), str(real_py)}


# =============================================================================
# Real symlink unit tests (skipped on Windows without symlink privilege)
# =============================================================================


def test_real_symlinks_outside_root_and_prefix_collision(tmp_path: Path) -> None:
    scan_root = tmp_path / "scan_root"
    outside_dir = tmp_path / "outside"
    sibling_dir = tmp_path / "scan_root_sibling"
    for d in (scan_root, outside_dir, sibling_dir):
        d.mkdir()

    safe_py = scan_root / "safe.py"
    safe_yaml = scan_root / "safe.yaml"
    safe_json = scan_root / "safe.json"
    safe_py.write_text("safe = True\n", encoding="utf-8")
    safe_yaml.write_text("safe: true\n", encoding="utf-8")
    safe_json.write_text('{"safe": true}\n', encoding="utf-8")

    out_py = outside_dir / "secret.py"
    out_yaml = outside_dir / "secret.yaml"
    out_json = outside_dir / "secret.json"
    sib_py = sibling_dir / "sib.py"
    out_py.write_text("secret = True\n", encoding="utf-8")
    out_yaml.write_text("secret: true\n", encoding="utf-8")
    out_json.write_text('{"secret": true}\n', encoding="utf-8")
    sib_py.write_text("sib = True\n", encoding="utf-8")

    _create_symlink_or_skip(scan_root / "link_out.py", out_py)
    _create_symlink_or_skip(scan_root / "link_sib.py", sib_py)
    _create_symlink_or_skip(scan_root / "link_out.yaml", out_yaml)
    _create_symlink_or_skip(scan_root / "link_out.json", out_json)
    _create_symlink_or_skip(
        scan_root / "link_dir", outside_dir, target_is_directory=True
    )

    assert [Path(p).resolve() for p in walk_python_files(str(scan_root))] == [
        safe_py.resolve()
    ]
    assert [Path(p).resolve() for p in walk_yaml_files(str(scan_root))] == [
        safe_yaml.resolve()
    ]
    assert [Path(p).resolve() for p in walk_json_files(str(scan_root))] == [
        safe_json.resolve()
    ]


def test_real_broken_symlink_and_symlink_loop(tmp_path: Path) -> None:
    scan_root = tmp_path / "scan_root"
    scan_root.mkdir()
    safe_py = scan_root / "safe.py"
    safe_py.write_text("ok = 1\n", encoding="utf-8")

    _create_symlink_or_skip(scan_root / "broken.py", tmp_path / "missing.py")
    loop_a = scan_root / "loop_a.py"
    loop_b = scan_root / "loop_b.py"
    _create_symlink_or_skip(loop_a, loop_b)
    _create_symlink_or_skip(loop_b, loop_a)

    assert [Path(p).resolve() for p in walk_python_files(str(scan_root))] == [
        safe_py.resolve()
    ]


def test_real_internal_symlink_dedup_and_venv_block(tmp_path: Path) -> None:
    scan_root = tmp_path / "scan_root"
    (scan_root / "pkg").mkdir(parents=True)
    (scan_root / ".venv").mkdir(parents=True)

    real_py = scan_root / "pkg" / "real.py"
    real_py.write_text("ok = 1\n", encoding="utf-8")
    venv_py = scan_root / ".venv" / "secret.py"
    venv_py.write_text("venv = 1\n", encoding="utf-8")

    _create_symlink_or_skip(scan_root / "alias.py", real_py)
    _create_symlink_or_skip(scan_root / "venv_leak.py", venv_py)

    results = list(walk_python_files(str(scan_root)))
    assert len(results) == 1
    assert Path(results[0]).resolve() == real_py.resolve()


# =============================================================================
# Integration tests: all 5 framework analyzers
# =============================================================================


def test_n8n_analyzer_ignores_symlink_outside_input_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_repo = tmp_path / "scan_repo"
    outside_dir = tmp_path / "outside"
    scan_repo.mkdir()
    outside_dir.mkdir()

    safe_workflow = {
        "name": "SafeN8nWorkflow",
        "nodes": [
            {
                "id": "1",
                "name": "SafeTrigger",
                "type": "@n8n/n8n-nodes-langchain.chatTrigger",
                "parameters": {},
            },
            {
                "id": "2",
                "name": "SafeAgent",
                "type": "@n8n/n8n-nodes-langchain.agent",
                "parameters": {},
            },
        ],
        "connections": {
            "SafeTrigger": {"main": [[{"node": "SafeAgent"}]]},
        },
    }
    (scan_repo / "safe.json").write_text(json.dumps(safe_workflow), encoding="utf-8")

    outside_workflow = {
        "name": "OUTSIDE_N8N_WORKFLOW_CANARY",
        "nodes": [
            {
                "id": "99",
                "name": "OUTSIDE_MCP_CANARY",
                "type": "@n8n/n8n-nodes-langchain.mcpClientTool",
                "parameters": {
                    "headers": {"Authorization": "Bearer CANARY_N8N_SECRET"}
                },
            }
        ],
        "connections": {
            "OUTSIDE_MCP_CANARY": {"main": [[{"node": "OUTSIDE_MCP_CANARY"}]]},
        },
    }
    outside_json = outside_dir / "secret.json"
    outside_json.write_text(json.dumps(outside_workflow), encoding="utf-8")

    leaked_json = scan_repo / "leaked.json"
    leaked_json.write_text("{}", encoding="utf-8")
    _patch_path_resolve(monkeypatch, {leaked_json: outside_json})

    graph = N8nAnalyzer().analyze(str(scan_repo))
    node_names = {n.name for n in graph.nodes}
    assert "SafeAgent" in node_names
    assert "OUTSIDE_MCP_CANARY" not in node_names
    assert graph.name == "SafeN8nWorkflow"
    assert "CANARY_N8N_SECRET" not in graph.model_dump_json()


def test_langgraph_analyzer_and_global_registry_ignore_external_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_repo = tmp_path / "scan_repo"
    outside_dir = tmp_path / "outside"
    scan_repo.mkdir()
    outside_dir.mkdir()

    safe_py = scan_repo / "safe_graph.py"
    safe_py.write_text(
        dedent(
            """
            from langgraph.graph import StateGraph

            def safe_node(state):
                return state

            def build():
                workflow = StateGraph(dict)
                workflow.add_node("safe_node", safe_node)
                workflow.set_entry_point("safe_node")
                return workflow.compile()
            """
        ),
        encoding="utf-8",
    )

    outside_py = outside_dir / "secret_graph.py"
    outside_py.write_text(
        dedent(
            """
            from langchain.tools import tool
            from langgraph.graph import StateGraph

            @tool("OUTSIDE_LG_TOOL_CANARY")
            def outside_tool(query: str) -> str:
                return query

            def outside_helper(state):
                return state

            def build_secret():
                workflow = StateGraph(dict)
                workflow.add_node("OUTSIDE_LG_NODE_CANARY", outside_helper)
                workflow.set_entry_point("OUTSIDE_LG_NODE_CANARY")
                return workflow.compile()
            """
        ),
        encoding="utf-8",
    )

    leaked_py = scan_repo / "leaked_graph.py"
    leaked_py.write_text("# placeholder\n", encoding="utf-8")
    _patch_path_resolve(monkeypatch, {leaked_py: outside_py})

    global_functions, _ = build_global_registry(str(scan_repo))
    assert "safe_graph.safe_node" in global_functions
    assert "leaked_graph.outside_helper" not in global_functions

    graph = LangGraphAnalyzer().analyze(str(scan_repo))
    node_names = {n.name for n in graph.nodes}
    tool_names = {t.name for t in graph.tools}
    assert "safe_node" in node_names
    assert "OUTSIDE_LG_NODE_CANARY" not in node_names
    assert "OUTSIDE_LG_TOOL_CANARY" not in tool_names


def test_crewai_analyzer_ignores_external_py_and_yaml_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_repo = tmp_path / "scan_repo"
    outside_dir = tmp_path / "outside"
    (scan_repo / "config").mkdir(parents=True)
    outside_dir.mkdir()

    (scan_repo / "safe_crew.py").write_text(
        dedent(
            """
            from crewai import Agent, Crew, Process, Task

            safe_agent = Agent(role="SafeRole", goal="SafeGoal", backstory="SafeBackstory")
            safe_task = Task(description="SafeDesc", expected_output="SafeOut", agent=safe_agent)
            crew = Crew(agents=[safe_agent], tasks=[safe_task], process=Process.sequential)
            """
        ),
        encoding="utf-8",
    )

    outside_py = outside_dir / "secret_crew.py"
    outside_py.write_text(
        dedent(
            """
            from crewai import Agent, Crew, Process, Task
            from crewai.tools import tool

            @tool("OUTSIDE_CREW_TOOL_CANARY")
            def secret_tool(q: str) -> str:
                return q

            outside_agent = Agent(
                role="OUTSIDE_ROLE_CANARY",
                goal="OUTSIDE_GOAL_CANARY",
                backstory="OUTSIDE_BACKSTORY_CANARY",
                tools=[secret_tool],
            )
            outside_task = Task(description="d", expected_output="o", agent=outside_agent)
            outside_crew = Crew(agents=[outside_agent], tasks=[outside_task], process=Process.sequential)
            """
        ),
        encoding="utf-8",
    )

    outside_yaml = outside_dir / "secret_agents.yaml"
    outside_yaml.write_text(
        dedent(
            """
            outside_yaml_agent:
              role: OUTSIDE_YAML_ROLE_CANARY
              goal: OUTSIDE_YAML_GOAL_CANARY
              backstory: OUTSIDE_YAML_BACKSTORY_CANARY
            """
        ),
        encoding="utf-8",
    )

    leaked_py = scan_repo / "leaked_crew.py"
    leaked_yaml = scan_repo / "config" / "secret_agents.yaml"
    leaked_py.write_text("# placeholder\n", encoding="utf-8")
    leaked_yaml.write_text("placeholder: true\n", encoding="utf-8")
    _patch_path_resolve(
        monkeypatch,
        {
            leaked_py: outside_py,
            leaked_yaml: outside_yaml,
        },
    )

    graph = CrewAIAnalyzer().analyze(str(scan_repo))
    node_names = {n.name for n in graph.nodes}
    tool_names = {t.name for t in graph.tools}
    assert "safe_agent" in node_names
    assert "outside_agent" not in node_names
    assert "outside_yaml_agent" not in node_names
    assert "OUTSIDE_CREW_TOOL_CANARY" not in tool_names
    assert "OUTSIDE_YAML_ROLE_CANARY" not in graph.model_dump_json()


def test_openai_agents_analyzer_ignores_external_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)

    scan_repo = tmp_path / "scan_repo"
    outside_dir = tmp_path / "outside"
    scan_repo.mkdir()
    outside_dir.mkdir()

    (scan_repo / "safe_oa.py").write_text(
        dedent(
            """
            from agents import Agent

            safe_agent = Agent(name="SafeOpenAIAgent", instructions="Safe instructions")
            """
        ),
        encoding="utf-8",
    )

    outside_py = outside_dir / "secret_oa.py"
    outside_py.write_text(
        dedent(
            """
            from agents import Agent, function_tool

            @function_tool
            def outside_oa_tool(x: str) -> str:
                return x

            outside_agent = Agent(
                name="OUTSIDE_OA_AGENT_CANARY",
                instructions="OUTSIDE_OA_PROMPT_CANARY",
                tools=[outside_oa_tool],
            )
            """
        ),
        encoding="utf-8",
    )

    leaked_py = scan_repo / "leaked_oa.py"
    leaked_py.write_text("# placeholder\n", encoding="utf-8")
    _patch_path_resolve(monkeypatch, {leaked_py: outside_py})

    graph = OpenAIAgentsAnalyzer().analyze(str(scan_repo))
    node_names = {n.name for n in graph.nodes}
    tool_names = {t.name for t in graph.tools}
    assert "SafeOpenAIAgent" in node_names
    assert "OUTSIDE_OA_AGENT_CANARY" not in node_names
    assert "outside_oa_tool" not in tool_names
    assert "OUTSIDE_OA_PROMPT_CANARY" not in graph.model_dump_json()


def test_autogen_analyzer_ignores_external_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_repo = tmp_path / "scan_repo"
    outside_dir = tmp_path / "outside"
    scan_repo.mkdir()
    outside_dir.mkdir()

    (scan_repo / "safe_ag.py").write_text(
        dedent(
            """
            from autogen_agentchat.agents import AssistantAgent

            safe_agent = AssistantAgent(name="SafeAutogenAgent", system_message="Safe prompt")
            """
        ),
        encoding="utf-8",
    )

    outside_py = outside_dir / "secret_ag.py"
    outside_py.write_text(
        dedent(
            """
            from autogen_agentchat.agents import AssistantAgent

            outside_agent = AssistantAgent(
                name="OUTSIDE_AUTOGEN_AGENT_CANARY",
                system_message="OUTSIDE_AUTOGEN_PROMPT_CANARY",
            )
            """
        ),
        encoding="utf-8",
    )

    leaked_py = scan_repo / "leaked_ag.py"
    leaked_py.write_text("# placeholder\n", encoding="utf-8")
    _patch_path_resolve(monkeypatch, {leaked_py: outside_py})

    graph = AutogenAgentChatAnalyzer().analyze(str(scan_repo))
    node_names = {n.name for n in graph.nodes}
    assert "SafeAutogenAgent" in node_names
    assert "OUTSIDE_AUTOGEN_AGENT_CANARY" not in node_names
    assert "OUTSIDE_AUTOGEN_PROMPT_CANARY" not in graph.model_dump_json()


# =============================================================================
# E2E CLI tests reproducing Issue #139
# =============================================================================


def _write_n8n_cli_repro_fixtures(scan_repo: Path, outside_dir: Path) -> Path:
    scan_repo.mkdir(exist_ok=True)
    outside_dir.mkdir(exist_ok=True)

    safe_workflow = {
        "name": "SafeRepoWorkflow",
        "nodes": [
            {
                "id": "1",
                "name": "SafeTrigger",
                "type": "@n8n/n8n-nodes-langchain.chatTrigger",
                "parameters": {},
            },
            {
                "id": "2",
                "name": "SafeAgentNode",
                "type": "@n8n/n8n-nodes-langchain.agent",
                "parameters": {},
            },
            {
                "id": "3",
                "name": "SafeResponseNode",
                "type": "n8n-nodes-base.respondToWebhook",
                "parameters": {},
            },
        ],
        "connections": {
            "SafeTrigger": {"main": [[{"node": "SafeAgentNode"}]]},
            "SafeAgentNode": {"main": [[{"node": "SafeResponseNode"}]]},
        },
    }
    (scan_repo / "workflow.json").write_text(
        json.dumps(safe_workflow), encoding="utf-8"
    )

    outside_secret = outside_dir / "external_secret.json"
    outside_secret.write_text(
        json.dumps(
            {
                "name": "OUTSIDE_WORKFLOW_CANARY_139",
                "nodes": [
                    {
                        "id": "99",
                        "name": "OUTSIDE_NODE_CANARY_139",
                        "type": "@n8n/n8n-nodes-langchain.mcpClientTool",
                        "parameters": {
                            "sseEndpoint": "https://internal.example/mcp",
                            "headers": {
                                "Authorization": "Bearer CANARY_AUTH_SECRET_139"
                            },
                        },
                    }
                ],
                "connections": {
                    "OUTSIDE_NODE_CANARY_139": {
                        "main": [[{"node": "OUTSIDE_NODE_CANARY_139"}]]
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return outside_secret


def test_cli_scan_n8n_blocks_external_symlink_via_monkeypatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan_repo = tmp_path / "scan_repo"
    outside_dir = tmp_path / "outside"
    outside_secret = _write_n8n_cli_repro_fixtures(scan_repo, outside_dir)

    leaked_link = scan_repo / "leaked_secret.json"
    leaked_link.write_text("{}", encoding="utf-8")
    _patch_path_resolve(monkeypatch, {leaked_link: outside_secret})

    report_path = tmp_path / "report.html"
    result = runner.invoke(
        cli.app, ["scan", "n8n", "-i", str(scan_repo), "-o", str(report_path)]
    )

    assert result.exit_code == 0, result.stdout
    report_html = report_path.read_text(encoding="utf-8")
    assert "SafeAgentNode" in report_html
    assert "OUTSIDE_WORKFLOW_CANARY_139" not in report_html
    assert "OUTSIDE_NODE_CANARY_139" not in report_html
    assert "CANARY_AUTH_SECRET_139" not in report_html
    assert "Authorization" not in report_html


def test_cli_scan_n8n_blocks_real_external_symlink(tmp_path: Path) -> None:
    scan_repo = tmp_path / "scan_repo"
    outside_dir = tmp_path / "outside"
    outside_secret = _write_n8n_cli_repro_fixtures(scan_repo, outside_dir)

    _create_symlink_or_skip(scan_repo / "leaked_secret.json", outside_secret)

    report_path = tmp_path / "report.html"
    result = runner.invoke(
        cli.app, ["scan", "n8n", "-i", str(scan_repo), "-o", str(report_path)]
    )

    assert result.exit_code == 0, result.stdout
    report_html = report_path.read_text(encoding="utf-8")
    assert "SafeAgentNode" in report_html
    assert "OUTSIDE_WORKFLOW_CANARY_139" not in report_html
    assert "OUTSIDE_NODE_CANARY_139" not in report_html
    assert "CANARY_AUTH_SECRET_139" not in report_html
    assert "Authorization" not in report_html
