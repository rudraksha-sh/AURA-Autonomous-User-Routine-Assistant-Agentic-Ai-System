"""Deterministic Planner provider for supported goal intents."""
import re
from typing import Protocol

from app.workflows.tool_contracts import (
    Binding, BrowserRequirements, Candidate, DatasetRequirements, MeetingRequirements, OrganizeRequirements, Step, ToolPlan,
)

PYTHON_ANALYSIS = """
import csv
import json
import statistics
with open('/tmp/aura-input', newline='', encoding='utf-8') as source:
    values = [float(row['value']) for row in csv.DictReader(source)]
print(json.dumps(dict(count=len(values), numeric_count=len(values), minimum=min(values),
                      maximum=max(values), average=statistics.mean(values))))
""".strip()


class ToolPlanProvider(Protocol):
    def propose(self, goal_title: str, requirements: dict, namespace: str,
                capabilities: dict[str, dict]) -> ToolPlan: ...


class DeterministicToolPlanner:
    def propose(self, goal_title, requirements, namespace, capabilities):
        title = goal_title.casefold()
        matches = [
            ("dataset_report", r"(?:dataset report|analyze (?:a |the )?(?:sample )?dataset and (?:generate|create) (?:a |the )?report)"),
            ("dataset_report", r"(?=.*\b(?:csv|dataset)\b)(?=.*\b(?:create|make|write|generate)\b)(?=.*\b(?:read|analy[sz]e|calculate|statistics|average|count)\b)(?=.*\b(?:report|summary|results)\b).+"),
            ("browser_report", r"(?:browser report|(?:inspect|read) (?:a |the )?(?:browser page|web page) and (?:generate|create) (?:a |the )?(?:report|document))"),
            ("meeting_preparation", r"prepare (?:a |the )?meeting with gmail and calendar"),
            ("file_organization", r"(?:put a copy of this workspace file in a tidy new folder|organize a workspace file)"),
        ]
        normalized = title.strip().rstrip(".!?")
        choices = {strategy for strategy, pattern in matches if re.fullmatch(pattern, normalized, re.S)}
        if len(choices) != 1:
            raise ValueError("Unsupported or ambiguous execution goal. Select a dataset report, browser report, or Gmail and Calendar meeting preparation goal.")
        strategy = next(iter(choices))
        builder = {
            "dataset_report": self.dataset,
            "browser_report": self.browser,
            "meeting_preparation": self.meeting,
            "file_organization": self.organize,
        }[strategy]
        plan = ToolPlan(strategy=strategy, steps=builder(namespace, requirements))
        if strategy == "dataset_report" and not capabilities.get("sandbox.python", {}).get("configured"):
            analysis = next(item for item in plan.steps if item.key == "analysis")
            analysis.primary, analysis.fallback = analysis.fallback, None
        if any(not capabilities.get(action.tool, {}).get("workflow_eligible")
               or not capabilities[action.tool].get("configured", True)
               for step in plan.steps for action in (step.primary, step.fallback) if action):
            raise PermissionError("A required tool is unavailable.")
        return plan

    def dataset(self, prefix, requirements):
        spec = DatasetRequirements.model_validate(requirements)
        path = prefix + "_dataset.csv"
        data = "value\n" + "".join(f"{value}\n" for value in spec.values)
        report = prefix + "_report." + spec.report_format
        return [
            Step(key="dataset", primary=Candidate(tool="file.create", arguments={"path": path, "content": data},
                                                  verification="file", artifact_bytes=len(data.encode()))),
            Step(key="analysis", depends_on=["dataset"], primary=Candidate(
                tool="sandbox.python", arguments={"script": PYTHON_ANALYSIS}, verification="analysis",
                bindings={"input_artifact": Binding(source="dataset", transform="artifact")},
            ), fallback=Candidate(tool="data.analyze", arguments={"path": path, "format": "csv", "column": "value"},
                                  bindings={"source_sha256": Binding(source="dataset", transform="artifact_sha256")},
                                  verification="analysis")),
            Step(key="report", depends_on=["analysis"], primary=Candidate(
                tool="document.generate", arguments={"path": report, "format": spec.report_format, "title": spec.report_title},
                bindings={"content": Binding(source="analysis", transform="analysis_report")},
                verification="report", artifact_bytes=8192 if spec.report_format == "pdf" else 4096,
            )),
        ]

    def browser(self, prefix, requirements):
        spec = BrowserRequirements.model_validate(requirements)
        path = prefix + "_page.html"
        steps = [
            Step(key="page", primary=Candidate(tool="file.create", arguments={"path": path, "content": spec.html},
                                               verification="file", artifact_bytes=len(spec.html.encode()))),
        ]
        bindings = {"source_artifact": Binding(source="page", transform="artifact")}
        dependencies = ["page"]
        if spec.session_input:
            field = spec.session_input
            steps.append(Step(key="browser_input", depends_on=["page"], primary=Candidate(
                tool="browser.inspect", arguments={"workspace_html": path, "steps": [
                    {"operation": "fill", "selector": field.selector, "value": field.value},
                    {"operation": "read", "selector": field.selector, "expected": field.value},
                ]}, bindings=bindings.copy(), verification="browser",
            )))
            bindings["continuation"] = Binding(source="browser_input", transform="browser_state")
            dependencies.append("browser_input")
        steps.extend([
            Step(key="browser", depends_on=dependencies, primary=Candidate(
                tool="browser.inspect", arguments={
                    "workspace_html": path, "steps": [{"operation": "read", "selector": spec.selector,
                                                        "expected": spec.expected_text}],
                }, bindings=bindings, verification="browser",
            )),
            Step(key="document", depends_on=["browser"], primary=Candidate(
                tool="document.generate",
                arguments={"path": prefix + "_report." + spec.report_format, "format": spec.report_format,
                           "title": spec.report_title},
                bindings={"content": Binding(source="browser", transform="browser_report")},
                verification="report", artifact_bytes=16384,
            )),
        ])
        return steps

    def meeting(self, prefix, requirements):
        spec = MeetingRequirements.model_validate(requirements)
        return [
            Step(key="report", primary=Candidate(tool="document.generate", arguments={
                "path": prefix + "_meeting.md", "format": "md", "title": spec.title, "content": spec.notes,
            }, verification="report", artifact_bytes=17408)),
            Step(key="draft", depends_on=["report"], primary=Candidate(tool="google.gmail.draft.create", arguments={
                "to": [spec.recipient], "subject": spec.title, "text": spec.notes,
            }, bindings={"attachments": Binding(source="report", transform="artifact")}, verification="provider")),
            Step(key="event", depends_on=["report"], primary=Candidate(tool="google.calendar.create", arguments={
                "title": spec.title, "description": spec.notes, "start": spec.start, "end": spec.end,
                "timezone": spec.timezone, "reminder_minutes": 15,
            }, verification="provider")),
        ]

    def organize(self, prefix, requirements):
        spec = OrganizeRequirements.model_validate(requirements)
        directory = prefix + "_organized"
        filename = spec.filename or spec.source_path.rsplit("/", 1)[-1]
        return [
            Step(key="source", primary=Candidate(tool="file.stat", arguments={
                "path": spec.source_path, "expected_sha256": spec.source_sha256,
            }, verification="stat")),
            Step(key="directory", primary=Candidate(tool="directory.create", arguments={"path": directory},
                                                   verification="directory")),
            Step(key="copy", depends_on=["source", "directory"], primary=Candidate(
                tool="file.copy", arguments={"path": spec.source_path, "destination": f"{directory}/{filename}"},
                bindings={"source_sha256": Binding(source="source", transform="artifact_sha256")},
                verification="copy", artifact_bytes=32768,
            )),
        ]


provider: ToolPlanProvider = DeterministicToolPlanner()
