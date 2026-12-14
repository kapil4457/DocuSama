"""Unit tests for the per-user MCP config validation."""

import unittest
from unittest.mock import patch

from services.mcp_service import parse_mcp_config, get_active_mcp_config
from core.exception_handler import BadRequestError

GOOD = {
    "mcpServers": {
        "github": {
            "url": "https://mcp.example.com/github",
            "headers": {"Authorization": "Bearer xyz"},
        }
    }
}


def _reject(config) -> str:
    with unittest.TestCase().assertRaises(BadRequestError) as ctx:
        parse_mcp_config(config)
    return str(ctx.exception)


class TestMcpConfigValidation(unittest.TestCase):
    def test_valid_http_server(self):
        parsed = parse_mcp_config(GOOD)
        self.assertEqual([s.name for s in parsed.servers], ["github"])
        self.assertEqual(parsed.servers[0].url, "https://mcp.example.com/github")
        self.assertEqual(parsed.servers[0].headers, {"Authorization": "Bearer xyz"})

    def test_valid_json_string(self):
        import json
        parsed = parse_mcp_config(json.dumps(GOOD))
        self.assertEqual(parsed.server_names, ["github"])

    def test_sse_transport_allowed(self):
        parsed = parse_mcp_config({"mcpServers": {"a": {"url": "https://x", "transport": "sse"}}})
        self.assertEqual(parsed.servers[0].transport, "sse")

    def test_empty_rejected(self):
        self.assertIn("cannot be empty", _reject("   "))

    def test_invalid_json_reports_position(self):
        self.assertIn("line 1", _reject('{"mcpServers": }'))

    def test_non_object_rejected(self):
        self.assertIn("JSON object", _reject([1, 2]))

    def test_unknown_top_level_keys_rejected(self):
        self.assertIn("Unknown top-level keys", _reject({"mcpServers": {"a": {"url": "https://x"}}, "foo": 1}))

    def test_empty_mcp_servers_rejected(self):
        self.assertIn("at least one", _reject({"mcpServers": {}}))

    def test_stdio_rejected(self):
        msg = _reject({"mcpServers": {"local": {"command": "npx", "args": ["-y", "x"]}}})
        self.assertIn("stdio", msg)
        self.assertIn("HTTP/SSE", msg)

    def test_missing_url_rejected(self):
        self.assertIn("must define a 'url'", _reject({"mcpServers": {"x": {"transport": "http"}}}))

    def test_non_https_rejected(self):
        self.assertIn("must start with https://", _reject({"mcpServers": {"x": {"url": "http://x.example.com"}}}))

    def test_bad_transport_rejected(self):
        self.assertIn("transport", _reject({"mcpServers": {"x": {"url": "https://x", "transport": "websocket"}}}))

    def test_bad_server_name_rejected(self):
        self.assertIn("Invalid server name", _reject({"mcpServers": {"x y": {"url": "https://x"}}}))

    def test_unknown_server_keys_rejected(self):
        self.assertIn("unsupported keys", _reject({"mcpServers": {"x": {"url": "https://x", "env": {"A": "B"}}}}))

    def test_header_value_must_be_string(self):
        self.assertIn("must be a string", _reject({"mcpServers": {"x": {"url": "https://x", "headers": {"A": 1}}}}))

    def test_case_insensitive_duplicate_names_rejected(self):
        self.assertIn("Duplicate", _reject({"mcpServers": {"x": {"url": "https://a"}, "X": {"url": "https://b"}}}))

    def test_max_servers_cap(self):
        big = {"mcpServers": {f"s{i}": {"url": "https://x"} for i in range(21)}}
        self.assertIn("At most 20", _reject(big))

    def test_round_trip_sanitized(self):
        parsed = parse_mcp_config(GOOD)
        again = parse_mcp_config(parsed.sanitized())
        self.assertEqual(again.server_names, parsed.server_names)

    def test_runtime_accessor_gates_on_enabled(self):
        class FakeUser:
            id = "u-test"
            mcp_config = GOOD
            mcp_enabled = False
        self.assertIsNone(get_active_mcp_config(FakeUser()))

        FakeUser.mcp_enabled = True
        self.assertEqual(get_active_mcp_config(FakeUser()).server_names, ["github"])

        class BrokenUser:
            id = "u-test"
            mcp_config = {"mcpServers": {"x": {"url": "https://bad.example.com", "transport": "websocket"}}}
            mcp_enabled = True
        self.assertIsNone(get_active_mcp_config(BrokenUser()))


class TestSaveActivationSemantics(unittest.TestCase):
    """Audit 5C: activation must derive from ONE effective state, set
    atomically on save — a fresh user saving a config is enabled
    immediately (previously the flag stayed at its model default False and
    the scheduled sync reported a vacuous success)."""

    def _user(self, *, tool_calling=True):
        from types import SimpleNamespace

        return SimpleNamespace(
            id="u-fresh",
            mcp_config=None,
            mcp_enabled=False,
            tool_calling_enabled=tool_calling,
        )

    def _db(self):
        class _Db:
            def __init__(self):
                self.commits = 0

            def commit(self):
                self.commits += 1

        return _Db()

    def test_fresh_user_save_activates_immediately(self):
        import json

        from services.mcp_service import (
            get_active_mcp_config,
            save_mcp_config,
        )

        user = self._user()
        with patch(
            "services.mcp_service.schedule_tool_embedding_sync",
            return_value=True,
        ) as scheduled:
            result = save_mcp_config(self._db(), user, json.dumps(GOOD))
        # Tool calling defaults ON → the saved config is ACTIVE at once.
        self.assertTrue(user.mcp_enabled)
        self.assertIsNotNone(get_active_mcp_config(user))
        self.assertTrue(result["embeddings_synced"])
        scheduled.assert_called_once()

    def test_save_with_tool_calling_off_stays_inactive_until_toggle(self):
        import json

        from services.mcp_service import get_active_mcp_config, save_mcp_config

        user = self._user(tool_calling=False)
        result = save_mcp_config(self._db(), user, json.dumps(GOOD))
        self.assertFalse(user.mcp_enabled)
        self.assertIsNone(get_active_mcp_config(user))
        self.assertTrue(result["config"])  # stored, just not active

        # The toggle then derives activation from the same state.
        from services.mcp_service import set_tool_calling

        set_tool_calling(self._db(), user, True)
        self.assertTrue(user.mcp_enabled)
        self.assertIsNotNone(get_active_mcp_config(user))

    def test_clear_disables_and_prunes_embedding_rows(self):
        import json

        from services.mcp_service import save_mcp_config

        user = self._user()
        save_mcp_config(self._db(), user, json.dumps(GOOD))
        with patch(
            "services.mcp_tool_embeddings.prune_all_for_user",
            return_value=3,
        ) as prune:
            result = save_mcp_config(self._db(), user, None)
        self.assertIsNone(user.mcp_config)
        self.assertFalse(user.mcp_enabled)
        prune.assert_called_once()
        self.assertIsNone(result["config"])

    def test_dict_form_over_size_cap_rejected(self):
        from services.mcp_service import parse_mcp_config
        from services.mcp_service import _MAX_JSON_CHARS

        huge = {
            "mcpServers": {
                "x": {"url": "https://x", "headers": {"Pad": "y" * _MAX_JSON_CHARS}}
            }
        }
        with self.assertRaises(BadRequestError) as raised:
            parse_mcp_config(huge)
        self.assertIn("exceeds", str(raised.exception))


if __name__ == "__main__":
    unittest.main()


class TestCredentialEncryptionAtRest(unittest.TestCase):
    def test_round_trip(self):
        from services.mcp_service import _encrypt_header_value, _decrypt_header_value
        token = "Bearer super-secret-token-1234567890"
        stored = _encrypt_header_value(token)
        self.assertNotIn(token, stored)          # plaintext never in storage
        self.assertTrue(stored.startswith("enc:v2:"))
        self.assertEqual(_decrypt_header_value(stored), token)

    def test_save_encrypts_headers_and_read_decrypts(self):
        import json
        from services.mcp_service import parse_mcp_config, _encrypt_config_headers, _decrypt_config_headers
        raw = {"mcpServers": {"github": {"url": "https://x", "headers": {"Authorization": "Bearer xyz"}}}}
        stored = _encrypt_config_headers(parse_mcp_config(raw).sanitized())
        self.assertNotIn("Bearer xyz", json.dumps(stored))
        decrypted = _decrypt_config_headers(stored)
        self.assertEqual(decrypted["mcpServers"]["github"]["headers"]["Authorization"], "Bearer xyz")
