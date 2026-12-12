from contextlib import redirect_stdout
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(os.environ.get('AGENT_SKILLS_TEST_ROOT', Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
import clients
import sync


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.repo, self.home = base / 'repo', base / 'home'
        self.home.mkdir()
        shutil.copytree(ROOT / 'common', self.repo / 'common')
        shutil.copytree(ROOT / 'reviewed', self.repo / 'reviewed')
        shutil.copy2(ROOT / 'CLIENTS.md', self.repo / 'CLIENTS.md')
        self.all_clients = list(clients.CLIENTS)

    def run_sync(self, apply=False, check=False):
        with redirect_stdout(io.StringIO()):
            return sync.sync(self.repo, self.home, self.all_clients, apply, check)

    def test_preview_is_readonly(self):
        self.run_sync()
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertFalse((self.repo / '.local').exists())

    def test_install_and_source_update(self):
        self.assertEqual(self.run_sync(check=True), 1)
        self.run_sync(apply=True)
        self.assertEqual(self.run_sync(check=True), 0)
        self.assertFalse((self.repo / '.local').exists())
        for client, config in clients.CLIENTS.items():
            rule = self.home / config['rule']
            self.assertIn('新写或修改的断言', rule.read_text())
            self.assertEqual(rule.read_bytes(), (self.repo / 'reviewed' / client / 'rules.md').read_bytes())
            self.assertIn('先读取 `~/Downloads/agent-skills/AGENTS.md`', rule.read_text())
            self.assertNotIn('@@', rule.read_text())
            self.assertNotIn('## 客户端适配', rule.read_text())
            self.assertNotIn('## 统一维护', rule.read_text())
            self.assertNotIn('projects.json', rule.read_text())
            self.assertEqual((self.home / config['refs']).resolve(), self.repo / 'common/refs')
            self.assertEqual(sorted(p.name for p in (self.home / config['skills']).iterdir()),
                             sorted(p.name for p in (self.repo / 'common/skills').iterdir()))
        skill = self.home / clients.CLIENTS['cursor']['skills'] / 'map-system/SKILL.md'
        skill.write_text('SHARED_EDIT')
        self.assertEqual((self.repo / 'common/skills/map-system/SKILL.md').read_text(), 'SHARED_EDIT')
        source = self.repo / 'common/RULES.md'
        source.write_text(source.read_text() + '\nNEW_SHARED_RULE\n')
        with self.assertRaisesRegex(ValueError, '客户端适配尚未审阅'):
            self.run_sync(apply=True)
        for client in clients.CLIENTS:
            reviewed = self.repo / 'reviewed' / client / 'rules.md'
            reviewed.write_text(reviewed.read_text() + '\nNEW_SHARED_RULE\n')
        clients.record_rule_review(self.repo, 'fixture agent reviewed all client outputs')
        self.run_sync(apply=True)
        self.assertIn('NEW_SHARED_RULE', (self.home / clients.CLIENTS['zcode']['rule']).read_text())

    def test_changed_output_requires_new_review_record(self):
        path = self.repo / 'reviewed/codex/rules.md'
        path.write_text(path.read_text() + '\nUNREVIEWED_EDIT\n')
        with self.assertRaisesRegex(ValueError, '成品在记录之后被修改'):
            self.run_sync(apply=True)
        self.assertFalse((self.home / '.codex/AGENTS.md').exists())

    def test_changed_installation_registry_requires_review(self):
        with patch.dict(clients.CLIENTS['codex'], {'refs': '.codex/new-refs'}):
            with self.assertRaisesRegex(ValueError, '客户端适配尚未审阅'):
                self.run_sync(apply=True)

    def test_retire_old_globals_preserve_builtins_without_backup(self):
        config = clients.CLIENTS['cursor']
        root = self.home / config['skills']
        (root / 'old-custom').mkdir(parents=True)
        (root / 'old-custom/SKILL.md').write_text('UNCOMMITTED_OLD_SKILL')
        old_rule = self.home / config['rule']
        old_rule.parent.mkdir(parents=True)
        old_rule.write_text('OLD_USER_RULE')
        native = self.home / '.cursor/skills-cursor/native/SKILL.md'
        native.parent.mkdir(parents=True)
        native.write_text('NATIVE_UNCHANGED')
        mcp = self.home / '.cursor/mcp.json'
        mcp.write_text('MCP_UNCHANGED')
        self.run_sync(apply=True)
        self.assertFalse((root / 'old-custom').exists())
        self.assertEqual(native.read_text(), 'NATIVE_UNCHANGED')
        self.assertEqual(mcp.read_text(), 'MCP_UNCHANGED')
        self.assertFalse((self.repo / '.local').exists())

    def test_install_failure_stops_without_reverting_completed_changes(self):
        target = self.home / clients.CLIENTS['claude']['rule']
        target.parent.mkdir(parents=True)
        target.write_text('BEFORE_FAILURE')
        real_write = sync.write
        count = 0

        def fail_second(change):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError('INJECTED_FAILURE')
            real_write(change)

        with patch.object(sync, 'write', fail_second):
            with self.assertRaisesRegex(OSError, 'INJECTED_FAILURE'):
                self.run_sync(apply=True)
        self.assertEqual(count, 2)
        self.assertEqual(target.read_bytes(), (self.repo / 'reviewed/claude/rules.md').read_bytes())
        self.assertFalse((self.home / clients.CLIENTS['claude']['refs']).exists())
        self.assertFalse((self.repo / '.local').exists())

    def test_new_third_party_plugin_stops_before_install(self):
        settings = self.home / '.claude/settings.json'
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({'enabledPlugins': {'new-plugin': True}}))
        with self.assertRaisesRegex(ValueError, 'new-plugin'):
            self.run_sync(apply=True)
        self.assertFalse((self.repo / '.local').exists())


class HistoryTest(unittest.TestCase):
    def test_retention_default_and_override(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            self.assertEqual(clients.retention_days(str(path))[0], 30)
            path.write_text('{"cleanupPeriodDays": 7}')
            self.assertEqual(clients.retention_days(str(path))[0], 7)

    def test_real_cli_parser_filters_injections_and_records_decisions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'projects/project'
            project.mkdir(parents=True)
            event = {'type': 'user', 'timestamp': '2026-11-16T06:00:00Z',
                     'cwd': '/fixture', 'sessionId': 'session-id', 'message': {'content': 'USER_EVIDENCE'}}
            decision = dict(event, toolUseResult={'answers': {'OPTION': 'DECISION_EVIDENCE'}})
            injected = dict(event, message={'content': '<system-reminder>NOT_USER_EVIDENCE'})
            (project / 'session.jsonl').write_text('\n'.join(json.dumps(e) for e in [event, decision, injected]))
            command = [sys.executable, '-B', str(ROOT / 'clients.py'), 'extract-sessions', '--client', 'claude',
                       '--since', '2026-11-16', '--until', '2026-11-16', '--projects-dir', str(root / 'projects'),
                       '--settings-file', str(root / 'missing.json')]
            result = subprocess.run(command, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('USER_EVIDENCE', result.stdout)
            self.assertIn('DECISION_EVIDENCE', result.stdout)
            self.assertNotIn('NOT_USER_EVIDENCE', result.stdout)
            result = subprocess.run(command + ['--unknown-option'], capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
