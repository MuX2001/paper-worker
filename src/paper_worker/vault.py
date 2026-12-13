"""Portable writing settings for a single vault."""

from pathlib import Path, PureWindowsPath

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

from pydantic import BaseModel, ConfigDict, Field

MANIFEST = ".paper-worker.toml"
DEFAULT_TEMPLATE = Path(__file__).with_name("defaults") / "paper.md"


class Formatting(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    require_math: bool = False
    require_admonition: bool = False


class VaultSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    papers: str = "papers"
    surveys: str = "surveys"
    template: str | None = None
    rules: list[str] = Field(default_factory=list)
    examples: list[str] = Field(default_factory=list)
    formatting: Formatting = Field(default_factory=Formatting)


def vault_root(directory: Path) -> Path:
    directory = directory.expanduser().resolve()
    for path in (directory, *directory.parents):
        if (path / MANIFEST).is_file() or (path / ".obsidian").is_dir():
            return path
    return directory


def outside_vault(path: Path, root: Path) -> None:
    if path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Local worker files must be outside the vault: {path}")


class Vault:
    def __init__(self, directory: Path):
        self.root = vault_root(directory)
        manifest = self.root / MANIFEST
        self.settings = VaultSettings()
        if manifest.exists():
            if not manifest.resolve().is_relative_to(self.root):
                raise ValueError(f"{MANIFEST} points outside the vault")
            with manifest.open("rb") as stream:
                self.settings = VaultSettings.model_validate(tomllib.load(stream))
        self.papers = self.path("papers", self.settings.papers)
        self.surveys = self.path("surveys", self.settings.surveys)
        for field, dest in (("papers", self.papers), ("surveys", self.surveys)):
            if dest.exists() and not dest.is_dir():
                raise ValueError(f"{field} destination must be a directory: {dest}")
        self.template = DEFAULT_TEMPLATE
        if self.settings.template is not None:
            self.template = self.required_file("template", self.settings.template)
        self.rules = [self.required_file("rules", item) for item in self.settings.rules]
        self.examples = [self.path("examples", item) for item in self.settings.examples]

    def path(self, field: str, relative: str) -> Path:
        portable = PureWindowsPath(relative)
        if not relative.strip() or portable.anchor or ".." in portable.parts:
            raise ValueError(f"{field} requires a vault-relative path: {relative}")
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"{field} points outside the vault: {relative}")
        return path

    def required_file(self, field: str, relative: str) -> Path:
        path = self.path(field, relative)
        if not path.is_file():
            raise ValueError(f"Missing {field} file: {relative}")
        return path
