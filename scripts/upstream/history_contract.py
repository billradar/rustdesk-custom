import unittest
from unittest.mock import patch
from scripts.upstream import history as h


class History(unittest.TestCase):
    def test_unchanged_and_initial(self):
        item=dict(sha='b'*40,commit=dict(message='<img> | [link](bad)',author=dict(name='a',date='2026-12-13')))
        with patch.object(h,'api',return_value=[item]) as api:
            self.assertEqual(h.changes(item['sha'],item['sha'])['status'],'identical')
            api.assert_not_called()
            report=h.summary(h.changes(None,item['sha']))
            self.assertNotIn('<img>',report)
            self.assertNotIn('[link]',report)
            self.assertIn('首次',report)

    def test_snapshot_and_comparison(self):
        rows=dict(workflow_runs=[dict(run_number=2,event='schedule',head_branch='main',head_repository=dict(full_name='a/b'),id=3)])
        artifacts=dict(artifacts=[dict(name='upstream-history-3-1-'+'c'*40)])
        diff=dict(status='ahead',ahead_by=1,behind_by=0,total_commits=1,commits=[],
                  files=[dict(filename='file',status='added',additions=2,deletions=0)])
        with patch.object(h,'api',side_effect=[rows,artifacts,diff]):
            base=h.previous('a/b',3)
            self.assertEqual(base,'c'*40)
            data=h.changes(base,'a'*40)
            self.assertTrue(data['truncated'])
            self.assertIn('file',h.summary(data))
