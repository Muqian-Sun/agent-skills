#!/usr/bin/env python3
"""Report on-disk rules, skills and MCP registrations; never print secret values."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'scripts'))
import clients
from sync_projects import load_manifest


def safe_mcp(name, config):
    if not isinstance(config, dict):
        raise ValueError(f'MCP 配置不是映射：{name}')
    command = config.get('command')
    args = config.get('args', [])
    result = {'name': name, 'fields': sorted(config), 'type': config.get('type', 'stdio' if command else 'http'),
              'command': command if isinstance(command, str) else None,
              'argument_count': len(args),
              'entry_files': [value for value in args if isinstance(value, str) and value.startswith('/') and Path(value).is_file()],
              'environment_keys': sorted(config.get('env', {})),
              'header_keys': sorted(config.get('headers', config.get('http_headers', {}))),
              'enabled': config.get('enabled', not config.get('disabled', False))}
    if config.get('url'):
        url = urlsplit(config['url'])
        result['remote_host'] = url.hostname
    return result


def skill_catalog(root, ignore=()):
    if not root.is_dir():
        return []
    output = []
    ignore = set(ignore) | {'.trash', '.git', '__pycache__'}
    candidates, visited = [], set()
    def fail(error):
        raise error
    for current, directories, files in os.walk(root, followlinks=True, onerror=fail):
        current = Path(current)
        identity = current.resolve()
        if identity in visited:
            directories[:] = []
            continue
        visited.add(identity)
        directories[:] = [name for name in directories if name not in ignore]
        for name in directories:
            child = current / name
            if child.is_symlink() and not child.exists():
                raise ValueError(f'skill 软链已损坏：{child}')
        if 'SKILL.md' in files:
            candidates.append(current / 'SKILL.md')
    for path in sorted(set(candidates)):
        if any(part in ignore for part in path.relative_to(root).parts):
            continue
        text = path.read_text()
        if not text.startswith('---\n') or len(text.split('---', 2)) != 3:
            raise ValueError(f'skill 缺少 frontmatter：{path}')
        metadata = yaml.safe_load(text.split('---', 2)[1])
        if not isinstance(metadata, dict) or not isinstance(metadata.get('name'), str) or not isinstance(metadata.get('description'), str):
            raise ValueError(f'skill 缺少 name/description：{path}')
        output.append({'name': metadata['name'], 'file': str(path), 'source': str(path.resolve()),
                       'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    return output


def extra_skills(repo, home, manifest, current):
    common = (repo / 'common/skills').resolve()
    unified_projects = [(clients.local_path(project['path'], home) / project['skills_source']).resolve()
                        for project in manifest['projects'] if project.get('skills_source')]
    native = [(home / root).resolve() for values in clients.NATIVE_SKILL_ROOTS.values() for root in values]
    output = {'global_by_client': {}, 'project_by_client': {key: [] for key in clients.CLIENTS},
              'compatibility_candidates': {key: [] for key in clients.CLIENTS},
              'editor_project_bundles': [], 'scope': '文件级目录候选，不等于当前会话已加载。模板与兼容目录单列。'}
    cursor_imports = clients.cursor_third_party_enabled(home)
    output['cursor_desktop_third_party_imports_enabled'] = cursor_imports
    output['cursor_cli_import_state'] = '未从桌面开关推断 CLI 状态'
    for client, state in current['clients'].items():
        output['global_by_client'][client] = [item for item in state['global_custom_skills']
            if not Path(item['source']).is_relative_to(common)
            and not any(Path(item['source']).is_relative_to(root) for root in native)]
    for entry in clients.project_skill_roots(home):
        items = skill_catalog(entry['root'])
        for item in items:
            source = Path(item['source'])
            if source.is_relative_to(common) or any(source.is_relative_to(root) for root in unified_projects + native):
                continue
            record = dict(item, project=str(entry['project']), entry_family=entry['family'],
                          template_directory='template' in entry['project'].parts)
            consumers = clients.skill_consumers(entry['family'], home)
            if not consumers:
                output['editor_project_bundles'].append(record)
            for client in consumers:
                if client == 'cursor' and entry['family'] in ['.claude', '.codex'] and cursor_imports is not True:
                    output['compatibility_candidates'][client].append(dict(record, status='disabled' if cursor_imports is False else 'unknown'))
                    continue
                output['project_by_client'][client].append(record)
    for values in output['project_by_client'].values():
        by_source = {}
        for item in values:
            if item['source'] not in by_source:
                by_source[item['source']] = dict(item, entry_paths=[item['file']])
            elif item['file'] not in by_source[item['source']]['entry_paths']:
                by_source[item['source']]['entry_paths'].append(item['file'])
        values[:] = sorted(by_source.values(), key=lambda item: (item['project'], item['name']))
    output['cursor_native_directory_skills'] = [item for item in output['project_by_client']['cursor']
        if any('/.cursor/skills/' in path for path in item['entry_paths'])]
    output['cursor_generic_directory_candidates'] = [item for item in output['project_by_client']['cursor']
        if item not in output['cursor_native_directory_skills']]
    return output


def collect(repo, home):
    manifest = load_manifest(repo)
    output = {'scope': 'On-disk configuration; running sessions and account-managed resources may differ.',
              'clients': {}, 'projects': {}, 'remaining_global_project_mcp': [], 'rea_registrations': []}
    output['managed_plugins'] = clients.managed_plugins(home)
    other_configs, rule_files = clients.other_project_configs(home)
    output['other_project_mcp'] = []
    output['project_rule_file_inventory'] = rule_files
    owned_roots = [clients.local_path(project['path'], home).resolve() for project in manifest['projects']]
    for spec in other_configs:
        path = spec['file']
        if any(path.is_relative_to(root) for root in owned_roots):
            continue
        document = clients.read_native(path, spec['format'])
        for name, value in clients.server_table(document, spec['servers_path']).items():
            output['other_project_mcp'].append({'client': spec['client'], 'file': str(path), 'server': safe_mcp(name, value)})
    for client, config in clients.CLIENTS.items():
        spec = clients.PROJECT_CLIENTS[client]
        path = home / spec['global']
        doc = clients.read_native(path, spec['format'])
        table = clients.server_table(doc, spec['servers_path'])
        servers = [safe_mcp(name, value) for name, value in table.items()]
        for name, value in table.items():
            if clients.owns_mcp(name, value, manifest, home):
                output['remaining_global_project_mcp'].append({'client': client, 'file': str(path), 'name': name})
        rule = home / config['rule']
        output['clients'][client] = {
            'label': config['label'],
            'global_rule': {'file': str(rule), 'exists': rule.is_file(),
                            'matches_source': rule.is_file() and rule.read_bytes() == clients.rule_content(client, repo)},
            'global_custom_skills': skill_catalog(home / config['skills'], config['keep']),
            'native_skill_files': [item for relative in clients.NATIVE_SKILL_ROOTS[client] for item in skill_catalog(home / relative)],
            'global_mcp': servers,
        }
        for project in manifest['projects']:
            root = clients.local_path(project['path'], home)
            project_path = root / spec['mcp']
            project_doc = clients.read_native(project_path, spec['format'])
            project_servers = clients.server_table(project_doc, spec['servers_path'])
            output['clients'][client].setdefault('projects', {})[project['id']] = {
                'mcp_file': str(project_path), 'mcp': [safe_mcp(name, value) for name, value in project_servers.items()],
                'skills': skill_catalog(root / spec['skills']) if project.get('skills_source') else [],
                'rule_file': str(root / 'AGENTS.md'), 'rule_exists': (root / 'AGENTS.md').is_file(),
            }
        if spec.get('stored_projects'):
            local = []
            for root, values in doc.get('projects', {}).items():
                for name, value in values.get('mcpServers', {}).items():
                    local.append({'project': root, 'server': safe_mcp(name, value)})
            output['clients'][client]['legacy_local_mcp'] = local
    for project in manifest['projects']:
        root = clients.local_path(project['path'], home)
        output['projects'][project['id']] = {'root': str(root), 'expected_mcp': project['servers'],
                                            'rule_exists': (root / 'AGENTS.md').is_file(),
                                            'canonical_skills': skill_catalog(root / project['skills_source']) if project.get('skills_source') else []}
    for spec in clients.EXTRA_GLOBAL_MCP:
        path = home / spec['path']
        doc = clients.read_native(path, spec['format'])
        for name, value in clients.server_table(doc, spec['servers_path']).items():
            if clients.owns_mcp(name, value, manifest, home):
                output['remaining_global_project_mcp'].append({'file': str(path), 'name': name})
    output['rea_registrations'] = [item for item in output['remaining_global_project_mcp'] if item['name'] == 'rea']
    output['extra_skills'] = extra_skills(repo, home, manifest, output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', type=Path, default=Path.home())
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    result = collect(REPO, args.home.expanduser().resolve())
    data = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(data)
        print(args.out.resolve())
    else:
        print(data)


if __name__ == '__main__':
    main()
