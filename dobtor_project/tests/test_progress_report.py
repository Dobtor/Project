# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestProgressReport(TransactionCase):
    """回報進度：更新百分比、記說明與時間、留 chatter；工時模式只記說明；可順便換階段。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.s1 = cls.env['project.task.type'].create({'name': '進行中'})
        cls.s2 = cls.env['project.task.type'].create({'name': '待審查'})
        cls.project = cls.env['project.project'].create({'name': 'P', 'type_ids': [(6, 0, [cls.s1.id, cls.s2.id])]})
        cls.task = cls.env['project.task'].create({'name': 'T', 'project_id': cls.project.id, 'stage_id': cls.s1.id})
        cls.task.progress = 40

    def _report(self, **vals):
        wiz = self.env['project.task.progress.report'].with_context(active_id=self.task.id).create(
            dict({'task_id': self.task.id}, **vals))
        return wiz.action_confirm()

    def test_manual_progress_and_message(self):
        before = len(self.task.message_ids)
        self._report(progress=60, note='權限規則改完')
        self.assertEqual(self.task.progress, 60)
        self.assertEqual(self.task.progress_note, '權限規則改完')
        self.assertTrue(self.task.progress_date)
        self.assertEqual(len(self.task.message_ids), before + 1)
        body = self.task.message_ids[0].body
        self.assertIn('40% → 60%', body)
        self.assertIn('權限規則改完', body)

    def test_stage_change_logged(self):
        self._report(progress=40, note='送審', stage_id=self.s2.id)
        self.assertEqual(self.task.stage_id, self.s2)
        self.assertIn('待審查', self.task.message_ids[0].body)

    def test_timesheet_mode_keeps_progress(self):
        self.project.progress_mode = 'timesheet'
        self.task.invalidate_recordset()
        p = self.task.progress
        self._report(progress=99, note='只記說明')
        self.assertEqual(self.task.progress, p)
        self.assertEqual(self.task.progress_note, '只記說明')

    def test_note_escaped(self):
        self._report(progress=50, note='<script>x</script>')
        self.assertNotIn('<script>', self.task.message_ids[0].body)

    def test_progress_range(self):
        with self.assertRaises(UserError):
            self._report(progress=120, note='x')

    def test_open_action(self):
        action = self.task.action_open_progress_report()
        self.assertEqual(action['res_model'], 'project.task.progress.report')
        self.assertEqual(action['context']['default_task_id'], self.task.id)
