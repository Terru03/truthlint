"""CI configuration: GitHub Actions workflows and GitLab CI."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from . import yamlx


@dataclass
class CIStep:
    workflow: str
    job: str
    name: str | None
    uses: str | None
    run: str | None
    run_line: int | None
    with_: dict[str, Any]
    with_lines: dict[str, int | None]
    working_directory: str | None
    line: int | None


@dataclass
class CIRuntimeClaim:
    runtime: str  # "python" | "node" | "go"
    raw: str
    path: str
    line: int | None
    via: str


@dataclass
class CIConfig:
    path: str
    system: str  # "github-actions" | "gitlab-ci"
    steps: list[CIStep] = field(default_factory=list)
    runtime_claims: list[CIRuntimeClaim] = field(default_factory=list)
    error: str | None = None


_MATRIX_REF = re.compile(r"^\$\{\{\s*matrix\.([A-Za-z0-9_-]+)\s*\}\}$")


def _matrix_values(
    strategy: Any, key: str, *, skip_ambiguous: bool = False
) -> list[tuple[str, int | None]]:
    if not isinstance(strategy, dict):
        return []
    matrix = strategy.get("matrix")
    if not isinstance(matrix, dict):
        return []
    if (
        skip_ambiguous
        and key not in matrix
        and any(name not in ("include", "exclude") for name, _ in yamlx.items(matrix))
    ):
        # A later include can replace a value added to another matrix axis.
        return []
    out: list[tuple[str, int | None]] = []
    vals = matrix.get(key)
    line = yamlx.value_line(matrix, key)
    if isinstance(vals, list):
        out += [(str(v), line) for v in vals if not isinstance(v, dict | list)]
    elif isinstance(vals, str | int | float) and not str(vals).startswith("${{"):
        out.append((str(vals), line))
    exclusions = matrix.get("exclude")
    if skip_ambiguous and exclusions:
        # Without expanding every combination, keep only values that no exclusion
        # could remove. Explicit include entries are applied after exclusions.
        if not isinstance(exclusions, list) or any(
            not isinstance(exclusion, dict)
            or key not in exclusion
            or not isinstance(exclusion[key], str | int | float)
            or "${{" in str(exclusion[key])
            for exclusion in exclusions
        ):
            out = []
        else:
            excluded = {str(exclusion[key]) for exclusion in exclusions}
            out = [(val, line) for val, line in out if val not in excluded]
    for inc in matrix.get("include") or []:
        if isinstance(inc, dict) and key in inc:
            out.append((str(inc[key]), yamlx.value_line(inc, key)))
    return out


def parse_github_workflow(text: str, path: str) -> CIConfig:
    cfg = CIConfig(path, "github-actions")
    try:
        data = yamlx.load_yaml(text)
    except Exception as exc:  # yaml.YAMLError and friends
        cfg.error = f"invalid YAML: {str(exc).splitlines()[0]}"
        return cfg
    if not isinstance(data, dict):
        cfg.error = "workflow is not a mapping"
        return cfg
    jobs = data.get("jobs")
    wf_defaults_dir = _defaults_wd(data)
    for job_name, job in yamlx.items(jobs):
        if not isinstance(job, dict):
            continue
        job_wd = _defaults_wd(job) or wf_defaults_dir
        strategy = job.get("strategy")
        for step in job.get("steps") or []:
            if not isinstance(step, dict):
                continue
            with_ = step.get("with") if isinstance(step.get("with"), dict) else {}
            with_lines = {k: yamlx.value_line(with_, k) for k, _ in yamlx.items(with_)}
            run = step.get("run") if isinstance(step.get("run"), str) else None
            s = CIStep(
                workflow=path,
                job=str(job_name),
                name=step.get("name") if isinstance(step.get("name"), str) else None,
                uses=step.get("uses") if isinstance(step.get("uses"), str) else None,
                run=run,
                run_line=yamlx.value_line(step, "run") if run else None,
                with_=dict(yamlx.items(with_)),
                with_lines=with_lines,
                working_directory=step.get("working-directory")
                if isinstance(step.get("working-directory"), str)
                else job_wd,
                line=step.get("__line__"),
            )
            cfg.steps.append(s)
            if s.uses:
                action = s.uses.split("@", 1)[0].lower()
                for runtime, act, key in (
                    ("python", "actions/setup-python", "python-version"),
                    ("node", "actions/setup-node", "node-version"),
                    ("go", "actions/setup-go", "go-version"),
                ):
                    if action == act and key in s.with_:
                        raw = str(s.with_[key])
                        mref = _MATRIX_REF.match(raw.strip())
                        if mref:
                            for val, line in _matrix_values(
                                strategy, mref.group(1), skip_ambiguous=runtime == "go"
                            ):
                                cfg.runtime_claims.append(
                                    CIRuntimeClaim(runtime, val, path, line, f"{job_name} matrix")
                                )
                        elif "${{" not in raw:
                            # setup-go accepts one version selector, including ranges.
                            pieces = [raw] if runtime == "go" else raw.split("\n")
                            via = f"{job_name} {act}" if runtime == "go" else act
                            for piece in pieces:
                                if piece.strip():
                                    cfg.runtime_claims.append(
                                        CIRuntimeClaim(
                                            runtime,
                                            piece.strip(),
                                            path,
                                            s.with_lines.get(key),
                                            via,
                                        )
                                    )
        container = job.get("container")
        image = (
            container
            if isinstance(container, str)
            else (container or {}).get("image")
            if isinstance(container, dict)
            else None
        )
        if isinstance(image, str):
            _image_claim(
                cfg, image, path, yamlx.value_line(job, "container"), f"{job_name} container"
            )
    return cfg


def _defaults_wd(obj: Any) -> str | None:
    if not isinstance(obj, dict):
        return None
    d = obj.get("defaults")
    if isinstance(d, dict) and isinstance(d.get("run"), dict):
        wd = d["run"].get("working-directory")
        return wd if isinstance(wd, str) else None
    return None


def _image_claim(cfg: CIConfig, image: str, path: str, line: int | None, via: str) -> None:
    m = re.match(r"^(?:[\w.-]+/)*(python|node):(\d+(?:\.\d+)*)", image.strip())
    if m:
        cfg.runtime_claims.append(CIRuntimeClaim(m.group(1), m.group(2), path, line, via))


_GITLAB_GLOBALS = {
    "default",
    "include",
    "stages",
    "variables",
    "workflow",
    "spec",
    "image",
    "services",
    "cache",
    "before_script",
    "after_script",
}
_GITLAB_SCRIPTS = ("before_script", "script", "after_script")


def _gitlab_sources(jobs: dict, name: str, defaults: Any) -> dict[str, dict]:
    """Keep the original mapping for each field so evidence points at its definition."""
    sources: dict[str, dict] = {}
    pending = [name]
    seen = set()
    inherit = None
    while pending:
        current = pending.pop()
        if current in seen or current not in jobs:
            continue
        seen.add(current)
        job = jobs[current]
        for key in ("image", *_GITLAB_SCRIPTS):
            if key in job:
                sources.setdefault(key, job)
        policy = job.get("inherit")
        if inherit is None and isinstance(policy, dict):
            inherit = policy.get("default")
        # LIFO visits the last parent first. Script arrays replace earlier arrays.
        parents = job.get("extends")
        if isinstance(parents, str):
            pending.append(parents)
        elif isinstance(parents, list):
            pending.extend(p for p in parents if isinstance(p, str))
    if isinstance(defaults, dict) and inherit is not False:
        for key in ("image", "before_script", "after_script"):
            if key in defaults and (not isinstance(inherit, list) or key in inherit):
                sources.setdefault(key, defaults)
    return sources


def parse_gitlab_ci(text: str, path: str) -> CIConfig:
    cfg = CIConfig(path, "gitlab-ci")
    try:
        data = yamlx.load_yaml(text)
    except Exception as exc:
        cfg.error = f"invalid YAML: {str(exc).splitlines()[0]}"
        return cfg
    if not isinstance(data, dict):
        return cfg
    if isinstance(data.get("image"), str):
        _image_claim(cfg, data["image"], path, yamlx.value_line(data, "image"), "default image")
    jobs = {
        name: job
        for name, job in yamlx.items(data)
        if isinstance(name, str) and name not in _GITLAB_GLOBALS and isinstance(job, dict)
    }
    for job_name in jobs:
        if job_name.startswith("."):
            continue
        sources = _gitlab_sources(jobs, job_name, data.get("default"))
        image_source = sources.get("image", {})
        img = image_source.get("image")
        if isinstance(img, str):
            _image_claim(
                cfg, img, path, yamlx.value_line(image_source, "image"), f"{job_name} image"
            )
        for key in _GITLAB_SCRIPTS:
            if key not in sources:
                continue
            source = sources[key]
            script = source[key]
            base = yamlx.value_line(source, key)
            for idx, line in enumerate(script if isinstance(script, list) else [script]):
                if isinstance(line, str):
                    cfg.steps.append(
                        CIStep(
                            path,
                            job_name,
                            None,
                            None,
                            line,
                            yamlx.value_line(source, (key, idx))
                            if isinstance(script, list)
                            else base,
                            {},
                            {},
                            None,
                            base,
                        )
                    )
    return cfg
