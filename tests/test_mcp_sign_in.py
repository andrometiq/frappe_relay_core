import types
import unittest
from unittest.mock import patch

from relay_core import mcp_sign_in

CLAUDE = 'https://claude.ai/api/mcp/auth_callback'


class SignInTests(unittest.TestCase):
    def check(self, addresses, default=None, named=(), user='asha@example.test'):
        client = types.SimpleNamespace(redirect_uris=addresses, default_redirect_uri=default)
        rows = {'OAuth Bearer Token': types.SimpleNamespace(client='client-1', user='asha@example.test'), 'OAuth Client': client}
        site = types.SimpleNamespace(session=types.SimpleNamespace(user=user), conf={mcp_sign_in.CLIENTS: named},
                                     db=types.SimpleNamespace(get_value=lambda doctype, *_, **__: rows[doctype]))
        with patch.object(mcp_sign_in, 'frappe', site):
            return mcp_sign_in.is_mcp_token('token-1')

    def test_the_connectors_of_claude_chatgpt_and_gemini_may_sign_in(self):
        for address in (CLAUDE, 'https://claude.com/api/mcp/auth_callback', 'https://chatgpt.com/connector/oauth/AbC_12-x',
                        'https://chatgpt.com/connector_platform_oauth_redirect',
                        'https://oauth-redirect.googleusercontent.com/r/user_bound_custom-mcp-1',
                        'https://oauth-redirect.googleusercontent.com/a/example', 'https://vertexaisearch.cloud.google.com/oauth-redirect'):
            self.assertTrue(self.check(address, address), address)
        self.assertTrue(self.check(CLAUDE + '\nhttps://claude.com/api/mcp/auth_callback', CLAUDE))

    def test_any_other_client_is_refused(self):
        for address in ('https://client.test/callback', 'http://localhost:3118/callback', 'http://claude.ai/api/mcp/auth_callback',
                        'https://claude.ai.client.test/api/mcp/auth_callback', 'https://claude.ai@client.test/api/mcp/auth_callback',
                        'https://claudeXai/api/mcp/auth_callback', CLAUDE + '/more', CLAUDE + '?next=https://client.test',
                        'https://chatgpt.com/connector/oauth/', 'https://chatgpt.com/connector/oauth/..', 'https://chatgpt.com/connector/oauth/a/../../b',
                        'https://oauth-redirect.googleusercontent.com/other', '', None):
            self.assertFalse(self.check(address, address), address)

    def test_one_foreign_address_is_enough_to_refuse(self):
        self.assertFalse(self.check(CLAUDE + ' https://client.test/callback', CLAUDE))
        self.assertFalse(self.check(CLAUDE, 'https://client.test/callback'))

    def test_a_site_can_name_a_client(self):
        self.assertTrue(self.check('http://localhost:3118/callback', named=['client-1']))
        self.assertFalse(self.check('http://localhost:3118/callback', named=['client-2']))

    def test_the_token_must_belong_to_the_session_user(self):
        self.assertFalse(self.check(CLAUDE, user='other@example.test'))

    def test_no_or_an_unknown_token_is_refused(self):
        site = types.SimpleNamespace(db=types.SimpleNamespace(get_value=lambda *_, **__: None))
        with patch.object(mcp_sign_in, 'frappe', site):
            self.assertFalse(mcp_sign_in.is_mcp_token('unknown'))
            self.assertFalse(mcp_sign_in.is_mcp_token(''))


if __name__ == '__main__':
    unittest.main()
