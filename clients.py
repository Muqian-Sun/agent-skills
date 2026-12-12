"""按日期范围，从 Claude Code 会话记录里抽出用户说过的话和选择题里的决策。

只读顶层 <projects-dir>/*/*.jsonl；子 agent 的记录在子目录里，不读。

fail-closed：
- 文件中间有解析不了的行、user 事件缺时间戳、遇到没见过的 content 形态，都记为错误，
  最后打到 stderr，退出码 2。能解析的部分照常输出，但不能当成全量。
- 只容忍每个文件的最后一行不完整：正在进行的会话会出现这种情况。
"""
import argparse
from pathlib import Path
import shlex
import glob
import json
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
HARNESS_PREFIXES = ('<task-notification>', '<command-name>', '<command-message>', '<command-args>', '<local-command-stdout>', '<local-command-stderr>', '<local-command-caveat>', '<system-reminder>')
KNOWN_BLOCKS = {'text', 'tool_result', 'image', 'document'}

def parse_claude_args(argv):
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--since', required=True, type=date.fromisoformat, help='起始日期（含），本地时区，YYYY-MM-DD')
    p.add_argument('--until', type=date.fromisoformat, default=date.today(), help='结束日期（含），默认今天')
    p.add_argument('--cwd', help='只看工作目录包含这个关键字的会话')
    p.add_argument('--projects-dir', default=os.path.expanduser('~/.claude/projects'))
    p.add_argument('--settings-file', default=os.path.expanduser('~/.claude/settings.json'), help='读取 cleanupPeriodDays，用于提示记录可能已被清理')
    p.add_argument('--max-chars', type=int, default=2000, help='单条用户输入的截断长度（默认 2000，拍的，只为防止粘贴的大段内容淹没输出）')
    return p.parse_args(argv)

def retention_days(settings_file):
    try:
        with open(settings_file, encoding='utf-8') as fh:
            v = json.load(fh).get('cleanupPeriodDays')
    except FileNotFoundError:
        return (30, '默认值')
    if isinstance(v, int) and v >= 1:
        return (v, settings_file)
    if v is None:
        return (30, '默认值')
    raise SystemExit(f'错误：{settings_file} 里的 cleanupPeriodDays 不是正整数：{v!r}')

def user_text(event):
    content = (event.get('message') or {}).get('content')
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        kinds = {b.get('type') for b in content if isinstance(b, dict)}
        unknown = kinds - KNOWN_BLOCKS
        if unknown:
            raise ValueError(f'没见过的 content 块类型 {sorted(unknown)}')
        parts = []
        for b in content:
            if b.get('type') == 'text':
                parts.append(b.get('text', ''))
            elif b.get('type') in ('image', 'document'):
                parts.append(f"[{b['type']}]")
        return '\n'.join(parts) if parts else None
    raise ValueError(f'没见过的 content 形态 {type(content).__name__}')

def extract_claude_sessions(argv):
    args = parse_claude_args(argv)
    if args.since > args.until:
        raise SystemExit('错误：--since 晚于 --until')
    keep, source = retention_days(args.settings_file)
    oldest_kept = date.today() - timedelta(days=keep)
    if args.since < oldest_kept:
        print(f'提示：会话记录保留 {keep} 天（{source}），{oldest_kept} 之前的记录可能已被清理。', file=sys.stderr)
    files = sorted(glob.glob(os.path.join(args.projects_dir, '*', '*.jsonl')))
    if not files:
        raise SystemExit(f'错误：{args.projects_dir} 下没有找到任何会话记录')
    sessions = defaultdict(list)
    errors = []
    for path in files:
        with open(path, encoding='utf-8') as fh:
            lines = fh.read().split('\n')
        while lines and (not lines[-1].strip()):
            lines.pop()
        for i, line in enumerate(lines):
            where = f'{path}:{i + 1}'
            try:
                e = json.loads(line)
            except json.JSONDecodeError as ex:
                if i == len(lines) - 1:
                    continue
                errors.append(f'{where} JSON 解析失败：{ex}')
                continue
            if e.get('type') != 'user' or e.get('isSidechain'):
                continue
            ts = e.get('timestamp')
            if not ts:
                errors.append(f'{where} user 事件缺 timestamp')
                continue
            t = datetime.fromisoformat(ts.replace('Z', '+00:00')).astimezone()
            if not args.since <= t.date() <= args.until:
                continue
            cwd = e.get('cwd') or '(未知目录)'
            if args.cwd and args.cwd not in cwd:
                continue
            key = (cwd, e.get('sessionId') or os.path.basename(path)[:-len('.jsonl')])
            result = e.get('toolUseResult')
            if isinstance(result, dict) and isinstance(result.get('answers'), dict):
                for q, a in result['answers'].items():
                    sessions[key].append((t, '决策', f'{q} → {a}'))
                continue
            if result is not None or e.get('isMeta'):
                continue
            try:
                text = user_text(e)
            except ValueError as ex:
                errors.append(f'{where} {ex}')
                continue
            if not text or not text.strip() or text.lstrip().startswith(HARNESS_PREFIXES):
                continue
            if len(text) > args.max_chars:
                text = text[:args.max_chars] + f'…[截断，原文 {len(text)} 字]'
            sessions[key].append((t, '用户', text))
    by_cwd = defaultdict(list)
    for (cwd, sid), items in sessions.items():
        items.sort(key=lambda x: x[0])
        by_cwd[cwd].append((sid, items))
    n_user = sum((1 for v in sessions.values() for x in v if x[1] == '用户'))
    n_dec = sum((1 for v in sessions.values() for x in v if x[1] == '决策'))
    print(f'# 会话素材 {args.since} ~ {args.until}')
    print(f'\n共 {len(by_cwd)} 个项目目录、{len(sessions)} 个会话、{n_user} 条用户输入、{n_dec} 条决策\n')
    for cwd in sorted(by_cwd, key=lambda c: min((s[1][0][0] for s in by_cwd[c]))):
        print(f'## {cwd}\n')
        for sid, items in sorted(by_cwd[cwd], key=lambda s: s[1][0][0]):
            print(f'### 会话 {sid[:8]} · {items[0][0]:%Y-%m-%d %H:%M} → {items[-1][0]:%Y-%m-%d %H:%M}\n')
            for t, kind, text in items:
                print(f'- {t:%m-%d %H:%M} {kind}：' + text.replace('\n', ' ⏎ '))
            print()
    if errors:
        print(f'\n错误：{len(errors)} 处记录解析不了，上面的结果不全：', file=sys.stderr)
        for err in errors:
            print('  ' + err, file=sys.stderr)
        sys.exit(2)


# All client-specific paths, syntax, model choices and log formats live here.
CLIENTS = {
    'claude': {
        'label': 'Claude Code', 'rule': '.claude/CLAUDE.md',
        'refs': '.claude/refs', 'skills': '.claude/skills', 'format': 'markdown',
        'keep': ['synced', 'douyin-interest-card-cli'],
        'project_rules': '项目规范文件为 CLAUDE.md / AGENTS.md，遵循项目自己的入口。',
        'hooks': '~/.claude/settings.json 中的 hooks 是配置入口；本次盘点未配置，按条件读取 refs 仍是软约束。',
        'history': '会话默认保留 30 天，可由 cleanupPeriodDays 覆盖。使用下面的原生格式解析器，不读取子 agent 目录。',
    },
    'codex': {
        'label': 'Codex', 'rule': '.codex/AGENTS.md',
        'refs': '.codex/refs', 'skills': '.agents/skills', 'format': 'markdown',
        'keep': ['douyin-interest-card-cli', 'douyin-open-cli'],
        'project_rules': '项目规范入口是 AGENTS.md。',
        'hooks': '本次不配置 hooks，不声称 refs 已有确定性自动加载。',
        'history': '本适配尚无 Codex 历史批量解析器；使用当前会话和可用的会话读取工具取证，不能把 Claude 日志解析器换目录后当作支持。',
    },
    'cursor': {
        'label': 'Cursor', 'rule': '.cursor/rules/agent-skills.mdc',
        'refs': '.cursor/refs', 'skills': '.cursor/skills', 'format': 'mdc',
        'keep': [],
        'project_rules': '项目规范使用项目已有的 AGENTS.md / .cursor/rules 等入口，本次不修改项目。',
        'hooks': '本次不配置 hooks，不声称 refs 已有确定性自动加载。',
        'history': '使用当前会话和客户端可用的历史读取方式；本适配尚无 Cursor 历史批量解析器。',
    },
    'grok': {
        'label': 'Grok Build', 'rule': '.grok/rules/agent-skills.md',
        'refs': '.grok/refs', 'skills': '.grok/skills', 'format': 'markdown',
        'keep': [],
        'project_rules': '遵循项目已有的 AGENTS.md 等规范入口，本次不修改项目。',
        'hooks': '本次不配置 hooks；原有 compat 开关保持原值，直接安装原生规则和 skills。',
        'history': '使用当前会话和客户端可用的历史读取方式；本适配尚无 Grok 历史批量解析器。',
    },
    'zcode': {
        'label': 'ZCode', 'rule': '.zcode/AGENTS.md',
        'refs': '.zcode/refs', 'skills': '.zcode/skills', 'format': 'markdown',
        'keep': [],
        'project_rules': '遵循项目已有的 AGENTS.md 等规范入口，本次不修改项目。',
        'hooks': '本次不配置 hooks，不声称 refs 已有确定性自动加载。',
        'history': '使用当前会话和客户端可用的历史读取方式；本适配尚无 ZCode 历史批量解析器。',
    },
    'antigravity': {
        'label': 'Antigravity', 'rule': '.gemini/AGENTS.md',
        'refs': '.gemini/refs', 'skills': '.gemini/config/skills', 'format': 'markdown',
        'keep': [],
        'project_rules': '项目规范入口是 AGENTS.md / GEMINI.md 或 .agents/rules；本次不修改项目。',
        'hooks': '本次不配置 hooks，不声称 refs 已有确定性自动加载。',
        'history': '使用当前会话和客户端可用的历史读取方式；本适配尚无 Antigravity 历史批量解析器。',
    },
}


def third_party_status(home):
    """Claude is the authority; cache presence alone never means enabled."""
    settings = home / '.claude/settings.json'
    enabled = json.loads(settings.read_text()).get('enabledPlugins', {}) if settings.exists() else {}
    active = [name for name, value in enabled.items() if value is True]
    if active:
        raise ValueError('发现启用的第三方插件，需先核对其 skills 再纳入公共清单：' + ', '.join(active))
    return f'权威源为 Claude Code；本次读取 {len(enabled)} 个插件开关，均未启用，不从插件缓存或回收站恢复第三方 skills。'


def adaptation(client, repo):
    text = (repo / 'CLIENTS.md').read_text()
    marker = f'<!-- client:{client} -->'
    if text.count(marker) != 1:
        raise ValueError(f'客户端适配指南章节缺失或重复：{client}')
    return text.split(marker, 1)[1].split('<!-- client:', 1)[0].strip() + '\n'




def review_inputs(repo):
    import hashlib
    data = {name: hashlib.sha256((repo / name).read_bytes()).hexdigest()
            for name in ['common/RULES.md', 'CLIENTS.md']}
    registry = {name: {key: value[key] for key in ['rule', 'refs', 'skills', 'format']}
                for name, value in CLIENTS.items()}
    data['installation_registry'] = hashlib.sha256(json.dumps(registry, sort_keys=True).encode()).hexdigest()
    return data


def record_rule_review(repo, reviewer):
    import hashlib
    from datetime import datetime, timezone
    if not reviewer.strip():
        raise ValueError('必须记录实际审阅者和依据')
    rules = {}
    for client in CLIENTS:
        path = repo / 'reviewed' / client / 'rules.md'
        if not path.is_file():
            raise ValueError(f'缺少已审阅的客户端规则：{path}')
        text = path.read_text()
        if '@@' in text or '先读取 `~/Downloads/agent-skills/AGENTS.md`' not in text:
            raise ValueError(f'规则仍有占位符或缺少维护入口：{path}')
        rules[client] = hashlib.sha256(path.read_bytes()).hexdigest()
    record = {'source_hashes': review_inputs(repo), 'rules': rules, 'reviewer': reviewer,
              'reviewed_at': datetime.now(timezone.utc).isoformat()}
    path = repo / 'reviewed/review.json'
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n')
    return record


def rule_content(client, repo):
    import hashlib
    path = repo / 'reviewed' / client / 'rules.md'
    record_path = repo / 'reviewed/review.json'
    if not path.is_file() or not record_path.is_file():
        raise ValueError('客户端适配尚未审阅；先按 CLIENTS.md 准备并审阅 reviewed/ 成品')
    record = json.loads(record_path.read_text())
    if record.get('source_hashes') != review_inputs(repo):
        raise ValueError('客户端适配尚未审阅：公共源或指南已变化，先完成语义适配和审阅')
    data = path.read_bytes()
    if record.get('rules', {}).get(client) != hashlib.sha256(data).hexdigest():
        raise ValueError(f'客户端适配尚未审阅：{client} 成品在记录之后被修改')
    return data


# Project formats and discovery roots are client differences, kept in this file.
PROJECT_CLIENTS = {
    'claude': {'skills': '.claude/skills', 'mcp': '.mcp.json', 'format': 'json',
               'servers_path': ['mcpServers'], 'global': '.claude.json',
               'stored_projects': True, 'rule_entry': 'CLAUDE.md'},
    'codex': {'skills': '.agents/skills', 'mcp': '.codex/config.toml', 'format': 'toml',
              'servers_path': ['mcp_servers'], 'global': '.codex/config.toml', 'trust_projects': True},
    'cursor': {'skills': '.cursor/skills', 'mcp': '.cursor/mcp.json', 'format': 'json',
               'servers_path': ['mcpServers'], 'global': '.cursor/mcp.json'},
    'grok': {'skills': '.grok/skills', 'mcp': '.grok/config.toml', 'format': 'toml',
             'servers_path': ['mcp_servers'], 'global': '.grok/config.toml'},
    'zcode': {'skills': '.zcode/skills', 'mcp': '.zcode/config.json', 'format': 'json',
              'servers_path': ['mcp', 'servers'], 'global': '.zcode/cli/config.json'},
    'antigravity': {'skills': '.agents/skills', 'mcp': '.agents/mcp_config.json', 'format': 'json',
                    'servers_path': ['mcpServers'], 'global': '.gemini/config/mcp_config.json'},
}
EXTRA_GLOBAL_MCP = [
    {'path': '.agents/mcp.json', 'format': 'json', 'servers_path': ['mcpServers']},
]
NATIVE_SKILL_ROOTS = {
    'claude': [],
    'codex': ['.codex/skills/.system'],
    'cursor': ['.cursor/skills-cursor'],
    'grok': ['.grok/bundled/skills'],
    'zcode': [],
    'antigravity': ['.gemini/antigravity/builtin/skills'],
}


def local_path(value, home):
    return home / value[2:] if value.startswith('~/') else Path(value)


def unique_json_pairs(pairs):
    output = {}
    for key, value in pairs:
        if key in output:
            raise ValueError(f'JSON 配置包含重复字段：{key}')
        output[key] = value
    return output


def read_native(path, format):
    if format == 'toml':
        import tomlkit
        return tomlkit.parse(path.read_text()) if path.is_file() else tomlkit.document()
    if format != 'json':
        raise ValueError(f'未支持的配置格式：{format}')
    if not path.is_file():
        return {}
    text = path.read_text().strip()
    return json.loads(text, object_pairs_hook=unique_json_pairs) if text else {}


def dump_native(document, format):
    if format == 'toml':
        import tomlkit
        return tomlkit.dumps(document).encode()
    if format != 'json':
        raise ValueError(f'未支持的配置格式：{format}')
    return (json.dumps(document, ensure_ascii=False, indent=2) + '\n').encode()


def server_table(document, path, create=False):
    from collections.abc import MutableMapping
    current = document
    for key in path:
        if not isinstance(current, MutableMapping):
            raise ValueError(f'MCP 配置路径不是映射：{path}')
        if key not in current:
            if not create:
                return {}
            current[key] = {}
        current = current[key]
    if not isinstance(current, MutableMapping):
        raise ValueError(f'MCP 服务器列表不是映射：{path}')
    return current


def resolved_server(server, home):
    return {'command': str(local_path(server['command'], home)),
            'args': [str(local_path(arg, home)) if arg.startswith('~/') else arg for arg in server.get('args', [])],
            'env': dict(server.get('env', {}))}


def removed_mcp(name, config, manifest):
    removed = {value.casefold() for value in manifest.get('remove_mcp', [])}
    if name.casefold() in removed:
        return True
    if not isinstance(config, dict):
        raise ValueError(f'MCP 服务器配置不是对象：{name}')
    command = config.get('command', '')
    arguments = config.get('args', [])
    tokens = ([command] if isinstance(command, str) else command) + arguments
    packages = {'rea': 'rea-agents', 'cloudbase': '@cloudbase/cloudbase-mcp'}
    return any(key in removed and any(isinstance(value, str) and package in value for value in tokens)
               for key, package in packages.items())


def owns_mcp(name, config, manifest, home):
    if removed_mcp(name, config, manifest):
        return True
    aliases = set()
    for server_name, server in manifest['servers'].items():
        aliases.add(server_name)
        aliases.update(server.get('aliases', []))
    if name in aliases:
        return True
    if not isinstance(config, dict):
        raise ValueError(f'MCP 服务器配置不是对象：{name}')
    arguments = config.get('args', [])
    command = config.get('command', '')
    strings = [command] if isinstance(command, str) else command
    if any(isinstance(value, str) and 'rea-agents' in value for value in [*strings, *arguments]):
        return True
    entries = {str(local_path(value, home)) for server in manifest['servers'].values() for value in server.get('required_files', [])}
    return any(argument in entries for argument in arguments)


def clean_removed_project_content(path, spec, manifest):
    import copy
    document = read_native(path, spec['format'])
    before = copy.deepcopy(document)
    table = server_table(document, spec['servers_path'])
    for name in list(table):
        if removed_mcp(name, table[name], manifest):
            del table[name]
    return dump_native(document, spec['format']) if document != before else None


def project_server(client, core, existing=None):
    import copy
    value = copy.deepcopy(dict(existing or {}))
    for key in ['type', 'command', 'args', 'env', 'url', 'headers', 'http_headers', 'enabled', 'disabled']:
        value.pop(key, None)
    value.update(core)
    if client in ['claude', 'zcode']:
        value['type'] = 'stdio'
    if client == 'zcode':
        allowed = {'type', 'command', 'args', 'env', 'cwd', 'enabled', 'timeoutMs'}
        extra = set(value) - allowed
        if extra:
            raise ValueError(f'ZCode MCP 配置含不支持字段：{sorted(extra)}')
    return value


def project_native_content(client, project, manifest, home, current_path):
    import copy
    spec = PROJECT_CLIENTS[client]
    document = read_native(current_path, spec['format'])
    before = copy.deepcopy(document)
    servers = server_table(document, spec['servers_path'], create=True)
    previous = {name: copy.deepcopy(value) for name, value in servers.items()}
    for name in list(servers):
        if owns_mcp(name, servers[name], manifest, home):
            del servers[name]
    for name in project['servers']:
        servers[name] = project_server(client, resolved_server(manifest['servers'][name], home), previous.get(name))
    return dump_native(document, spec['format']) if document != before or not current_path.is_file() else current_path.read_bytes()


def clean_global_content(path, spec, manifest, home):
    import copy
    if not path.is_file():
        return None
    document = read_native(path, spec['format'])
    before = copy.deepcopy(document)
    tables = [server_table(document, spec['servers_path'])]
    if spec.get('stored_projects'):
        for settings in document.get('projects', {}).values():
            tables.append(server_table(settings, ['mcpServers']))
    for table in tables:
        for name in list(table):
            if owns_mcp(name, table[name], manifest, home):
                del table[name]
    if spec.get('trust_projects'):
        projects = server_table(document, ['projects'], create=True)
        for project in manifest['projects']:
            if project.get('codex_trust') is not True:
                continue
            root = str(local_path(project['path'], home).resolve())
            if root not in projects:
                projects[root] = {}
            level = projects[root].get('trust_level')
            if level == 'untrusted':
                raise ValueError(f'项目被用户显式不信任，停止自动配置：{root}')
            if level is None:
                projects[root]['trust_level'] = 'trusted'
    return dump_native(document, spec['format']) if document != before else None


def project_adapter_text(project, manifest, repo, home):
    root = local_path(project['path'], home)
    lines = ['# 项目客户端适配', '', f"项目范围：`{root}`。将这个目录作为工作区打开；这里的工具不注册到全局。", '',
             '| 客户端 | 项目 MCP 配置 | 项目 skills |', '|---|---|---|']
    for key, spec in PROJECT_CLIENTS.items():
        lines.append(f"| {CLIENTS[key]['label']} | `{spec['mcp']}` | `{spec['skills']}` |")
    lines += ['', '项目规范以根目录 `AGENTS.md` 为准。项目 skills 的唯一公共源是 `.agent-config/skills/`，各端入口链接到同一份源。', '',
              '## 项目 MCP', '']
    for name in project['servers']:
        server = manifest['servers'][name]
        label = server['label']
        scope = '仅在清单指定的项目工作区生效，不注册到全局' if server.get('shared') else '仅本项目生效'
        lines.append(f'- `{name}`：{label}，{scope}。')
    lines += ['', '工具未加载时先查看当前客户端的 MCP 列表并批准、重连或新开会话；不要改回全局注册，也不要切换旧服务。',
              'Codex 仅为清单中显式授权 codex_trust=true 的目录补充缺失的项目信任登记；显式不信任时停止，不覆盖用户决定。此登记只允许读取对应项目配置，不把 MCP 注册到全局。',
              '像塑首次连接、重连和目标核对仍按 `xiangsu-effect-editor` 的流程，不直接访问实例 runtime HTTP 或 Gateway REST 接口。' if project.get('skills_source') else '', '',
              '## 统一维护', '', '通用项目内容在本项目维护；语义适配先读统一仓库的 `CLIENTS.md`，由当前客户端核对能力后完成。`clients.py` 只登记已确认的入口和配置格式。',
              f"修改后运行 `uv run --project {shlex.quote(str(repo))} python {shlex.quote(str(repo / 'scripts/sync_projects.py'))} --apply`，再用 `--check` 核对。", '',
              '本次不关闭运行中的客户端或会话；它们可能继续保留原连接，新会话才能验证实际项目加载。', '']
    return '\n'.join(line for line in lines)




def project_rules_content(project, root):
    path = root / 'AGENTS.md'
    if path.is_file():
        return path.read_bytes()
    servers = '、'.join('`' + name + '`' for name in project['servers'])
    return (f"# {project['title']}\n\n本目录作为独立项目工作区使用，项目 MCP 为 {servers}。客户端入口和统一维护方式见 `.agent-config/clients.md`；这些 MCP 不注册到全局。\n").encode()


def managed_plugins(home):
    output = {}
    settings_path = home / '.claude/settings.json'
    settings = json.loads(settings_path.read_text()) if settings_path.is_file() else {}
    index_path = home / '.claude/plugins/installed_plugins.json'
    index = json.loads(index_path.read_text()) if index_path.is_file() else {}
    output['claude'] = {'source': str(index_path), 'entries': [
        {'name': name, 'enabled': settings.get('enabledPlugins', {}).get(name),
         'versions': [item.get('version') for item in entries]}
        for name, entries in index.get('plugins', {}).items()]}
    path = home / '.codex/config.toml'
    document = read_native(path, 'toml')
    output['codex'] = {'source': str(path), 'entries': [
        {'name': name, 'enabled': value.get('enabled')} for name, value in document.get('plugins', {}).items()]}
    path = home / '.cursor/plugins/cache/.cloud-plugin-manifest.json'
    document = json.loads(path.read_text()) if path.is_file() else {}
    output['cursor'] = {'source': str(path), 'entries': [
        {'name': item.get('name'), 'source': item.get('source'), 'enabled_capabilities': item.get('enabledCapabilities')}
        for item in document.get('plugins', [])]}
    path = home / '.grok/config.toml'
    document = read_native(path, 'toml')
    output['grok'] = {'source': str(path), 'disabled': list(document.get('plugins', {}).get('disabled', [])),
                      'managed_mcp_enabled': document.get('managed_mcps', {}).get('enabled'),
                      'managed_mcp_disabled_names': list(document.get('managed_mcps', {}).get('disabled_mcp_servers', []))}
    path = home / '.zcode/cli/plugins/data'
    output['zcode'] = {'source': str(path), 'cached_plugin_names': sorted(child.name for child in path.iterdir()) if path.is_dir() else [],
                       'status': '平台托管缓存；未从缓存推断运行时启用状态'}
    path = home / '.gemini/config/plugins'
    builtin = home / '.gemini/antigravity/builtin/skills'
    output['antigravity'] = {
        'source': str(path),
        'cached_plugin_names': sorted(child.name for child in path.iterdir()) if path.is_dir() else [],
        'builtin_skills': sorted(child.name for child in builtin.iterdir()) if builtin.is_dir() else [],
        'status': '插件目录与内置 skills 仅作清单；未从缓存推断运行时启用状态',
    }
    return output


def other_project_configs(home):
    import subprocess
    roots = [path for path in [home / 'Downloads', home / '.codex/worktrees'] if path.is_dir()]
    if not roots:
        return [], []
    command = ['rg', '--files', '--hidden', *map(str, roots), '-g', '.mcp.json', '-g', 'mcp.json',
               '-g', 'config.toml', '-g', 'config.json', '-g', 'AGENTS.md', '-g', 'CLAUDE.md', '-g', '*.mdc']
    for ignored in ['node_modules', '.git', '.local', '.remember', '.venv', 'venv', 'dist', 'build', 'vendor', 'cache']:
        command += ['-g', '!' + ignored]
    result = subprocess.run(command, capture_output=True, text=True, timeout=30)
    if result.returncode not in [0, 1]:
        raise ValueError('项目配置扫描失败：' + result.stderr)
    signatures = [(client, Path(spec['mcp']), spec) for client, spec in PROJECT_CLIENTS.items()]
    signatures.append(('zcode-fallback', Path('.agents/mcp.json'), {'format': 'json', 'servers_path': ['mcpServers']}))
    configs, rules = [], []
    for line in result.stdout.splitlines():
        path = Path(line)
        if path.name in ['AGENTS.md', 'CLAUDE.md'] or (path.suffix == '.mdc' and '.cursor' in path.parts):
            rules.append(str(path))
        for client, suffix, spec in signatures:
            if tuple(path.parts[-len(suffix.parts):]) == suffix.parts:
                configs.append({'client': client, 'file': path, 'format': spec['format'],
                                'servers_path': spec['servers_path']})
    return configs, sorted(rules)


def project_skill_roots(home):
    import os
    families = {'.claude', '.agents', '.cursor', '.codex', '.grok', '.zcode', '.agent', '.gemini'}
    ignored = {'node_modules', '.git', '.local', '.remember', '.venv', 'venv', 'dist', 'build', 'vendor', 'cache', '.trash'}
    output = []
    def fail(error):
        raise error
    for base in [home / 'Downloads', home / '.codex/worktrees']:
        if not base.is_dir():
            continue
        for current, directories, _ in os.walk(base, followlinks=False, onerror=fail):
            directories[:] = [name for name in directories if name not in ignored]
            for family in families.intersection(directories):
                root = Path(current) / family / 'skills'
                if root.is_dir():
                    output.append({'project': Path(current), 'family': family, 'root': root})
    return sorted(output, key=lambda item: str(item['root']))


def skill_consumers(family, home):
    readers = {
        '.claude': ['claude', 'cursor'],
        '.agents': ['codex', 'cursor', 'grok', 'zcode', 'antigravity'],
        '.cursor': ['cursor'],
        '.codex': ['cursor'],
        '.grok': ['grok'],
        '.zcode': ['zcode'],
        '.agent': [],
        '.gemini': ['antigravity'],
    }
    output = list(readers[family])
    if family in ['.claude', '.cursor']:
        config = read_native(home / '.grok/config.toml', 'toml')
        vendor = family[1:]
        if config.get('compat', {}).get(vendor, {}).get('skills', True):
            output.append('grok')
    return list(dict.fromkeys(output))


def cursor_third_party_enabled(home):
    import sqlite3
    path = home / 'Library/Application Support/Cursor/User/globalStorage/state.vscdb'
    if not path.is_file():
        return None
    connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        row = connection.execute('SELECT value FROM ItemTable WHERE key=?',
                                 ('cursor/thirdPartyExtensibilityEnabled',)).fetchone()
    finally:
        connection.close()
    if row is None:
        return None
    value = json.loads(row[0])
    if not isinstance(value, bool):
        raise ValueError('Cursor 第三方兼容开关不是布尔值，不能推断启用状态')
    return value


def cli():
    parser = argparse.ArgumentParser(description='查看按需客户端适配指南，或提取明确支持的会话格式。')
    parser.add_argument('action', choices=['show', 'extract-sessions'])
    parser.add_argument('--client', choices=CLIENTS, required=True)
    args, remaining = parser.parse_known_args()
    if args.action == 'show':
        if remaining:
            parser.error('show 不接受额外参数')
        print(adaptation(args.client, Path(__file__).resolve().parent))
        return 0
    if args.client != 'claude':
        parser.error('该客户端尚无批量历史解析器；使用当前客户端实际可用的会话读取方式')
    extract_claude_sessions(remaining)
    return 0


if __name__ == '__main__':
    raise SystemExit(cli())
