import importlib
import json
import os
import sqlite3
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get('AGENT_SKILLS_TEST_ROOT', Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
import audit_clients as audit


class AuditTest(unittest.TestCase):
    def test_secrets_are_redacted(self):
        value = audit.safe_mcp('fixture', {'type': 'http', 'url': 'https://USER:SECRET_PASSWORD@example.test/mcp?token=SECRET_QUERY',
                                          'args': ['SECRET_ARGUMENT'], 'env': {'TOKEN': 'SECRET_ENV'},
                                          'headers': {'Authorization': 'SECRET_HEADER'}})
        text = json.dumps(value)
        for secret in ['SECRET_PASSWORD', 'SECRET_QUERY', 'SECRET_ARGUMENT', 'SECRET_ENV', 'SECRET_HEADER']:
            self.assertNotIn(secret, text)
        self.assertEqual(value['remote_host'], 'example.test')
        self.assertEqual(value['environment_keys'], ['TOKEN'])

    def test_invalid_skill_metadata_is_not_silently_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'fixture'
            folder.mkdir()
            (folder / 'SKILL.md').write_text('---\nname: fixture\n---\nMissing description\n')
            with self.assertRaisesRegex(ValueError, 'name/description'):
                audit.skill_catalog(root)

    def test_trash_is_not_a_current_skill(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative, name in [('active', 'active'), ('.trash/old/archived', 'archived')]:
                path = root / relative / 'SKILL.md'
                path.parent.mkdir(parents=True)
                path.write_text(f'---\nname: {name}\ndescription: fixture\n---\n')
            self.assertEqual([item['name'] for item in audit.skill_catalog(root)], ['active'])

    def test_nested_skill_symlink_is_discovered(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / 'source'
            source.mkdir()
            (source / 'SKILL.md').write_text('---\nname: linked\ndescription: fixture\n---\n')
            root = base / 'skills'
            (root / 'category').mkdir(parents=True)
            (root / 'category/linked').symlink_to(source, target_is_directory=True)
            self.assertEqual([item['name'] for item in audit.skill_catalog(root)], ['linked'])

    def test_extra_project_skills_and_compatibility_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            home, repo = base / 'home', base / 'repo'
            repo.mkdir(); home.mkdir()
            for family, name in [('.claude', 'claude-extra'), ('.agents', 'shared-extra'), ('.agent', 'editor-bundle')]:
                path = home / 'Downloads/project' / family / 'skills' / name / 'SKILL.md'
                path.parent.mkdir(parents=True)
                path.write_text(f'---\nname: {name}\ndescription: fixture\n---\n')
            config = home / '.grok/config.toml'
            config.parent.mkdir()
            config.write_text('[compat.claude]\nskills = false\n')
            database = home / 'Library/Application Support/Cursor/User/globalStorage/state.vscdb'
            self.assertIsNone(audit.clients.cursor_third_party_enabled(home))
            database.parent.mkdir(parents=True)
            connection = sqlite3.connect(database)
            connection.execute('CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)')
            connection.execute('INSERT INTO ItemTable VALUES (?,?)', ('cursor/thirdPartyExtensibilityEnabled', 'true'))
            connection.commit()
            alias = home / 'Downloads/project/.cursor/skills/shared-extra'
            alias.parent.mkdir(parents=True)
            alias.symlink_to(home / 'Downloads/project/.agents/skills/shared-extra', target_is_directory=True)
            state = {'clients': {name: {'global_custom_skills': []} for name in audit.clients.CLIENTS}}
            result = audit.extra_skills(repo, home, {'projects': []}, state)
            expected = {'claude': {'claude-extra'}, 'codex': {'shared-extra'},
                        'cursor': {'claude-extra', 'shared-extra'}, 'grok': {'shared-extra'},
                        'zcode': {'shared-extra'}, 'antigravity': {'shared-extra'}}
            for client, names in expected.items():
                self.assertEqual({item['name'] for item in result['project_by_client'][client]}, names)
            self.assertEqual(len(result['project_by_client']['cursor']), 2)
            self.assertEqual([item['name'] for item in result['editor_project_bundles']], ['editor-bundle'])
            connection.execute('UPDATE ItemTable SET value=?', ('false',))
            connection.commit()
            disabled = audit.extra_skills(repo, home, {'projects': []}, state)
            self.assertEqual({item['name'] for item in disabled['project_by_client']['cursor']}, {'shared-extra'})
            self.assertEqual([item['name'] for item in disabled['compatibility_candidates']['cursor']], ['claude-extra'])
            connection.close()


if __name__ == '__main__':
    unittest.main()
