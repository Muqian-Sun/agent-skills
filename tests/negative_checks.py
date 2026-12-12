"""Run tests against isolated, AST-mutated copies of the production code."""
import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MUTATIONS = [
    ('missing-rule-body', 'clients.py', 'rule_content', "return b''", 'replace'),
    ('metadata-appended-to-global-rules', 'clients.py', 'rule_content',
     "data += '\\n## 客户端适配\\nprojects.json'.encode()", 'before-return'),
    ('stale-review-accepted', 'clients.py', 'rule_content',
     "return (repo / 'reviewed' / client / 'rules.md').read_bytes()", 'replace'),
    ('empty-plan', 'scripts/sync.py', 'make_plan', 'return []', 'replace'),
    ('install-noop', 'scripts/sync.py', 'write', 'return None', 'replace'),
    ('preview-writes', 'scripts/sync.py', 'sync', 'apply = True', 'prepend'),
    ('unwanted-global-backup', 'scripts/sync.py', 'sync',
     "if apply and not check:\n    (repo / '.local/backups').mkdir(parents=True, exist_ok=True)", 'prepend'),
    ('ignore-new-plugin', 'clients.py', 'third_party_status', "return 'IGNORED_PLUGIN'", 'replace'),
    ('drop-user-evidence', 'clients.py', 'user_text', 'return None', 'replace'),
    ('wrong-retention', 'clients.py', 'retention_days', "return (999, 'WRONG_RETENTION')", 'replace'),
    ('delete-native-skill', 'scripts/sync.py', 'make_plan',
     "changes.append(Change(home / '.cursor/skills-cursor/native/SKILL.md', 'absent', None))", 'before-return'),
    ('delete-mcp', 'scripts/sync.py', 'make_plan',
     "changes.append(Change(home / '.cursor/mcp.json', 'absent', None))", 'before-return'),
]
PROJECT_MUTATIONS = [
    ('project-empty-plan', 'scripts/sync_projects.py', 'make_plan', 'return []', 'replace'),
    ('project-preview-writes', 'scripts/sync_projects.py', 'synchronize', 'apply = True', 'prepend'),
    ('project-mcp-not-written', 'clients.py', 'project_native_content', "return b'{}'", 'replace'),
    ('global-mcp-leak', 'clients.py', 'clean_global_content', 'return None', 'replace'),
    ('automatic-project-skill-fallback', 'scripts/sync_projects.py', 'canonical_skills',
     "if project.get('skills_source') and not (root / project['skills_source']).is_dir():\n    project = dict(project, skills_source=project['skills_seed'])", 'prepend'),
    ('missing-shared-skills', 'scripts/sync_projects.py', 'canonical_skills', 'return {}', 'replace'),
    ('duplicate-owner-accepted', 'scripts/sync_projects.py', 'load_manifest',
     "return json.loads((repo / 'projects.json').read_text())", 'replace'),
    ('unshared-duplicate-accepted', 'scripts/sync_projects.py', 'load_manifest',
     "manifest = json.loads((repo / 'projects.json').read_text(), object_pairs_hook=clients.unique_json_pairs)\nfor server in manifest['servers'].values():\n    if not isinstance(server.get('shared', False), bool):\n        raise ValueError('MCP shared 标记必须是布尔值')\nfor project in manifest['projects']:\n    if len(project['servers']) != len(set(project['servers'])):\n        raise ValueError('同一项目重复绑定')\nbindings = [name for project in manifest['projects'] for name in project['servers']]\nif set(bindings) != set(manifest['servers']):\n    raise ValueError('托管 MCP 定义与项目绑定不一致')\nreturn manifest", 'replace'),
    ('same-project-duplicate-accepted', 'scripts/sync_projects.py', 'load_manifest',
     "manifest = json.loads((repo / 'projects.json').read_text(), object_pairs_hook=clients.unique_json_pairs)\nfor server in manifest['servers'].values():\n    if not isinstance(server.get('shared', False), bool):\n        raise ValueError('MCP shared 标记必须是布尔值')\nfor name, count in Counter(name for project in manifest['projects'] for name in project['servers']).items():\n    if count > 1 and not manifest['servers'][name].get('shared', False):\n        raise ValueError('未声明 shared 的托管 MCP 只能绑定一个项目')\nreturn manifest", 'replace'),
    ('approval-fields-lost', 'clients.py', 'project_server', 'return dict(core)', 'replace'),
    ('wrong-project-owner', 'clients.py', 'project_native_content',
     "project = dict(project, servers=[next(iter(manifest['servers']))])", 'prepend'),
    ('duplicate-json-accepted', 'clients.py', 'unique_json_pairs', 'return dict(pairs)', 'replace'),
    ('unwanted-project-backup', 'scripts/sync_projects.py', 'synchronize',
     "if apply and not check:\n    (repo / '.local/backups').mkdir(parents=True, exist_ok=True)", 'prepend'),
    ('missing-project-trust', 'clients.py', 'clean_global_content',
     'spec = dict(spec, trust_projects=False)', 'prepend'),
    ('unapproved-project-trusted', 'clients.py', 'clean_global_content',
     "manifest = dict(manifest, projects=[dict(project, codex_trust=True) for project in manifest['projects']])", 'prepend'),
    ('removed-goland-retained', 'clients.py', 'removed_mcp',
     "if name.casefold() == 'goland':\n    return False", 'prepend'),
    ('removed-project-mcp-retained', 'clients.py', 'clean_removed_project_content', 'return None', 'replace'),
    ('generic-uv-run-misclassified', 'clients.py', 'owns_mcp',
     "if config.get('args', [])[:1] == ['run']:\n    return True", 'prepend'),
]
AUDIT_MUTATIONS = [
    ('audit-leaks-secrets', 'scripts/audit_clients.py', 'safe_mcp', 'return config', 'replace'),
    ('audit-skips-invalid-skill', 'scripts/audit_clients.py', 'skill_catalog', 'return []', 'replace'),
    ('audit-counts-trash', 'scripts/audit_clients.py', 'skill_catalog',
     "output += [{'name': 'archived'}] if (root / '.trash').exists() else []", 'before-return'),
    ('audit-drops-extra-project-skills', 'scripts/audit_clients.py', 'extra_skills',
     "return {'project_by_client': {key: [] for key in clients.CLIENTS}, 'editor_project_bundles': []}", 'replace'),
    ('audit-double-counts-symlinks', 'scripts/audit_clients.py', 'extra_skills',
     "output['project_by_client']['cursor'] += output['project_by_client']['cursor'][:1]", 'before-return'),
    ('cursor-closed-imports-ignored', 'clients.py', 'cursor_third_party_enabled', 'value = True', 'before-return'),
    ('cursor-missing-store-assumed-enabled', 'clients.py', 'cursor_third_party_enabled',
     "if not (home / 'Library/Application Support/Cursor/User/globalStorage/state.vscdb').exists():\n    return True", 'prepend'),
]


def main():
    results = []
    with tempfile.TemporaryDirectory(prefix='agent-skills-negative-') as temporary:
        cases = [(case, 'test_sync.py', 9) for case in MUTATIONS]
        cases += [(case, 'test_projects.py', 13) for case in PROJECT_MUTATIONS]
        cases += [(case, 'test_audit.py', 5) for case in AUDIT_MUTATIONS]
        for (name, relative, symbol, code, mode), pattern, count in cases:
            root = Path(temporary) / name
            root.mkdir()
            shutil.copytree(ROOT / 'common', root / 'common')
            shutil.copytree(ROOT / 'scripts', root / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
            shutil.copy2(ROOT / 'clients.py', root / 'clients.py')
            shutil.copy2(ROOT / 'projects.json', root / 'projects.json')
            shutil.copy2(ROOT / 'CLIENTS.md', root / 'CLIENTS.md')
            shutil.copytree(ROOT / 'reviewed', root / 'reviewed')
            path = root / relative
            module = ast.parse(path.read_text())
            candidates = [node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == symbol]
            if len(candidates) != 1:
                raise RuntimeError(f'注入目标不唯一：{relative}:{symbol}')
            function = candidates[0]
            injected = ast.parse(code).body
            if mode == 'replace':
                function.body = injected
            elif mode == 'prepend':
                function.body = injected + function.body
            else:
                if not isinstance(function.body[-1], ast.Return):
                    raise RuntimeError(f'没有预期的末尾 return：{symbol}')
                function.body[-1:-1] = injected
            expected = ast.dump(function, include_attributes=False)
            ast.fix_missing_locations(module)
            path.write_text(ast.unparse(module) + '\n')
            reread = ast.parse(path.read_text())
            actual = next(node for node in reread.body if isinstance(node, ast.FunctionDef) and node.name == symbol)
            if ast.dump(actual, include_attributes=False) != expected:
                raise RuntimeError(f'故障注入未生效：{name}')
            environment = dict(os.environ, AGENT_SKILLS_TEST_ROOT=str(root), PYTHONDONTWRITEBYTECODE='1')
            result = subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover', '-s', str(ROOT / 'tests'), '-p', pattern, '-v'],
                                    capture_output=True, text=True, env=environment, timeout=30)
            if result.returncode == 0 or f'Ran {count} tests' not in result.stderr:
                print(result.stdout + result.stderr)
                raise RuntimeError(f'故障未被测试抓住，或测试未完整执行：{name}')
            print(f'{name}: 注入已核对，测试变红')
            results.append(name)
    print(json.dumps({'detected': len(results), 'mutations': results}, ensure_ascii=False))


if __name__ == '__main__':
    main()
