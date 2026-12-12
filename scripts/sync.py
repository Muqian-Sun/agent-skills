#!/usr/bin/env python3
"""Preview, install, and check the shared global rules and skills."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import clients


@dataclass
class Change:
    path: Path
    kind: str
    value: bytes | Path | None


def fingerprint(path: Path) -> str | None:
    if path.is_symlink():
        return 'link:' + os.readlink(path)
    if not path.exists():
        return None
    if path.is_file():
        return 'file:' + hashlib.sha256(path.read_bytes()).hexdigest()
    if path.is_dir():
        content = [(str(p.relative_to(path)), fingerprint(p)) for p in sorted(path.iterdir())]
        return 'dir:' + hashlib.sha256(json.dumps(content).encode()).hexdigest()
    raise ValueError(f'不支持的目标类型：{path}')


def matches(change: Change) -> bool:
    if change.kind == 'absent':
        return not change.path.exists() and not change.path.is_symlink()
    if change.kind == 'link':
        return change.path.is_symlink() and change.path.resolve() == change.value.resolve()
    return change.path.is_file() and not change.path.is_symlink() and change.path.read_bytes() == change.value


def make_plan(repo: Path, home: Path, selected: list[str]) -> list[Change]:
    skills = repo / 'common/skills'
    names = sorted(p.name for p in skills.iterdir() if p.is_dir() and (p / 'SKILL.md').is_file())
    if not names or not (repo / 'common/RULES.md').is_file():
        raise ValueError('公共底板不完整，停止')
    clients.third_party_status(home)
    changes = []
    for name in selected:
        config = clients.CLIENTS[name]
        root = home / config['skills']
        if root.is_dir():
            for old in sorted(root.iterdir()):
                if not old.name.startswith('.') and old.name not in names + config['keep']:
                    changes.append(Change(old, 'absent', None))
        changes.append(Change(home / config['rule'], 'file', clients.rule_content(name, repo)))
        changes.append(Change(home / config['refs'], 'link', repo / 'common/refs'))
        for skill in names:
            changes.append(Change(root / skill, 'link', skills / skill))
    paths = [item.path for item in changes]
    if len(paths) != len(set(paths)):
        raise ValueError('安装目标重复，停止')
    return changes


def write(change: Change) -> None:
    change.path.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.agent-skills-', dir=change.path.parent))
    previous = stage / 'previous'
    try:
        new = stage / 'new'
        if change.kind == 'file':
            new.write_bytes(change.value)
        elif change.kind == 'link':
            new.symlink_to(change.value, target_is_directory=True)
        if change.path.exists() or change.path.is_symlink():
            change.path.rename(previous)
        try:
            if change.kind != 'absent':
                new.rename(change.path)
        except BaseException:
            if previous.exists() or previous.is_symlink():
                previous.rename(change.path)
            raise
    finally:
        shutil.rmtree(stage)


def sync(repo: Path, home: Path, selected: list[str], apply=False, check=False) -> int:
    plan = make_plan(repo, home, selected)
    pending = [change for change in plan if not matches(change)]
    for change in pending:
        print(f'{"清出旧全局项" if change.kind == "absent" else "安装"} {change.path}')
    if check:
        print(f'磁盘核对：{len(plan) - len(pending)}/{len(plan)} 项一致；账号规则及运行中会话需另验')
        return int(bool(pending))
    if not apply:
        print(f'只读预览：{len(pending)} 项变更。--apply 直接安装并核对。')
        return 0
    if pending:
        for change in pending:
            write(change)
        if not all(matches(change) for change in make_plan(repo, home, selected)):
            raise ValueError('安装后核对失败')
        print(f'已同步 {len(pending)} 项。')
    print('本机文件已核对；旧账号规则由用户删除，新会话实际加载需另验。')
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--clients', nargs='+', choices=clients.CLIENTS, default=list(clients.CLIENTS))
    parser.add_argument('--home', type=Path, default=Path.home())
    args = parser.parse_args()
    try:
        return sync(REPO, args.home.expanduser().absolute(), args.clients, args.apply, args.check)
    except (ValueError, OSError) as error:
        print(f'失败：{error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
