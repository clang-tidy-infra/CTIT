"""Clone test projects defined in projects.json into a work directory."""

import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

from testers.config import load_projects

CLONE_JOBS = 8


def _run(cmd: list[str]) -> str:
    return subprocess.run(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True
    ).stdout


def has_commit(dest_dir: str, commit: str) -> bool:
    result = subprocess.run(
        ["git", "-C", dest_dir, "cat-file", "-e", f"{commit}^{{commit}}"],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def clone_project(
    name: str,
    url: str,
    commit: str,
    dest_dir: str,
    sparse_checkout: list[str] | None = None,
) -> str:
    output = ""
    if not os.path.isdir(dest_dir):
        clone = ["git", "clone", "--depth", "1", "--no-checkout"]
        if sparse_checkout:
            clone.append("--filter=blob:none")
        output += _run([*clone, url, dest_dir])

    if sparse_checkout:
        output += _run(
            ["git", "-C", dest_dir, "sparse-checkout", "set", "--no-cone"]
            + sparse_checkout
        )

    if not has_commit(dest_dir, commit):
        output += _run(
            ["git", "-C", dest_dir, "fetch", "--depth", "1", "origin", commit]
        )
    output += _run(
        ["git", "-C", dest_dir, "-c", "advice.detachedHead=false", "checkout", commit]
    )
    return output


def clone_projects(work_dir: str, config_path: str) -> None:
    projects = load_projects(config_path)
    os.makedirs(work_dir, exist_ok=True)

    with ThreadPoolExecutor(CLONE_JOBS) as executor:
        futures = [
            executor.submit(
                clone_project,
                project.name,
                project.url,
                project.commit,
                os.path.join(work_dir, project.name),
                project.sparse_checkout,
            )
            for project in projects
        ]
        for project, future in zip(projects, futures):
            try:
                output = future.result()
            except subprocess.CalledProcessError as e:
                print(f"[{project.name}] Clone failed:\n{e.output}", flush=True)
                raise
            print(f"[{project.name}] Cloned.\n{output}", flush=True)
