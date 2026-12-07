import logging

from odoo import SUPERUSER_ID, api, models
from odoo.exceptions import AccessDenied

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    _inherit = 'res.users'

    @classmethod
    def _login(cls, db, credential, user_agent_env):
        try:
            return super()._login(db, credential, user_agent_env=user_agent_env)
        except AccessDenied:
            try:
                login = credential.get('login') if isinstance(credential, dict) else None
                with cls.pool.cursor() as cr:
                    env = api.Environment(cr, SUPERUSER_ID, {})
                    env['audit.log']._record_event('login_failed', login=login)
            except Exception:
                _logger.exception("audit: could not log failed login")
            raise

    def _update_last_login(self):
        super()._update_last_login()
        try:
            with self.env.cr.savepoint():
                self.env['audit.log']._record_event('login', user=self)
        except Exception:
            _logger.exception("audit: could not log login")
