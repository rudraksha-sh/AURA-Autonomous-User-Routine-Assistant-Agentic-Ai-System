"""Validate Planner proposals and materialize tightly scoped dependency bindings."""
import html
import importlib.util
import json
import os
import re
from typing import Mapping

from app.agents.execution import google_tools, registry, tool_agent
from app.agents.execution.sandbox import CPU_SECONDS, MEMORY_MIB
from app.workflows.tool_contracts import ToolPlan

CONTRACTS = {
    "file.create": "file", "file.update": "file", "file.read": "read", "file.search": "search",
    "sandbox.python": "analysis", "data.analyze": "analysis",
    "browser.inspect": "browser", "document.generate": "report",
    "google.gmail.draft.create": "provider", "google.calendar.create": "provider",
    "file.stat": "stat", "directory.create": "directory", "file.copy": "copy",
}
BINDING_FIELDS = {
    ("file.read", "expected_sha256"): "artifact_sha256",
    ("sandbox.python", "input_artifact"): "artifact",
    ("browser.inspect", "source_artifact"): "artifact",
    ("browser.inspect", "continuation"): "browser_state",
    ("data.analyze", "source_sha256"): "artifact_sha256",
    ("file.copy", "source_sha256"): "artifact_sha256",
    ("google.gmail.draft.create", "attachments"): "artifact",
    ("document.generate", "content"): ("analysis_report", "browser_report", "file_text"),
}


def capability_catalog():
    catalog = {key: {**tool.metadata(), "workflow_eligible": key in CONTRACTS}
               for key, tool in registry.TOOLS.items()}
    workspace_configured = os.path.isabs(os.getenv("AURA_TOOL_WORKSPACE_DB", ""))
    try:
        endpoints = json.loads(os.getenv("AURA_TOOL_ENDPOINTS", "{}"))
        if not isinstance(endpoints, dict):
            endpoints = {}
    except (TypeError, ValueError):
        endpoints = {}
    google_writes = os.getenv("AURA_GOOGLE_WRITES_ENABLED") == "true"
    for key in catalog:
        if key.startswith(("file.", "directory.", "data.", "document.", "productivity.")):
            catalog[key]["configured"] = workspace_configured
            catalog[key]["validation_status"] = "local_runtime" if workspace_configured else "disabled"
        elif key.startswith("sandbox."):
            catalog[key]["configured"] = bool(re.fullmatch(
                r"sha256:[a-f0-9]{64}", os.getenv("AURA_TOOL_SANDBOX_IMAGE", ""),
            ))
            catalog[key]["validation_status"] = "local_runtime" if catalog[key]["configured"] else "disabled"
        elif key.startswith("browser."):
            catalog[key]["configured"] = importlib.util.find_spec("playwright") is not None
            catalog[key]["validation_status"] = "local_runtime" if catalog[key]["configured"] else "disabled"
        elif key.startswith("http."):
            catalog[key]["configured"] = bool(endpoints)
            catalog[key]["validation_status"] = "configuration_dependent" if catalog[key]["configured"] else "disabled"
        elif key.startswith("google."):
            writing = registry.TOOLS[key].permission == "network.write"
            catalog[key]["configured"] = not writing or google_writes
            catalog[key]["validation_status"] = (
                "mock_validated" if writing else "configuration_dependent"
            )
        else:
            catalog[key]["validation_status"] = "local_runtime"
    if "sandbox.python" in catalog:
        catalog["sandbox.python"]["configured"] = bool(re.fullmatch(
            r"sha256:[a-f0-9]{64}", os.getenv("AURA_TOOL_SANDBOX_IMAGE", ""),
        ))
    if "browser.inspect" in catalog:
        catalog["browser.inspect"]["configured"] = importlib.util.find_spec("playwright") is not None
    return catalog


def candidates(plan):
    for step in plan.steps:
        for index, action in enumerate((step.primary, step.fallback)):
            if action is not None:
                yield step, index, action


def sandbox_cost(identifier):
    return (CPU_SECONDS, MEMORY_MIB) if registry.require(identifier).permission == "sandbox.execute" else (0, 0)


def ordered(plan):
    adjacency = {step.key: set(step.depends_on) for step in plan.steps}
    if len(adjacency) != len(plan.steps) or any(
        len(set(step.depends_on)) != len(step.depends_on) or not set(step.depends_on) <= adjacency.keys()
        for step in plan.steps
    ):
        raise ValueError("Tool plan contains duplicate steps or invalid dependencies.")
    visited = set()
    while len(visited) != len(plan.steps):
        layer = [step for step in plan.steps if step.key not in visited and adjacency[step.key] <= visited]
        if not layer:
            raise ValueError("Tool plan contains circular dependencies.")
        visited.update(step.key for step in layer)
        yield layer


def _candidate_policy(db, user_id, action, arguments):
    payload = tool_agent.tool_payload(action.tool, arguments)
    payload.pop("arguments")
    if action.tool in google_tools.OPERATIONS:
        payload["google_grants"] = google_tools.scope_binding(db, user_id, action.tool)
    return payload


def _binding_value(binding, source, output, preview):
    if binding.transform in ("artifact", "artifact_sha256"):
        if preview:
            reference = {"path": source.primary.arguments["path"], "sha256": "0" * 64}
        else:
            artifacts = output.get("artifacts", [])
            if len(artifacts) != 1 or artifacts[0]["path"] != source.primary.arguments["path"]:
                raise ValueError("Dependency did not produce the approved artifact.")
            reference = {key: artifacts[0][key] for key in ("path", "sha256")}
        return reference if binding.transform == "artifact" else reference["sha256"]
    if binding.transform == "browser_state":
        commands = source.primary.arguments["steps"]
        if (len(commands) != 2 or commands[0]["operation"] != "fill" or commands[1]["operation"] != "read"
                or commands[0]["selector"] != commands[1]["selector"]
                or commands[0]["value"] != commands[1].get("expected")):
            raise ValueError("Browser continuation requires an approved and observed form value.")
        selector, value = commands[0]["selector"], commands[0]["value"]
        if not preview and output.get("observations") != [{"selector": selector, "text": value}]:
            raise ValueError("Browser continuation did not observe the approved form value.")
        return {"selector": selector, "value": value}
    if preview:
        return "Dependency output will be populated after verification."
    if binding.transform == "analysis_report":
        from app.agents.verification.agent import extract_analysis
        data = extract_analysis(output)
        return "\n".join(f"{label}: {data[key]}" for key, label in (
            ("count", "Count"), ("minimum", "Minimum"), ("maximum", "Maximum"), ("average", "Average")))
    if binding.transform == "file_text":
        if output.get("encoding") != "utf-8" or len(output.get("content", "")) > 65536:
            raise ValueError("Text dependency is not a bounded UTF-8 file read.")
        return output["content"]
    observations = output.get("observations", [])
    return "\n".join("    " + html.escape(line) for observation in observations
                     for line in (observation["text"].splitlines() or [""]))


def materialize(action, steps: Mapping, outputs: Mapping, *, preview=False):
    args = dict(action.arguments)
    for field, binding in action.bindings.items():
        value = _binding_value(binding, steps[binding.source], outputs.get(binding.source, {}), preview)
        args[field] = [value] if field == "attachments" else value
    return args


def validate(db, user_id, plan: ToolPlan, namespace):
    if not os.path.isabs(os.getenv("AURA_TOOL_WORKSPACE_DB", "")):
        raise PermissionError("An isolated tool workspace must be configured.")
    steps = {step.key: step for layer in ordered(plan) for step in layer}
    policies = {}
    seen_path = set()
    for step, variant, action in candidates(plan):
        if CONTRACTS.get(action.tool) != action.verification:
            raise PermissionError("Tool does not have a supported workflow verification contract.")
        if variant and (step.primary.tool, action.tool) != ("sandbox.python", "data.analyze"):
            raise PermissionError("Tool fallback is outside the approved recovery policy.")
        for field, binding in action.bindings.items():
            transforms = BINDING_FIELDS.get((action.tool, field), ())
            if isinstance(transforms, str):
                transforms = (transforms,)
            if binding.source not in step.depends_on or field in action.arguments or binding.transform not in transforms:
                raise ValueError("Tool dependency binding is not allowed.")
            producer = steps[binding.source].primary
            expected = {"artifact": ("file", "report"), "artifact_sha256": ("file", "stat", "read", "report"),
                        "analysis_report": ("analysis",), "browser_report": ("browser",),
                        "browser_state": ("browser",), "file_text": ("read",)}[binding.transform]
            if producer.verification not in expected:
                raise ValueError("Tool dependency has an incompatible output.")
        args = materialize(action, steps, {}, preview=True)
        if action.tool in ("file.create", "document.generate"):
            path = args.get("path", "")
            if not isinstance(path, str) or not path.startswith(namespace + "_") or "/" in path or path in seen_path:
                raise PermissionError("Output path is outside the workflow namespace or already in use.")
            seen_path.add(path)
            if action.artifact_bytes < 1:
                raise ValueError("An artifact-producing action requires a byte allocation.")
        if action.tool == "file.update":
            path = args.get("path", "")
            producer = any(steps[key].primary.tool == "file.create"
                           and steps[key].primary.arguments.get("path") == path for key in step.depends_on)
            if not path.startswith(namespace + "_") or not producer:
                raise PermissionError("Updates are limited to files created by a verified dependency in this workflow.")
        if action.tool == "file.read":
            binding = action.bindings.get("expected_sha256")
            if (binding and args.get("path") != steps[binding.source].primary.arguments.get("path")) \
                    or (not binding and not args.get("expected_sha256")):
                raise PermissionError("File reads require a hash-pinned artifact dependency.")
        if action.tool == "file.search" and (not args.get("name_contains") or len(args["name_contains"]) < 2):
            raise ValueError("Search requires a bounded nonempty workspace path fragment.")
        if action.tool == "document.generate" and (
            args.get("format") not in ("md", "pdf") or
            args.get("format") == "pdf" and importlib.util.find_spec("reportlab") is None
        ):
            raise PermissionError("This workflow requires an available deterministic report renderer.")
        if action.tool == "file.stat" and not args.get("expected_sha256"):
            raise PermissionError("The source file must be pinned by its approved hash.")
        if action.tool == "directory.create" and (args.get("path") != namespace + "_organized"):
            raise PermissionError("The directory is outside the workflow namespace.")
        if action.tool == "file.copy":
            source = action.bindings.get("source_sha256")
            folder, _, filename = args.get("destination", "").rpartition("/")
            parent_ok = any(steps[key].primary.tool == "directory.create"
                            and steps[key].primary.arguments.get("path") == folder for key in step.depends_on)
            if (not source or args.get("path") != steps[source.source].primary.arguments.get("path")
                    or folder != namespace + "_organized" or not filename or not parent_ok or not action.artifact_bytes):
                raise PermissionError("Copy requires the approved workspace file and directory dependency.")
        if action.tool == "browser.inspect" and (not args.get("source_artifact") or args.get("endpoint")
                                                  or args.get("screenshot")):
            raise PermissionError("Autonomous browser inspection requires a pinned local source.")
        if action.tool == "browser.inspect":
            source = action.bindings.get("source_artifact")
            continuation = action.bindings.get("continuation")
            if not source or (args.get("continuation") and (not continuation or
                steps[continuation.source].primary.bindings.get("source_artifact") != source)):
                raise PermissionError("Browser continuation must use the same approved workflow page.")
        if action.tool == "data.analyze":
            source = action.bindings.get("source_sha256")
            if (source and args.get("path") != steps[source.source].primary.arguments["path"]) \
                    or (not source and not args.get("source_sha256")):
                raise PermissionError("Dataset fallback must use the same approved artifact.")
        if action.tool == "sandbox.python":
            from app.agents.planner.tool_planner import PYTHON_ANALYSIS
            if args.get("script") != PYTHON_ANALYSIS or not args.get("input_artifact") or args.get("file_artifact") or args.get("stdout_artifact"):
                raise PermissionError("Only the registered dataset analysis program is supported.")
        policies[f"{step.key}:{variant}"] = _candidate_policy(db, user_id, action, args)
    return policies


def prepare_action(db, user_id, action, steps, outputs, expected_policy):
    args = materialize(action, steps, outputs)
    policy = _candidate_policy(db, user_id, action, args)
    if policy != expected_policy:
        raise PermissionError("A tool runtime, grant or destination changed since approval.")
    return {"arguments": tool_agent.tool_payload(action.tool, args)["arguments"], **policy}
