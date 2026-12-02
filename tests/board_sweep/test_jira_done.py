import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'hubs/scripts'))
from board_sweep import Sweeper, read_table

OLD = '2026-11-10T00:00:00Z'


def issue(key, status, entered, created='2026-11-01T00:00:00Z'):
    return {'key': key, 'fields': {'status': {'name': status}, 'created': created},
            'changelog': {'histories': [{'created': entered, 'items': [{'field': 'status', 'toString': status}]}]}}


class FakeJira:
    def __init__(self, issues, fail=False):
        self.issues, self.fail, self.calls = issues, fail, []

    def search(self, jql, fields, expand='', limit=100):
        self.calls.append(jql)
        if self.fail:
            raise RuntimeError('HTTP 401')
        return [i for i in self.issues if i['key'] in jql]


class JiraDoneTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = read_table(ROOT / 'hubs/board_sweep.tsv')
        self.cfg.update(log_path=str(self.root / 'sweep.log'), ws_root=str(self.root / 'ws'))
        env = patch.dict(os.environ, BOARD_SWEEP_NOW='2026-11-20T00:00:00Z', BOARD_DIR=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.cards, self.writes = [], []

    def card(self, cid, title, status='open', created=OLD, updated=None, labels=()):
        self.cards.append(dict(id=cid, title=title, status=status, created_at=created,
                               updated_at=updated or created, labels=list(labels)))

    def bd(self, *args):
        if args[0] == 'list':
            return 0, json.dumps(self.cards), ''
        if args[0] == 'comments':
            return 0, '[]', ''
        self.writes.append(args)
        return 0, '', ''

    def sweep(self, jira, dry=False):
        sweeper = Sweeper(self.cfg, dry)
        sweeper.bd = self.bd
        sweeper.jira = jira
        sweeper.rule_jira_done(sweeper.cards())
        return sweeper

    def closed(self):
        return [w[1] for w in self.writes if w[0] == 'close']

    def test_done_ticket_closes_card(self):
        self.card('lrm-a', '[LRM-1] 완료된 일')
        self.card('lrm-b', '[LRM-2] 진행 중인 일')
        self.sweep(FakeJira([issue('LRM-1', '확인 대기', '2026-11-15T00:00:00Z'), issue('LRM-2', '진행 중', '2026-11-15T00:00:00Z')]))
        self.assertEqual(self.closed(), ['lrm-a'])

    def test_card_made_after_ticket_entered_state_stays(self):
        self.card('lrm-new', '[LRM-1] QA 지적 수정', created='2026-11-16T00:00:00Z')
        self.sweep(FakeJira([issue('LRM-1', '확인 대기', '2026-11-15T00:00:00Z')]))
        self.assertEqual(self.closed(), [])

    def test_open_children_get_label_and_parent_force_closed(self):
        self.card('lrm-p', '[LRM-1] 기능')
        self.card('lrm-p.1', 'QA 녹화')
        self.card('lrm-p.2', '끝난 일', status='closed')
        self.sweep(FakeJira([issue('LRM-1', '완료', '2026-11-15T00:00:00Z')]))
        self.assertIn(('label', 'add', 'lrm-p.1', self.cfg['jira_child_label']), self.writes)
        self.assertNotIn('lrm-p.2', [w[2] for w in self.writes if w[0] == 'label'])
        close = next(w for w in self.writes if w[0] == 'close')
        self.assertEqual(close[1:3], ('lrm-p', '--force'))
        self.assertNotIn('lrm-p.1', self.closed())

    def test_every_key_must_be_done(self):
        self.card('lrm-a', '[LRM-1] [LRM-2] 묶음')
        self.sweep(FakeJira([issue('LRM-1', '완료', '2026-11-15T00:00:00Z'), issue('LRM-2', '진행 중', '2026-11-15T00:00:00Z')]))
        self.assertEqual(self.closed(), [])

    def test_recent_activity_waits(self):
        self.card('lrm-a', '[LRM-1] 방금 손댄 카드', updated='2026-11-19T23:30:00Z')
        self.sweep(FakeJira([issue('LRM-1', '완료', '2026-11-15T00:00:00Z')]))
        self.assertEqual(self.closed(), [])

    def test_jira_failure_closes_nothing_and_is_reported(self):
        self.card('lrm-a', '[LRM-1] 일')
        sweeper = self.sweep(FakeJira([], fail=True))
        self.assertEqual(self.writes, [])
        self.assertIn('Jira 조회 실패', sweeper.failures)

    def test_child_cards_are_not_targets(self):
        self.card('lrm-p.3', '[LRM-1] 하위 카드')
        jira = FakeJira([issue('LRM-1', '완료', '2026-11-15T00:00:00Z')])
        self.sweep(jira)
        self.assertEqual(jira.calls, [])

    def test_dry_run_writes_nothing(self):
        self.card('lrm-a', '[LRM-1] 일')
        self.card('lrm-a.1', 'QA')
        self.sweep(FakeJira([issue('LRM-1', '완료', '2026-11-15T00:00:00Z')]), dry=True)
        self.assertEqual(self.writes, [])


if __name__ == '__main__':
    unittest.main()
