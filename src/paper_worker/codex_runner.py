import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

from .config import Config
from .markdown import DraftError, check_body
from .schemas import PaperAnalysis
from .vault import Vault, outside_vault
from .visual_evidence import render_figures
from .writing_context import writing_context


def command_args(command: str) -> list[str]:
    args = shlex.split(command, posix=os.name != "nt")
    args = [arg.strip('"') for arg in args]
    if not args:
        raise ValueError("Codex command is empty")
    # Prefer native Windows executable: npm .cmd shims need a shell and break quoting.
    if os.name == "nt" and Path(args[0]).stem.lower() == "codex":
        shim = shutil.which("codex.cmd")
        if shim:
            native = list(
                (Path(shim).parent / "node_modules/@openai/codex/node_modules").glob(
                    "@openai/codex-win32-*/vendor/*/bin/codex.exe"
                )
            )
            if native:
                args[0] = str(native[0])
    return args


def authoring_args(command: str) -> list[str]:
    args = command_args(command)
    if args[1:2] != ["exec"]:
        raise ValueError("codex_command must invoke codex exec")
    safe = args[:2]
    options = iter(args[2:])
    for flag in options:
        if flag == "--full-auto":
            continue  # Old default; sandbox policy is set explicitly below.
        if flag in ("-m", "--model", "--local-provider"):
            value = next(options, "")
            if not value or value.startswith("-"):
                raise ValueError(f"Missing value for {flag}")
            safe.extend([flag, value])
        elif flag in ("-c", "--config"):
            setting = next(options, "")
            if not re.fullmatch(r"model_reasoning_effort=[\w\"'-]+", setting):
                raise ValueError("Only model_reasoning_effort can be set via codex_command -c")
            safe.extend([flag, setting])
        elif flag == "--oss":
            safe.append(flag)
        else:
            raise ValueError(f"Unsupported authoring option in codex_command: {flag}")
    return [safe[0], "--ask-for-approval", "never", *safe[1:]] + [
        "--ephemeral",
        "--sandbox",
        "workspace-write",
        "-c",
        "sandbox_workspace_write.writable_roots=[]",
        "-c",
        "sandbox_workspace_write.exclude_tmpdir_env_var=true",
        "-c",
        "sandbox_workspace_write.exclude_slash_tmp=true",
    ]


def run_codex(
    config: Config,
    workspace: Path,
    pdf: Path,
    repo: Path | None,
    log=print,
    *,
    vault: Vault | None = None,
) -> PaperAnalysis:
    vault = vault or Vault(config.obsidian_vault_dir)
    outside_vault(workspace, vault.root)
    if vault.root.is_relative_to(workspace.resolve()):
        raise ValueError("Authoring workspace must not contain the vault")
    args = authoring_args(config.codex_command)
    schema = PaperAnalysis.model_json_schema()
    schema_path = workspace / "analysis.schema.json"
    schema_path.write_text(json.dumps(schema), encoding="utf-8")
    prompt = files("paper_worker").joinpath("prompts/audit_prompt.txt").read_text(encoding="utf-8")
    prompt += "\n" + writing_context(vault)
    images = []
    if pdf.is_file():
        images = render_figures(pdf, (workspace / "paper.txt").read_text(encoding="utf-8"), log)
    prompt += "\nAttached physical PDF pages: " + (", ".join(p.stem for p in images) or "none")
    prompt += f"\nPrimary PDF: {pdf}\nSource metadata: metadata.json\nFull text: paper.txt\nRepository evidence: {repo or 'none'}\n"
    body_path = workspace / "analysis.md"
    index_path = workspace / "analysis.json"
    invocation = (
        args
        + [arg for image in images for arg in ("--image", str(image))]
        + [
            "--skip-git-repo-check",
            "--output-schema",
            str(schema_path),
            "--output-last-message",
            str(index_path),
            "-",
        ]
    )
    for attempt in range(2):
        index_path.unlink(missing_ok=True)
        log(f"Codex analysis ({attempt + 1}/2)")
        result = subprocess.run(
            invocation,
            input=prompt,
            cwd=workspace,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=config.codex_timeout,
            check=False,
        )
        if result.returncode:
            raise RuntimeError(f"Codex exited with {result.returncode}: {result.stderr[-2000:]}")
        try:
            for path in (body_path, index_path):
                if (
                    not path.is_file()
                    or path.is_symlink()
                    or path.resolve().parent != workspace.resolve()
                ):
                    raise DraftError(f"Missing or invalid output file: {path.name}")
            index = PaperAnalysis.model_validate_json(index_path.read_bytes())
            check_body(
                body_path.read_text(encoding="utf-8-sig"),
                vault.settings.formatting,
                index.non_math_reason,
            )
            return index
        except ValueError as exc:
            if attempt:
                raise DraftError(f"Repair failed in {workspace}: {exc}") from exc
            prompt += f"\nRepair the draft and return its short index again. Failed check: {exc}\n"
    raise RuntimeError("Unreachable")
