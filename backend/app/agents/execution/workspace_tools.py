"""Built-in filesystem, analysis, and report tools."""
import base64
import csv
import hashlib
import io
import json
import math
from statistics import mean
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from app.agents.execution.registry import Output, Tool, ToolModel, register
from app.agents.execution.workspace import checked_path

PathValue = Annotated[str, Field(min_length=1, max_length=240), AfterValidator(checked_path)]
Text = Annotated[str, Field(max_length=65536)]
Format = Literal["txt", "csv", "json", "md", "pdf", "docx"]
MEDIA = {"txt": "text/plain", "csv": "text/csv", "json": "application/json", "md": "text/markdown",
         "pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


class PathInput(ToolModel):
    path: PathValue


class FileRead(PathInput):
    offset: int = Field(default=0, ge=0, le=1048576)
    length: int = Field(default=131072, ge=1, le=131072)
    expected_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None


class FileWrite(PathInput):
    content: Text


class Transfer(PathInput):
    destination: PathValue
    source_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None


class FileStat(PathInput):
    expected_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None


class Search(ToolModel):
    name_contains: Annotated[str, Field(max_length=80)] = ""


class FileOutput(Output):
    content: str
    encoding: Literal["utf-8", "base64"]
    next_offset: int | None = None


class SearchOutput(Output):
    paths: list[str]


class StatOutput(Output):
    kind: Literal["file", "directory"]


class Report(PathInput):
    format: Format
    title: Annotated[str, Field(max_length=160)]
    content: Text


class Analysis(PathInput):
    format: Literal["csv", "json", "txt"]
    column: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    source_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None


class AnalysisOutput(Output):
    count: int
    numeric_count: int = 0
    minimum: float | None = None
    maximum: float | None = None
    average: float | None = None


def text_write(workspace, request, *, update=False):
    with workspace.transaction(write=True) as db:
        artifact = workspace.put(db, request.path, request.content.encode(), "text/plain", update=update)
    return Output(artifacts=[artifact])


def mkdir(workspace, request):
    with workspace.transaction(write=True) as db:
        workspace.put(db, request.path, None, None)
    return Output()


def read(workspace, request):
    with workspace.transaction() as db:
        data, media = workspace.get(db, request.path)
    if data is None:
        raise ValueError("Workspace entry is a directory.")
    if request.expected_sha256 and hashlib.sha256(data).hexdigest() != request.expected_sha256:
        raise PermissionError("Workspace file changed after it was approved.")
    end = request.offset + request.length
    chunk = data[request.offset:end]
    try:
        content, encoding = chunk.decode(), "utf-8"
    except UnicodeDecodeError:
        content, encoding = base64.b64encode(chunk).decode(), "base64"
    return FileOutput(content=content, encoding=encoding, next_offset=end if end < len(data) else None,
                      artifacts=[workspace.artifact(request.path, data, media)])


def stat(workspace, request):
    with workspace.transaction() as db:
        data, media = workspace.get(db, request.path)
    if request.expected_sha256 and (data is None or hashlib.sha256(data).hexdigest() != request.expected_sha256):
        raise PermissionError("Workspace file does not match its approved hash.")
    if data is None:
        return StatOutput(kind="directory")
    return StatOutput(kind="file", artifacts=[workspace.artifact(request.path, data, media)])


def transfer(workspace, request, *, move=False):
    with workspace.transaction(write=True) as db:
        data, media = workspace.get(db, request.path)
        if data is None:
            raise ValueError("Copy and move apply to files.")
        if request.source_sha256 and hashlib.sha256(data).hexdigest() != request.source_sha256:
            raise PermissionError("Workspace file changed after approval.")
        if move:
            db.execute("DELETE FROM files WHERE owner=? AND goal=? AND path=?", (*workspace.scope, request.path))
        artifact = workspace.put(db, request.destination, data, media)
    return Output(artifacts=[artifact])


def search(workspace, request):
    with workspace.transaction() as db:
        rows = db.execute(
            "SELECT path FROM files WHERE owner=? AND goal=? AND instr(lower(path), lower(?)) > 0 ORDER BY path LIMIT 200",
            (*workspace.scope, request.name_contains),
        )
        return SearchOutput(paths=[row[0] for row in rows])


def analyze(workspace, request):
    with workspace.transaction() as db:
        data, _ = workspace.get(db, request.path)
    if data is None or len(data) > 262144:
        raise ValueError("Dataset must be a file with at most 256 KiB.")
    if request.source_sha256:
        if hashlib.sha256(data).hexdigest() != request.source_sha256:
            raise PermissionError("Dataset has changed since it was verified.")
    content = data.decode()
    if request.format == "csv":
        reader = csv.DictReader(io.StringIO(content), strict=True)
        if request.column and request.column not in (reader.fieldnames or []):
            raise ValueError("Dataset column is missing.")
        records = list(reader)
    elif request.format == "json":
        records = json.loads(content)
        if not isinstance(records, list):
            raise ValueError("JSON dataset must be an array.")
    else:
        records = content.splitlines()
    numbers = []
    for record in records:
        value = record.get(request.column) if request.column and isinstance(record, dict) else record
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            continue
        try:
            number = float(value)
        except (ValueError, OverflowError):
            continue
        if math.isfinite(number):
            numbers.append(number)
    if not numbers:
        return AnalysisOutput(count=len(records))
    return AnalysisOutput(count=len(records), numeric_count=len(numbers), minimum=min(numbers),
                          maximum=max(numbers), average=mean(numbers))


def render(request):
    fmt = request.format
    if fmt == "json":
        return json.dumps(json.loads(request.content), ensure_ascii=False, allow_nan=False, indent=2).encode()
    if fmt == "csv":
        result = io.StringIO(newline="")
        writer = csv.writer(result)
        for row in csv.reader(io.StringIO(request.content), strict=True):
            # Prevent formula injection when CSV artifacts are opened in a spreadsheet.
            writer.writerow([
                "'" + cell if cell.lstrip().startswith(("=", "+", "-", "@"))
                and not cell.lstrip().lstrip("-+").replace(".", "", 1).isdigit() else cell
                for cell in row
            ])
        return result.getvalue().encode()
    if fmt == "pdf":
        from xml.sax.saxutils import escape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate

        result = io.BytesIO()
        styles = getSampleStyleSheet()
        paragraphs = [Paragraph(escape(request.title), styles["Title"])]
        paragraphs.extend(Paragraph(escape(line) or "&#160;", styles["BodyText"])
                          for line in request.content.splitlines())
        SimpleDocTemplate(result, invariant=1).build(paragraphs)
        return result.getvalue()
    if fmt == "docx":
        from docx import Document

        result = io.BytesIO()
        document = Document()
        document.add_heading(request.title, 0)
        for line in request.content.splitlines():
            document.add_paragraph(line)
        document.save(result)
        return result.getvalue()
    title = f"# {request.title}" if fmt == "md" else request.title
    return f"{title}\n\n{request.content}\n".encode()


def report(workspace, request):
    if not checked_path(request.path).endswith("." + request.format) or request.content.count("\n") > 600:
        raise ValueError("Report extension must match its format and content must fit within 601 lines.")
    data = render(request)
    with workspace.transaction(write=True) as db:
        artifact = workspace.put(db, request.path, data, MEDIA[request.format])
    return Output(artifacts=[artifact])


def register_builtins():
    for identifier, description, schema, result, handler, permission in (
        ("file.create", "Create a workspace text file.", FileWrite, Output, text_write, "workspace.write"),
        ("file.update", "Replace the contents of a workspace file.", FileWrite, Output,
         lambda w, r: text_write(w, r, update=True), "workspace.write"),
        ("file.read", "Read a bounded byte range of a workspace file.", FileRead, FileOutput, read, "workspace.read"),
        ("file.stat", "Inspect a workspace entry.", FileStat, StatOutput, stat, "workspace.read"),
        ("file.copy", "Copy a workspace file.", Transfer, Output, transfer, "workspace.write"),
        ("file.move", "Move a workspace file.", Transfer, Output,
         lambda w, r: transfer(w, r, move=True), "workspace.write"),
        ("file.search", "Find entries by path substring.", Search, SearchOutput, search, "workspace.read"),
        ("directory.create", "Create a workspace directory.", PathInput, Output, mkdir, "workspace.write"),
        ("data.analyze", "Summarize rows and numeric values.", Analysis, AnalysisOutput, analyze, "workspace.read"),
        ("document.generate", "Generate a workspace report.", Report, Output, report, "workspace.write"),
    ):
        register(Tool(identifier, description, permission, "low", schema, result, handler,
                      evidence="workspace_state"))
