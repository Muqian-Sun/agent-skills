from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(os.environ.get('AGENT_SKILLS_TEST_ROOT', Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
import clients
import sync_projects as projects

OLD_EDITOR = '1. 只使用本项目 `.mcp.json` 注册的 `xiangsu-mcp-plus`，它包含官方和扩展工具。工具未加载时通过工具发现查找；仍不可用则说明需在 `/mcp` 检查、批准或重连，不改用旧服务或临时脚本。'
SKILLS = ['xiangsu-abstract', 'xiangsu-beauty', 'xiangsu-effect-editor', 'xiangsu-game', 'xiangsu-quiz']


class ProjectTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.repo, self.home = base / 'repo', base / 'home'
        self.repo.mkdir(); self.home.mkdir()
        shutil.copy2(ROOT / 'clients.py', self.repo / 'clients.py')
        shutil.copy2(ROOT / 'projects.json', self.repo / 'projects.json')
        self.manifest = json.loads((self.repo / 'projects.json').read_text())
        for server in self.manifest['servers'].values():
            for value in [server['command'], *server.get('required_files', [])]:
                p = self.home / value[2:]
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('FIXTURE_EXECUTABLE')
        self.douyin = self.home / 'Downloads/douyin-texiao'
        self.douyin.mkdir(parents=True)
        (self.douyin / 'AGENTS.md').write_text('BUSINESS_RULE_UNCHANGED\n项目公共技能源为 .agent-config/skills，入口见 .agent-config/clients.md。\n')
        for name in SKILLS:
            p = self.douyin / '.claude/skills' / name / 'SKILL.md'
            p.parent.mkdir(parents=True)
            body = OLD_EDITOR if name == 'xiangsu-effect-editor' else 'CLAUDE_SOURCE'
            if name == 'xiangsu-beauty':
                body += '\n每个方向再用 WebSearch 搜参考妆容。'
            p.write_text(f'---\nname: {name}\ndescription: fixture\n---\n' + body)
        resource = self.douyin / '.claude/skills/xiangsu-beauty/reference.md'
        resource.write_text('RESOURCE_UNCHANGED')
        for name in SKILLS:
            path = self.douyin / '.agent-config/skills' / name / 'SKILL.md'
            path.parent.mkdir(parents=True)
            body = '人工审阅的项目工作流程；工具入口见 .agent-config/clients.md。'
            path.write_text(f'---\nname: {name}\ndescription: fixture reviewed\n---\n' + body)
        (self.douyin / '.agent-config/skills/xiangsu-beauty/reference.md').write_text('RESOURCE_UNCHANGED')
        p = self.douyin / '.agents/skills/xiangsu-effect-editor/SKILL.md'
        p.parent.mkdir(parents=True); p.write_text('OLD_CODEX_COPY')
        p = self.douyin / '.codex/config.toml'
        p.parent.mkdir(parents=True)
        p.write_text('web_search = "live"\n[mcp_servers.xiangsu-mcp-plus]\ncommand = "old-node"\nargs = ["old-path"]\n[mcp_servers.xiangsu-mcp-plus.tools.brief_today]\napproval_mode = "approve"\n')
        self.cursor = self.home / '.cursor/mcp.json'
        self.cursor.parent.mkdir(parents=True)
        self.cursor.write_text(json.dumps({'mcpServers': {'rea': {'command': 'npx', 'args': ['rea-agents@6.7.0']},
            'shipinhao': {'command': 'node', 'args': ['old']}, 'biyang-mcp': {'command': 'node'},
            'xiangsu-mcp-plus': {'command': 'node'}, 'unrelated': {'command': 'keep-native'},
            'uv-other': {'command': 'uv', 'args': ['run', 'other-mcp']}}}))
        p = self.home / '.codex/config.toml'
        p.parent.mkdir(parents=True)
        p.write_text('# preserve native comment\nmodel = "native-model"\n[mcp_servers.node_repl]\ncommand = "native"\n[mcp_servers.rea]\ncommand = "npx"\nargs = ["rea-agents"]\n')
        p.write_text(p.read_text() + '\n[projects.' + json.dumps(str(self.douyin)) + ']\ntrust_level = "trusted"\n')
        p = self.home / '.claude.json'
        p.write_text(json.dumps({'userID': 'PRIVATE_UNCHANGED', 'mcpServers': {'goland': {'type': 'http', 'url': 'http://localhost'}},
                                'projects': {'/elsewhere': {'mcpServers': {'custom-rea': {'command': 'npx', 'args': ['rea-agents']}}}}}))

    def run_sync(self, apply=False, check=False):
        with redirect_stdout(io.StringIO()):
            return projects.synchronize(self.repo, self.home, apply, check)

    def test_preview_is_readonly(self):
        before = self.cursor.read_bytes()
        self.run_sync()
        self.assertEqual(self.cursor.read_bytes(), before)
        self.assertFalse((self.douyin / '.cursor/skills').exists())
        self.assertFalse((self.repo / '.local').exists())

    def test_project_native_bindings_and_global_cleanup(self):
        self.run_sync(apply=True)
        expected = {'douyin-texiao': 'xiangsu-mcp-plus', 'course': 'xiangsu-mcp-plus',
                    'shipinhao-texiao': 'shipinhao-mcp', 'kuaishou-texiao': 'biyang-mcp', 'citymcp': 'citymcp'}
        for directory, name in expected.items():
            root = self.home / 'Downloads' / directory
            for relative, field in [('.mcp.json', 'mcpServers'), ('.cursor/mcp.json', 'mcpServers'),
                                    ('.agents/mcp_config.json', 'mcpServers'),
                                    ('.codex/config.toml', 'mcp_servers'), ('.grok/config.toml', 'mcp_servers'),
                                    ('.zcode/config.json', None)]:
                path = root / relative
                data = tomllib.loads(path.read_text()) if path.suffix == '.toml' else json.loads(path.read_text())
                servers = data[field] if field else data['mcp']['servers']
                self.assertEqual(set(servers), {name})
                self.assertIsInstance(servers[name]['command'], str)
                self.assertIsInstance(servers[name]['args'], list)
            self.assertEqual((root / 'CLAUDE.md').read_text(), '@AGENTS.md\n')
            self.assertIn('.agent-config/clients.md', (root / 'AGENTS.md').read_text())
        self.assertFalse((self.home / 'Downloads/course/.agents/skills').exists())
        self.assertIn('仅在清单指定的项目工作区生效', (self.home / 'Downloads/course/.agent-config/clients.md').read_text())
        self.assertEqual(set(json.loads(self.cursor.read_text())['mcpServers']), {'unrelated', 'uv-other'})
        native = tomllib.loads((self.home / '.codex/config.toml').read_text())
        self.assertEqual(set(native['mcp_servers']), {'node_repl'})
        self.assertEqual(native['model'], 'native-model')
        for directory in ['douyin-texiao', 'shipinhao-texiao', 'kuaishou-texiao']:
            self.assertEqual(native['projects'][str(self.home / 'Downloads' / directory)]['trust_level'], 'trusted')
        self.assertNotIn(str(self.home / 'Downloads/course'), native['projects'])
        self.assertIn('# preserve native comment', (self.home / '.codex/config.toml').read_text())
        private = json.loads((self.home / '.claude.json').read_text())
        self.assertEqual(private['userID'], 'PRIVATE_UNCHANGED')
        self.assertEqual(private['projects']['/elsewhere']['mcpServers'], {})
        self.assertEqual(set(private['mcpServers']), set())

    def test_removed_mcp_is_deleted_from_other_projects_only(self):
        path = self.home / 'Downloads/legacy-project/.mcp.json'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'metadata': 'PRESERVE', 'mcpServers': {
            'cloudbase': {'command': 'npx', 'args': ['@cloudbase/cloudbase-mcp@latest']},
            'goland': {'type': 'http', 'url': 'http://localhost'},
            'keep': {'command': 'keep-server'}}}))
        self.run_sync(apply=True)
        result = json.loads(path.read_text())
        self.assertEqual(set(result['mcpServers']), {'keep'})
        self.assertEqual(result['metadata'], 'PRESERVE')

    def test_shared_skills_preserve_resources_and_existing_approval(self):
        self.run_sync(apply=True)
        for relative in ['.claude/skills', '.agents/skills', '.cursor/skills', '.grok/skills', '.zcode/skills']:
            root = self.douyin / relative
            self.assertEqual(sorted(p.name for p in root.iterdir()), SKILLS)
            for name in SKILLS:
                self.assertTrue((root / name).is_symlink())
                self.assertEqual((root / name).resolve(), self.douyin / '.agent-config/skills' / name)
        source = self.douyin / '.agent-config/skills'
        self.assertEqual((source / 'xiangsu-beauty/reference.md').read_text(), 'RESOURCE_UNCHANGED')
        self.assertNotIn('WebSearch', (source / 'xiangsu-beauty/SKILL.md').read_text())
        editor = (source / 'xiangsu-effect-editor/SKILL.md').read_text()
        self.assertNotIn(OLD_EDITOR, editor)
        self.assertNotIn('OLD_CODEX_COPY', editor)
        self.assertIn('.agent-config/clients.md', editor)
        self.assertIn('BUSINESS_RULE_UNCHANGED', (self.douyin / 'AGENTS.md').read_text())
        self.assertNotIn('三份独立维护', (self.douyin / 'AGENTS.md').read_text())
        config = tomllib.loads((self.douyin / '.codex/config.toml').read_text())
        self.assertEqual(config['mcp_servers']['xiangsu-mcp-plus']['tools']['brief_today']['approval_mode'], 'approve')
        self.assertEqual(config['web_search'], 'live')

    def test_idempotent_after_install(self):
        self.assertEqual(self.run_sync(check=True), 1)
        self.run_sync(apply=True)
        self.assertEqual(self.run_sync(check=True), 0)
        self.assertFalse((self.repo / '.local').exists())
        self.run_sync(apply=True)
        self.assertEqual(self.run_sync(check=True), 0)
        self.assertFalse((self.repo / '.local').exists())

    def test_duplicate_binding_fails_before_changes(self):
        target = next(project for project in self.manifest['projects'] if project['id'] == 'shipinhao-texiao')
        target['servers'].append('biyang-mcp')
        (self.repo / 'projects.json').write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(ValueError, '只能绑定一个项目'):
            self.run_sync(apply=True)
        self.assertFalse((self.repo / '.local').exists())

    def test_shared_server_rejects_same_project_duplicate_and_invalid_flag(self):
        same = json.loads(json.dumps(self.manifest))
        course = next(project for project in same['projects'] if project['id'] == 'course')
        course['servers'].append('xiangsu-mcp-plus')
        (self.repo / 'projects.json').write_text(json.dumps(same))
        with self.assertRaisesRegex(ValueError, '同一项目重复绑定'):
            self.run_sync(apply=True)

        bad_flag = json.loads(json.dumps(self.manifest))
        bad_flag['servers']['shipinhao-mcp']['shared'] = 'yes'
        (self.repo / 'projects.json').write_text(json.dumps(bad_flag))
        with self.assertRaisesRegex(ValueError, '布尔值'):
            self.run_sync(apply=True)

        orphan = json.loads(json.dumps(self.manifest))
        orphan['projects'] = [project for project in orphan['projects'] if project['id'] != 'citymcp']
        (self.repo / 'projects.json').write_text(json.dumps(orphan))
        with self.assertRaisesRegex(ValueError, '定义与项目绑定不一致'):
            self.run_sync(apply=True)

    def test_missing_entry_fails_before_changes(self):
        (self.home / self.manifest['servers']['biyang-mcp']['args'][0][2:]).unlink()
        with self.assertRaisesRegex(ValueError, '入口文件不存在'):
            self.run_sync(apply=True)
        self.assertFalse((self.repo / '.local').exists())

    def test_missing_project_skill_adaptation_stops_before_install(self):
        shutil.rmtree(self.douyin / '.agent-config/skills')
        with self.assertRaisesRegex(ValueError, '先人工适配'):
            self.run_sync(apply=True)
        self.assertIn(OLD_EDITOR, (self.douyin / '.claude/skills/xiangsu-effect-editor/SKILL.md').read_text())

    def test_bad_json_does_not_silently_skip(self):
        self.cursor.write_text('{"mcpServers": {}, "mcpServers": {}}')
        with self.assertRaisesRegex(ValueError, '重复字段'):
            self.run_sync(apply=True)
        self.assertFalse((self.repo / '.local').exists())

    def test_explicit_untrusted_project_is_not_overridden(self):
        path = self.home / '.codex/config.toml'
        root = str(self.home / 'Downloads/shipinhao-texiao')
        path.write_text(path.read_text() + '\n[projects.' + json.dumps(root) + ']\ntrust_level = "untrusted"\n')
        before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, '显式不信任'):
            self.run_sync(apply=True)
        self.assertEqual(path.read_bytes(), before)

    def test_unapproved_project_is_not_automatically_trusted(self):
        target = next(project for project in self.manifest['projects'] if project['id'] == 'shipinhao-texiao')
        target.pop('codex_trust')
        (self.repo / 'projects.json').write_text(json.dumps(self.manifest))
        self.run_sync(apply=True)
        document = tomllib.loads((self.home / '.codex/config.toml').read_text())
        self.assertNotIn(str(self.home / 'Downloads/shipinhao-texiao'), document['projects'])

    def test_late_failure_stops_without_reverting_completed_changes(self):
        before_cursor = self.cursor.read_bytes()
        real_write = projects.write
        injected = []

        def fail_at_global(change):
            if change.path == self.cursor:
                injected.append(str(change.path))
                raise OSError('LATE_INJECTED_FAILURE')
            real_write(change)

        with patch.object(projects, 'write', fail_at_global):
            with self.assertRaisesRegex(OSError, 'LATE_INJECTED_FAILURE'):
                self.run_sync(apply=True)
        self.assertEqual(injected, [str(self.cursor)])
        self.assertEqual(self.cursor.read_bytes(), before_cursor)
        self.assertEqual((self.douyin / 'AGENTS.md').read_text(), 'BUSINESS_RULE_UNCHANGED\n项目公共技能源为 .agent-config/skills，入口见 .agent-config/clients.md。\n')
        self.assertTrue((self.douyin / '.claude/skills/xiangsu-effect-editor').is_symlink())
        self.assertTrue((self.home / 'Downloads/shipinhao-texiao/.mcp.json').is_file())
        self.assertFalse((self.repo / '.local').exists())


if __name__ == '__main__':
    unittest.main()
