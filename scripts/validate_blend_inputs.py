#!/usr/bin/env python3
"""Validate Blender render workflow inputs, packed .blend files, and workflow YAML."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

ALLOWED_BLENDER_VERSIONS = ("5.3.1", "4.2.3")
BLEND_FILE_RE = re.compile(r"^jobs/[A-Za-z0-9._/-]+\.blend$")
OUTPUT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/v1"
WORKFLOW_INPUTS = (
    "blend_file",
    "start_frame",
    "end_frame",
    "fps",
    "samples",
    "shards",
    "blender_version",
    "output_name",
)


class ValidationError(Exception):
    pass


def fail(message: str) -> None:
    raise ValidationError(message)


def parse_int(name: str, value: str, minimum: int, maximum: int | None = None) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        fail(f"{name} must be an integer, got {value!r}")
    if parsed < minimum:
        fail(f"{name} must be >= {minimum}, got {parsed}")
    if maximum is not None and parsed > maximum:
        fail(f"{name} must be <= {maximum}, got {parsed}")
    return parsed


def validate_blend_path(blend_file: str) -> Path:
    raw = (blend_file or "").strip()
    if not raw:
        fail("blend_file is required")
    if raw.startswith("/") or "\\" in raw or ".." in Path(raw).parts:
        fail(f"blend_file must be a relative path under jobs/, got {raw!r}")
    if not BLEND_FILE_RE.match(raw):
        fail(
            "blend_file must look like jobs/scene.blend "
            f"(letters, numbers, ., _, -, / only), got {raw!r}"
        )
    return Path(raw)


def is_lfs_pointer(path: Path) -> bool:
    try:
        header = path.read_bytes()[:128]
    except OSError as exc:
        fail(f"unable to read {path}: {exc}")
    return header.startswith(LFS_POINTER_PREFIX)


def is_blend_payload(path: Path) -> bool:
    header = path.read_bytes()[:12]
    if header.startswith(b"BLENDER"):
        return True
    # gzip-compressed .blend
    if header.startswith(b"\x1f\x8b"):
        return True
    # zstd-compressed .blend (Blender 3.0+)
    if header.startswith(b"\x28\xb5\x2f\xfd"):
        return True
    return False


def validate_blend_file_on_disk(path: Path) -> None:
    if not path.is_file():
        fail(f"blend file not found: {path}")
    if is_lfs_pointer(path):
        fail(
            f"{path} is a Git LFS pointer, not the packed .blend payload. "
            "Install Git LFS and run `git lfs pull`."
        )
    size = path.stat().st_size
    if size < 12:
        fail(f"{path} is too small to be a .blend file ({size} bytes)")
    if not is_blend_payload(path):
        fail(
            f"{path} does not look like a Blender file "
            "(expected BLENDER header or gzip/zstd compressed blend)"
        )


def validate_inputs(
    blend_file: str,
    start_frame: str,
    end_frame: str,
    fps: str,
    samples: str,
    shards: str,
    blender_version: str,
    output_name: str,
    check_file: bool = False,
    repo_root: Path | None = None,
) -> dict:
    blend_path = validate_blend_path(blend_file)
    start = parse_int("start_frame", start_frame, 0)
    end = parse_int("end_frame", end_frame, 0)
    if end < start:
        fail(f"end_frame ({end}) must be >= start_frame ({start})")
    fps_value = parse_int("fps", fps, 1, 120)
    samples_value = parse_int("samples", samples, 0, 100000)
    shards_value = parse_int("shards", shards, 1, 20)
    version = (blender_version or "").strip()
    if version not in ALLOWED_BLENDER_VERSIONS:
        if not VERSION_RE.match(version):
            fail(
                "blender_version must be 5.3.1 or 4.2.3 "
                f"(or another major.minor.patch), got {blender_version!r}"
            )
    name = (output_name or "").strip()
    if name.lower().endswith(".mp4"):
        name = name[: -len(".mp4")]
    if not name or not OUTPUT_NAME_RE.match(name):
        fail(
            "output_name must be a non-empty filename stem using "
            f"letters, numbers, ., _, -, got {output_name!r}"
        )

    if check_file:
        root = repo_root or Path.cwd()
        validate_blend_file_on_disk(root / blend_path)

    total = end - start + 1
    shard_count = min(shards_value, total)
    return {
        "blend_file": blend_path.as_posix(),
        "start_frame": start,
        "end_frame": end,
        "fps": fps_value,
        "samples": samples_value,
        "shards": shard_count,
        "blender_version": version,
        "output_name": name,
        "total_frames": total,
    }


def build_matrix(start: int, end: int, shards: int) -> dict:
    total = end - start + 1
    count = max(1, min(20, shards, total))
    step = math.ceil(total / count)
    include = []
    for index in range(count):
        shard_start = start + index * step
        shard_end = min(end, shard_start + step - 1)
        if shard_start <= shard_end:
            include.append({"id": index + 1, "start": shard_start, "end": shard_end})
    if not include:
        fail("failed to split frames into shards")
    covered = sum(item["end"] - item["start"] + 1 for item in include)
    if covered != total:
        fail(f"shard coverage {covered} does not match total frames {total}")
    return {"include": include}


def load_yaml(path: Path):
    try:
        import yaml
    except ImportError:
        fail("PyYAML is required to validate workflow YAML (pip install pyyaml)")
    try:
        with path.open("r", encoding="utf-8") as handle:
            return yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        fail(f"invalid YAML in {path}: {exc}")
    except OSError as exc:
        fail(f"unable to read {path}: {exc}")


def validate_workflow(path: Path) -> None:
    if not path.is_file():
        fail(f"workflow file not found: {path}")
    data = load_yaml(path)
    if not isinstance(data, dict):
        fail("workflow YAML must be a mapping")
    # PyYAML 1.1 treats bare `on` as boolean True.
    trigger = data.get("on", data.get(True))
    if not isinstance(trigger, dict) or "workflow_dispatch" not in trigger:
        fail("workflow must define on.workflow_dispatch")
    dispatch = trigger["workflow_dispatch"] or {}
    inputs = dispatch.get("inputs") if isinstance(dispatch, dict) else None
    if not isinstance(inputs, dict):
        fail("workflow_dispatch.inputs must be a mapping")
    missing = [name for name in WORKFLOW_INPUTS if name not in inputs]
    if missing:
        fail(f"workflow_dispatch is missing inputs: {', '.join(missing)}")
    jobs = data.get("jobs")
    if not isinstance(jobs, dict):
        fail("workflow must define jobs")
    for required_job in ("plan", "render", "stitch"):
        if required_job not in jobs:
            fail(f"workflow is missing job: {required_job}")
    render = jobs["render"]
    strategy = render.get("strategy") if isinstance(render, dict) else None
    if not isinstance(strategy, dict) or "matrix" not in strategy:
        fail("render job must use a matrix strategy")
    stitch_steps = jobs["stitch"].get("steps") if isinstance(jobs["stitch"], dict) else None
    if not isinstance(stitch_steps, list):
        fail("stitch job must define steps")
    stitch_text = json.dumps(stitch_steps)
    if "ffmpeg" not in stitch_text:
        fail("stitch job must invoke ffmpeg")


def write_github_output(values: dict) -> None:
    output_path = os.environ.get("GITHUB_OUTPUT")
    if not output_path:
        return
    with open(output_path, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blend-file", default=os.environ.get("BLEND_FILE", ""))
    parser.add_argument("--start-frame", default=os.environ.get("START_FRAME", "1"))
    parser.add_argument("--end-frame", default=os.environ.get("END_FRAME", "1200"))
    parser.add_argument("--fps", default=os.environ.get("FPS", "30"))
    parser.add_argument("--samples", default=os.environ.get("SAMPLES", "0"))
    parser.add_argument("--shards", default=os.environ.get("SHARDS", "16"))
    parser.add_argument(
        "--blender-version", default=os.environ.get("BLENDER_VERSION", "5.3.1")
    )
    parser.add_argument("--output-name", default=os.environ.get("OUTPUT_NAME", "render"))
    parser.add_argument(
        "--check-file",
        action="store_true",
        help="Require the .blend file to exist and be a real packed blend, not an LFS pointer",
    )
    parser.add_argument(
        "--emit-matrix",
        action="store_true",
        help="Print the GitHub Actions matrix JSON and write plan outputs",
    )
    parser.add_argument(
        "--workflow",
        type=Path,
        help="Validate GitHub Actions workflow YAML instead of render inputs",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="Repository root used with --check-file",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.workflow:
            validate_workflow(args.workflow)
            print(f"OK: {args.workflow} is valid GitHub Actions YAML")
            return 0

        validated = validate_inputs(
            blend_file=args.blend_file,
            start_frame=args.start_frame,
            end_frame=args.end_frame,
            fps=args.fps,
            samples=args.samples,
            shards=args.shards,
            blender_version=args.blender_version,
            output_name=args.output_name,
            check_file=args.check_file,
            repo_root=args.repo_root,
        )
        matrix = build_matrix(
            validated["start_frame"], validated["end_frame"], validated["shards"]
        )
        if args.emit_matrix:
            matrix_json = json.dumps(matrix, separators=(",", ":"))
            print(matrix_json)
            write_github_output(
                {
                    "matrix": matrix_json,
                    "blend_file": validated["blend_file"],
                    "start_frame": validated["start_frame"],
                    "end_frame": validated["end_frame"],
                    "fps": validated["fps"],
                    "samples": validated["samples"],
                    "shards": validated["shards"],
                    "blender_version": validated["blender_version"],
                    "output_name": validated["output_name"],
                    "total_frames": validated["total_frames"],
                }
            )
        else:
            print(json.dumps({"ok": True, **validated, "matrix": matrix}, indent=2))
        return 0
    except ValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
