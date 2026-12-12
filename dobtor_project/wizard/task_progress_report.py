# -*- coding: utf-8 -*-
"""回報進度：填進度百分比＋一句說明（必填），可順便換階段。

寫入任務（進度、最後回報說明與時間），並在 chatter 留一則「40% → 60%：說明」。
專案進度依工時計算時，百分比不能改，只記說明。
"""
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError


def _pct(value):
    return ('%.1f' % (value or 0.0)).rstrip('0').rstrip('.') + '%'


class ProjectTaskProgressReport(models.TransientModel):
    _name = 'project.task.progress.report'
    _description = '回報進度'

    task_id = fields.Many2one('project.task', string='任務', required=True, ondelete='cascade')
    project_id = fields.Many2one(related='task_id.project_id')
    progress_mode = fields.Selection(related='task_id.progress_mode')
    progress_before = fields.Float(string='原進度', readonly=True)
    progress = fields.Float(string='進度')
    note = fields.Char(string='說明', required=True, help='一句話：做到哪、卡在哪、下一步。')
    stage_id = fields.Many2one(
        'project.task.type', string='階段',
        domain="[('project_ids', 'in', project_id)]")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        task = self.env['project.task'].browse(res.get('task_id') or self.env.context.get('active_id')).exists()
        if task:
            res.setdefault('task_id', task.id)
            res['progress_before'] = task.progress
            res.setdefault('progress', task.progress)
            res.setdefault('stage_id', task.stage_id.id)
        return res

    @api.constrains('progress')
    def _check_progress(self):
        for wiz in self:
            if not 0 <= wiz.progress <= 100:
                raise UserError(_('進度要在 0～100% 之間。'))

    def action_confirm(self):
        self.ensure_one()
        task = self.task_id
        note = (self.note or '').strip()
        if not note:
            raise UserError(_('請寫一句說明。'))
        vals = {'progress_note': note, 'progress_date': fields.Datetime.now()}
        manual = task.progress_mode != 'timesheet'
        before = task.progress
        if manual and self.progress != before:
            vals['progress'] = self.progress
        stage_before = task.stage_id
        if self.stage_id and self.stage_id != stage_before:
            vals['stage_id'] = self.stage_id.id
        task.write(vals)
        after = task.progress
        line = (_('進度 %(before)s → %(after)s', before=_pct(before), after=_pct(after))
                if manual and after != before else _('進度 %s', _pct(after)))
        body = Markup('<p><b>%s</b>：%s</p>') % (line, escape(note))
        if 'stage_id' in vals:
            body += Markup('<p>%s</p>') % _('階段：%(before)s → %(after)s',
                                            before=stage_before.name or '—', after=self.stage_id.name)
        task.message_post(body=body, subtype_xmlid='mail.mt_note')
        return {'type': 'ir.actions.act_window_close'}
