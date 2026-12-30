#!/usr/bin/env python3
"""Launch options that Workspace adds on request or refuses.

Names covers the opt-in `claude --name`, PermissionModes covers
`agent.permission_mode`, and RefusedFlags covers the flags that skip approvals.
The stand-in CLI and Base come from test-codex-launch.py. A refused flag is
checked without a launch, and no test runs a real agent. Synthetic data only.
"""
import importlib.util
import json
from pathlib import Path
import unittest

_spec = importlib.util.spec_from_file_location(
    'codex_launch', str(Path(__file__).resolve().parent / 'test-codex-launch.py'))
launch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launch)
peers, answer = launch.peers, launch.answer

OLD_HELP = '''Usage: claude [options] [command] [prompt]

Options:
  --model <model>                       Model for the current session
  -h, --help                            Display help for command

Commands:
  agents [options]                      Manage background agents
'''
HELP = OLD_HELP.replace('  -h, --help', '''  -n, --name <name>                     Set a display name for this session
                                        (shown in the prompt box and /resume)
  -h, --help''')
# Help that only talks about the option, also at the start of a wrapped line.
PROSE = OLD_HELP.replace('  -h, --help', '''  -r, --resume [value]                  Resume a session by its ID or by the
                                        --name <name> that it was started with
  -h, --help''')
ORCHESTRATOR, EXECUTOR = 'project-d-master', 'project-d-executor'


class Base(launch.Base):
    """A versioned file with a Claude orchestrator and a Codex executor."""

    def setUp(self):
        super().setUp()
        self.config = self.tmp / 'project/.agent-workspace/workspace.json'
        self.config.parent.mkdir(parents=True)
        self.claude()

    def claude(self, help=answer(HELP), name='claude'):
        self.codex.install(help=help, name=name)

    def versioned(self, args=(), runtime='claude', program=None, behavior=None, role=None, pane=None):
        """Write the file. ARGS and PROGRAM belong to RUNTIME, ROLE and PANE are agent settings."""
        cfg = json.loads((peers.FIXTURES / 'valid/project-d.json').read_text())
        cfg['runtimes'][runtime] = {'program': program or runtime, 'args': list(args)}
        cfg['behavior'].update(behavior or {})
        index = 0 if runtime == 'claude' else 1
        cfg['roles'][('orchestrator', 'executor')[index]]['agent'] = role or {}
        cfg['sessions'][0]['panes'][index]['agent'] = pane or {}
        self.config.write_text(json.dumps(cfg))

    def compact(self, **fields):
        self.config.write_text(json.dumps(dict({'project': 'sample', 'runtimes': {'orchestrator': 'claude'}}, **fields)))

    def script(self, name, *args):
        return self.run_command('bash', str(peers.HERE / name), *args, '--config', str(self.config))

    def configured(self, pane=ORCHESTRATOR):
        """The arguments that inspection shows. Reading them must not run the program."""
        r = self.script('adapters.sh', 'agent-argv', '--pane', pane)
        self.assertEqual((r.returncode, r.stderr, self.codex.calls()), (0, '', []))
        return r.stdout.split('\0')[1:-1]

    def started(self, pane=ORCHESTRATOR):
        return self.launch('bash', str(peers.HERE / 'adapters.sh'), 'agent-argv', '--exec',
                           '--pane', pane, '--config', str(self.config))

    def refused(self, message):
        r = self.script('validate-config.sh')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(message, r.stderr + r.stdout)


class Names(Base):
    ON = {'claude_session_names': True}

    def check(self, name, args=None, pane=ORCHESTRATOR):
        """Only a pane that gets NAME asks the CLI, once. ARGS, or what inspection shows, stay unchanged."""
        if args is None:
            args = self.configured(pane)
        self.assertEqual(self.started(pane), (['--name', name] if name else []) + args)
        self.assertEqual(self.codex.calls()[:-1], [['--help']] if name else [])

    def test_default_adds_no_name_and_asks_nothing(self):
        for value in ({}, {'claude_session_names': False}):
            with self.subTest('versioned', value=value):
                self.claude()
                self.versioned(['--verbose'], behavior=value)
                self.check(None, ['--verbose'])
            with self.subTest('compact', value=value):
                self.claude()
                self.compact(**value)
                self.check(None, pane='sample-orchestrator-1')

    def test_opt_in_uses_the_resolved_pane_name(self):
        with self.subTest('versioned'):
            self.versioned(['--verbose'], program=str(self.tmp / 'bin/claude'), behavior=self.ON,
                           role={'model': 'sample-model', 'effort': 'high'})
            self.assertNotIn('--name', self.configured())
            self.check(ORCHESTRATOR, ['--verbose', '--model', 'sample-model', '--effort', 'high'])
        self.compact(lead={}, **self.ON)
        for pane in ('sample-orchestrator-1', 'sample-lead'):
            with self.subTest('compact', pane=pane):
                self.claude()
                self.check(pane, pane=pane)

    def test_configured_name_stands(self):
        for args in (['-n', 'my name'], ['-nmine'], ['--name', 'mine'], ['--name=mine']):
            with self.subTest(args):
                self.claude()
                self.versioned(['--verbose', *args], behavior=self.ON)
                self.check(None, ['--verbose', *args])

    def test_text_that_mentions_the_option_is_not_a_name(self):
        for args in (['--append-system-prompt', 'use --name or -n'], ['--', '--name', 'mine', '-nmine']):
            with self.subTest(args):
                self.claude()
                self.versioned(args, behavior=self.ON)
                self.check(ORCHESTRATOR, args)

    def test_no_name_without_clear_support(self):
        self.versioned(behavior=self.ON)
        r = self.script('adapters.sh', 'agent-argv', '--for-launch', '--pane', ORCHESTRATOR)
        self.assertEqual((r.returncode, r.stderr, self.codex.calls()), (0, '', []))
        for name, expected, help in [
                ('older', [], answer(OLD_HELP)), ('only mentioned', [], answer(PROSE)),
                ('another option', [], answer(HELP.replace('--name <', '--name-sample <'))),
                ('failed', [], answer(HELP).replace('exit 0', 'exit 2')), ('hanging', [], 'exec sleep 60'),
                ('control', ['--name', ORCHESTRATOR], answer(HELP))]:
            with self.subTest(name):
                self.claude(help)
                self.assertEqual(self.launch(*r.stdout.split('\0')[:-1]), expected)

    def test_other_programs_get_no_name(self):
        with self.subTest('custom program'):
            self.claude(name='claude-wrapper')
            self.versioned(program='claude-wrapper', behavior=self.ON)
            self.check(None, [])
        with self.subTest('codex'):
            self.codex.install(help=answer(launch.HELP.replace('  -h, --help', '  -n, --name <NAME>\n  -h, --help')))
            self.versioned(runtime='codex', behavior=self.ON)
            self.assertNotIn('--name', self.started(EXECUTOR))

    def test_plan_asks_nothing(self):
        for write in (lambda: self.versioned(behavior=self.ON), lambda: self.compact(**self.ON)):
            write()
            r = self.script('workspace-plan.sh', '--json')
            self.assertEqual((r.returncode, self.codex.calls()), (0, []), r.stderr)

    def test_only_a_boolean_is_accepted(self):
        for value in ('true', 1, None, {}):
            with self.subTest(value=value):
                self.versioned(behavior={'claude_session_names': value})
                self.refused('behavior.claude_session_names must be a boolean')
                self.compact(claude_session_names=value)
                self.refused('claude_session_names must be true or false')

    def test_each_layout_has_its_own_place_for_the_field(self):
        self.compact(behavior=self.ON)
        self.refused('unsupported project field')
        self.versioned(role=self.ON)
        self.refused('unknown key in roles.orchestrator.agent: claude_session_names')


class PermissionModes(Base):
    MODES = ('default', 'manual', 'plan', 'acceptEdits', 'auto', 'dontAsk')

    def mode(self, role=None, pane=None, runtime='claude'):
        """The options about permissions that a pane gets from these two settings."""
        self.versioned(runtime=runtime, role={'permission_mode': role} if role else {},
                       pane={'permission_mode': pane} if pane else {})
        args = self.configured(ORCHESTRATOR if runtime == 'claude' else EXECUTOR)
        return args[args.index('--permission-mode'):][:2] if '--permission-mode' in args else \
            [a for a in args if 'permission' in a]

    def test_mode_of_the_pane_or_its_role(self):
        for role, pane, expected in [*((mode, None, mode) for mode in self.MODES), (None, 'manual', 'manual'),
                                     ('auto', 'manual', 'manual'), ('manual', 'default', 'default'),
                                     ('manual', 'inherit', 'manual'), ('inherit', 'inherit', None), (None, None, None)]:
            with self.subTest(role=role, pane=pane):
                self.assertEqual(self.mode(role, pane), ['--permission-mode', expected] if expected else [])

    def test_codex_gets_no_mode(self):
        self.assertEqual(self.mode('manual', 'manual', runtime='codex'), [])

    def test_unknown_modes_are_refused(self):
        for level, mode in (('role', 'Manual'), ('pane', 'Manual'), ('role', 'bypassPermissions'), ('pane', 'bypassPermissions')):
            with self.subTest(mode, level=level):
                self.versioned(**{level: {'permission_mode': mode}})
                self.refused('permission_mode must be one of')

    def test_editor_schema_matches(self):
        def fields(node, name):
            if isinstance(node, dict):
                if isinstance(node.get(name), dict):
                    yield node[name]
                node = list(node.values())
            for item in node if isinstance(node, list) else ():
                yield from fields(item, name)
        schema = json.loads((peers.HERE / 'workspace.schema.json').read_text())
        self.assertEqual([sorted(f['enum']) for f in fields(schema, 'permission_mode')],
                         [sorted(('inherit', *self.MODES))] * 2)
        self.assertEqual(list(fields(schema, 'claude_session_names')), [{'type': 'boolean', 'default': False}] * 2)


class RefusedFlags(Base):
    REFUSED = {
        'codex': (['--yolo'], ['--dangerously-bypass-approvals-and-sandbox'], ['--dangerously-bypass-hook-trust']),
        'claude': (['--dangerously-skip-permissions'], ['--allow-dangerously-skip-permissions'],
                   ['--permission-mode', 'bypassPermissions'], ['--permission-mode=bypassPermissions']),
    }
    # The normal approval choices, and text or names that only resemble a refused flag.
    ACCEPTED = {
        'codex': (['--ask-for-approval', 'on-request', '--sandbox', 'workspace-write'], ['-a', 'never'],
                  ['-c', 'approval_policy=on-request'], ['--yolo-sample'],
                  ['-c', 'developer_instructions=never use --yolo']),
        'claude': (['--permission-mode', 'plan'], ['--permission-mode=manual'], ['--allowedTools', 'Read'],
                   ['--append-system-prompt', 'never use --dangerously-skip-permissions']),
    }
    BUILD = '''source "$1/lib.sh"; source "$1/adapters.sh"
ADAPT_RUNTIME=$2 ADAPT_PROGRAM=$2 ADAPT_MODEL= ADAPT_EFFORT= ADAPT_PROFILE= ADAPT_PERMISSION_MODE= ADAPT_CWD= ADAPT_GRANT_DIRS=()
ADAPT_STATIC_ARGS=("${@:3}")
build_agent_argv; status=$?
[ "${#ADAPT_ARGV[@]}" -eq 0 ] || printf '%s\\0' "${ADAPT_ARGV[@]}"
exit "$status"'''

    def build(self, runtime, args):
        """build_agent_argv alone, as a caller without config validation uses it."""
        return self.run_command('bash', '-c', self.BUILD, 'build', str(peers.HERE), runtime, *args)

    @staticmethod
    def with_value(args):
        """A refused flag alone also counts when it has a value."""
        return [args] if len(args) > 1 or '=' in args[0] else [args, [args[0] + '=true']]

    def test_config_validation_refuses_them(self):
        for runtime, rows in self.REFUSED.items():
            for args in (spelling for row in rows for spelling in self.with_value(row)):
                with self.subTest(runtime, args=args):
                    self.versioned(['--verbose', *args], runtime)
                    self.refused(f'runtimes.{runtime}.args contains a dangerous flag')
        for runtime, rows in self.ACCEPTED.items():
            with self.subTest(runtime, control=True):
                self.versioned([arg for row in rows for arg in row], runtime)
                r = self.script('validate-config.sh')
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_adapter_refuses_them_without_validation(self):
        for runtime, rows in self.REFUSED.items():
            for args in (spelling for row in rows for spelling in self.with_value(row)):
                for before in ([], ['--verbose']):
                    with self.subTest(runtime, args=before + args):
                        r = self.build(runtime, before + args)
                        self.assertEqual((r.returncode, r.stdout), (1, ''))
                        self.assertIn('dangerous flag', r.stderr)
        for runtime, rows in self.ACCEPTED.items():
            for args in rows:
                with self.subTest(runtime, args=args, control=True):
                    r = self.build(runtime, args)
                    self.assertEqual((r.returncode, r.stderr), (0, ''))
                    self.assertEqual(r.stdout.split('\0')[:len(args) + 1], [runtime, *args])

    def test_a_refused_flag_starts_nothing(self):
        for runtime, pane in (('codex', EXECUTOR), ('claude', ORCHESTRATOR)):
            self.codex.install(name=runtime)
            self.versioned(self.REFUSED[runtime][0], runtime)
            for mode in ('--exec', '--for-launch'):
                with self.subTest(runtime, mode=mode):
                    r = self.script('adapters.sh', 'agent-argv', mode, '--pane', pane)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertEqual((r.stdout, self.codex.calls()), ('', []))
            with self.subTest(runtime, control=True):
                self.versioned(self.ACCEPTED[runtime][0], runtime)
                self.assertIn(self.ACCEPTED[runtime][0][0], self.started(pane))


class Panes(peers.Base):
    """The name through `workspace start`, in a real pane."""

    def test_name_leaves_the_pane_and_the_session_alone(self):
        claude = launch.Codex(self.root / 'bin')
        claude.install(help=answer(HELP), name='claude')
        (claude.dir / 'stay').touch()
        self.cfg = {'project': 'sample', 'runtimes': {'orchestrator': 'claude'}, 'claude_session_names': True}
        self.write()
        r = self.script('workspace-start', '--no-services', '--no-attach')
        self.assertEqual(r.returncode, 0, self.out(r))
        name = 'sample-orchestrator-1'
        pane = self.pane(name)
        self.assertEqual(claude.calls()[-1][:2], ['--name', name])
        self.assertEqual((claude.read('pid'), self.sessions()), (pane['pid'], ['sample-development-1']))
        self.assertEqual(claude.read('tty'), self.tmux('display-message', '-p', '-t', pane['id'], '#{pane_tty}').strip())
        (claude.dir / 'calls').unlink()
        self.assertEqual(self.script('workspace-status', '--json').returncode, 0)
        self.assertEqual(claude.calls(), [])


if __name__ == '__main__':
    unittest.main()
