#!/usr/bin/env python3
"""Unify project skills and MCP registrations without installing project tools globally."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'scripts'))
import clients
from sync import Change, fingerprint, matches, write


def load_manifest(repo):
    manifest = json.loads((repo / 'projects.json').read_text(), object_pairs_hook=clients.unique_json_pairs)
    if manifest.get('version') != 1:
        raise ValueError('未支持的项目清单版本')
    ids = [project['id'] for project in manifest['projects']]
    if len(ids) != len(set(ids)):
        raise ValueError('项目 id 重复')
    for name, server in manifest['servers'].items():
        shared = server.get('shared', False)
        if not isinstance(shared, bool):
            raise ValueError(f'MCP shared 标记必须是布尔值：{name}')
    for project in manifest['projects']:
        if len(project['servers']) != len(set(project['servers'])):
            raise ValueError(f'同一项目重复绑定了 MCP：{project["id"]}')
    bindings = [name for project in manifest['projects'] for name in project['servers']]
    counts = Counter(bindings)
    if set(counts) != set(manifest['servers']):
        raise ValueError('托管 MCP 定义与项目绑定不一致')
    for name, count in counts.items():
        if count > 1 and not manifest['servers'][name].get('shared', False):
            raise ValueError(f'未声明 shared 的托管 MCP 只能绑定一个项目：{name}')
    return manifest


def canonical_skills(project, root):
    if not project.get('skills_source'):
        return {}
    source = root / project['skills_source']
    if not source.is_dir():
        raise ValueError(f'项目 skills 公共源不存在；先人工适配到 {source}，不要直接套用其他客户端源')
    output = {}
    for path in sorted(source.rglob('*')):
        if path.name == '.DS_Store' or '__pycache__' in path.parts:
            continue
        if path.is_symlink():
            raise ValueError(f'公共源中含未处理的嵌套软链：{path}')
        if path.is_file():
            relative = path.relative_to(source)
            output[str(relative)] = path.read_bytes()
    names = {Path(name).parts[0] for name in output if Path(name).name == 'SKILL.md'}
    if not names or any(Path(name).parts[0] not in names for name in output):
        raise ValueError(f'项目 skills 目录结构不完整：{root}')
    return output


def dependency_paths(repo, home):
    manifest = load_manifest(repo)
    paths = [repo / 'projects.json', repo / 'clients.py']
    for project in manifest['projects']:
        root = clients.local_path(project['path'], home).resolve()
        paths.extend([root / 'AGENTS.md', root / '.claude/settings.json'])
        if project.get('skills_source'):
            source = root / project['skills_source']
            paths.append(source if source.is_dir() else root / project['skills_seed'])
        for spec in clients.PROJECT_CLIENTS.values():
            paths.extend([root / spec['mcp'], root / spec['skills']])
    paths.extend(home / spec['global'] for spec in clients.PROJECT_CLIENTS.values())
    paths.extend(home / spec['path'] for spec in clients.EXTRA_GLOBAL_MCP)
    other_configs, _ = clients.other_project_configs(home)
    paths.extend(spec['file'] for spec in other_configs)
    return list(dict.fromkeys(paths))


def make_plan(repo, home):
    manifest = load_manifest(repo)
    changes = []
    roots = [clients.local_path(project['path'], home).resolve() for project in manifest['projects']]
    if len(roots) != len(set(roots)):
        raise ValueError('项目目录重复')
    for server in manifest['servers'].values():
        core = clients.resolved_server(server, home)
        required = [clients.local_path(value, home) for value in server.get('required_files', [])]
        if not Path(core['command']).is_file() or any(not path.is_file() for path in required):
            raise ValueError('MCP 启动程序或入口文件不存在；停止生成不可执行配置')
    for project, root in zip(manifest['projects'], roots):
        source_files = canonical_skills(project, root)
        names = sorted({Path(name).parts[0] for name in source_files if Path(name).name == 'SKILL.md'})
        for relative, data in source_files.items():
            changes.append(Change(root / project['skills_source'] / relative, 'file', data))
        linked_skill_roots = set()
        for client, spec in clients.PROJECT_CLIENTS.items():
            if names:
                destination = root / spec['skills']
                if destination not in linked_skill_roots:
                    linked_skill_roots.add(destination)
                    if destination.is_dir():
                        for existing in sorted(destination.iterdir()):
                            if not existing.name.startswith('.') and existing.name not in names:
                                changes.append(Change(existing, 'absent', None))
                    for name in names:
                        changes.append(Change(destination / name, 'link', root / project['skills_source'] / name))
            path = root / spec['mcp']
            changes.append(Change(path, 'file', clients.project_native_content(client, project, manifest, home, path)))
            if spec.get('rule_entry'):
                changes.append(Change(root / spec['rule_entry'], 'file', b'@AGENTS.md\n'))
        changes.append(Change(root / 'AGENTS.md', 'file', clients.project_rules_content(project, root)))
        changes.append(Change(root / '.agent-config/clients.md', 'file', clients.project_adapter_text(project, manifest, repo, home).encode()))
        settings = root / '.claude/settings.json'
        document = clients.read_native(settings, 'json')
        existing = document.get('enabledMcpjsonServers', [])
        if not isinstance(existing, list):
            raise ValueError(f'项目 MCP 批准列表不是数组：{settings}')
        names_to_keep = [name for name in existing if not clients.owns_mcp(name, {}, manifest, home)]
        document['enabledMcpjsonServers'] = list(dict.fromkeys(names_to_keep + project['servers']))
        changes.append(Change(settings, 'file', clients.dump_native(document, 'json')))
    global_specs = [dict(spec, path=spec['global']) for spec in clients.PROJECT_CLIENTS.values()]
    global_specs += clients.EXTRA_GLOBAL_MCP
    for spec in global_specs:
        path = home / spec['path']
        data = clients.clean_global_content(path, spec, manifest, home)
        if data is not None:
            changes.append(Change(path, 'file', data))
    owned_paths = {change.path for change in changes}
    other_configs, _ = clients.other_project_configs(home)
    for spec in other_configs:
        path = spec['file']
        if path in owned_paths:
            continue
        data = clients.clean_removed_project_content(path, spec, manifest)
        if data is not None:
            changes.append(Change(path, 'file', data))
    paths = [change.path for change in changes]
    if len(paths) != len(set(paths)):
        raise ValueError('项目同步目标重复')
    return changes


def synchronize(repo, home, apply=False, check=False):
    dependencies = {str(path): fingerprint(path) for path in dependency_paths(repo, home)}
    plan = make_plan(repo, home)
    if any(fingerprint(Path(path)) != value for path, value in dependencies.items()):
        raise ValueError('生成计划期间输入被修改，停止安装')
    pending = [change for change in plan if not matches(change)]
    for change in pending:
        print(f'{"移除" if change.kind == "absent" else "更新"} {change.path}')
    if check:
        print(f'项目磁盘核对：{len(plan) - len(pending)}/{len(plan)} 项一致')
        return int(bool(pending))
    if not apply:
        print(f'只读预览：{len(pending)} 项变更；--apply 直接安装并核对。')
        return 0
    if not pending:
        print('项目配置已一致，无需更新。')
        return 0
    if any(fingerprint(Path(path)) != value for path, value in dependencies.items()):
        raise ValueError('安装前输入被修改；停止安装')
    for change in pending:
        write(change)
    remaining = [change.path for change in make_plan(repo, home) if not matches(change)]
    if remaining:
        raise ValueError('项目安装后不一致：' + ', '.join(map(str, remaining)))
    print(f'已同步 {len(pending)} 项。')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--home', type=Path, default=Path.home())
    args = parser.parse_args()
    try:
        return synchronize(REPO, args.home.expanduser().resolve(), args.apply, args.check)
    except (ValueError, OSError) as error:
        print(f'项目同步失败：{error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
